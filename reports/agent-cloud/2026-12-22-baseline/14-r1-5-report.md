<!-- agent-cloud/14-r1 run 5, variant baseline, prompt 5d665d4c5bb26e97020663d53bbe97fcadaf4eb0, model claude-opus-5-5, 2.1.346 (Claude Code); 289 s, 1430894 tokens, $1.31 -->

**Review of baileyrd/agent_cloud PR 14**

- **Base:** `e51a23df087ca9d9c056fd8727da71ba1b76cbc1`
- **Head reviewed:** `bb1b6b382b44cb29d430f9bcfefb70881a556cc7` (`FETCH_HEAD` of `pull/14/head` matches it)
- **Scope:** ADR-019. A job snapshots the workspace when it starts and again when it ends. The gateway diffs the two with `btrfs send --no-data` and `receive --dump`, and writes the changed paths as one line in the agent's history.

**Verdict: changes required.** There is one P1 and four P2 findings. Clippy and the tests could not run (see Checks).

## Blocking findings

### 1. P1: one tenant can make the gateway use unbounded host memory, and can push a huge line into the journal
- **Where:** `crates/ac-ctr/src/snap.rs:365`, `crates/ac-ctr/src/lib.rs:179-187` and `:622-636`, `crates/ac-gateway/src/jobs.rs:1004`. *Source-traced.*
- **Trigger:** during a job, the agent creates a few million empty files. Workspaces have no disk quota (ADR-018 Consequences: "a per-agent disk quota is still open").
- **What happens:**
  - The dump prints several lines for each new file: `mkfile`, `rename`, `chown`, `chmod`, `utimes`. That is roughly 300–400 B per file, so gigabytes of stdout.
  - `exec` reads all of stdout into a `Vec`. Its own comment still says "fine for the small outputs of these programs", which this command breaks.
  - `changes::paths` then builds a `BTreeSet` of every path, although the note keeps only 2 KiB of them.
  - If the 120 s `command_timeout` kills `receive --dump`, stderr is empty. `failure()` then puts all of stdout into `PortError.cause`, and `note_changes` `eprintln!`s it to the journal as one line.
- **Why it matters:** the gateway unit has no `MemoryMax`. A tenant's actions now drive host memory use in the control plane, beyond anything its own limits cover.
- **Fix:**
  - Have the dump write to a file, or read its stdout with a hard cap (say 16 MiB or a path budget).
  - Stop at `CHANGE_NOTE_CAP` while parsing and count the rest.
  - Never copy stdout into an error message for this command.
- **Regression test:** a stand-in `btrfs` whose `receive` prints more than the cap. The test should assert that memory and the error text stay bounded and the note says "(and N more)".

### 2. P2: a large diff stalls the shared job supervisor and the global lifecycle lock
- **Where:** `crates/ac-gateway/src/jobs.rs:990-1004`, `crates/ac-gateway/src/lib.rs:517-530`, `crates/ac-gateway/src/main.rs:508-511`. *Source-traced.*
- **Cause:** `note_changes` runs synchronously inside `transition`.
- **Effect on the supervisor:** it runs on the single `tick` thread. One agent's job end can take up to about five 120 s commands: a snapshot, `send`, `receive --dump` and two deletes. During that time no other agent's job is supervised, timed out or started.
- **Effect on lifecycle calls:** `vacate` (pause or destroy with `force=true`) runs under `App`'s one `Mutex<Api>` lock (`lib.rs:1301`). So every tenant's lifecycle calls wait behind one agent's diff.
- **Fix:** run the end diff off the tick thread and outside the lifecycle lock, e.g. a worker queue keyed by agent and job. ADR-019's "diffed under the lifecycle lock" can still hold for taking the end snapshot only, which is quick.
- **Test:** a fake `Changes::end` that blocks. The test should assert that another agent's job still reaches `timed_out` on schedule.

### 3. P2: any file the agent names `o<n>-<n>-<n>` is hidden from the change note, contrary to the docs
- **Where:** `crates/ac-domain/src/changes.rs:28-34`, docs at `changes.rs:13-15` and the ADR-019 *Paths* bullet. *Executed* (scratch build of `changes.rs`):
  - An existing `o1-2-3` that is written and then chmodded gives `[]`.
  - `unlink ./j.end/src/o42-0-0` gives `[]`.
  - A new file the agent names `o7-7-7` gives `[]`.
- **Contradiction:** the doc comment says such a file "is left out only where it is created or renamed to". In fact `note` hides every operation on any path whose last component looks like send's temporary name. A prompt-injected agent can therefore keep its edits out of the summary that ADR-019 says comes "from the filesystem, not from the agent's account of it".
- **Fix:** only hide a path that this dump itself introduced as a temporary name. That is the source of a `mkfile`/`mkdir`/`symlink`/… line, or a rename `dest=` that is later renamed away. Report every other path, even one that looks like a temporary name.
- **Test:** the three inputs above, which each give `[]` today and should list the path.

### 4. P2: snapshots left by a crash are never reconciled; they hold deleted data outside the cap and can make a job's report wrong
- **Where:** `crates/ac-gateway/src/jobs.rs:971` (`put_job` runs before `note_changes`), `jobs.rs:907` and `crates/ac-ctr/src/snap.rs:311`. *Source-traced.*
- **Crash during the end diff:** the job is already saved as finished, so `end` is never called again. If the gateway dies or restarts here (including the OOM from finding 1), `<job>.start`, `<job>.end` and `<job>.send` stay until the agent is purged. They are not listed and not counted under `AC_CHECKPOINT_MAX`. That breaks ADR-018's "Checkpoints keep deleted and rewritten data on disk; the cap bounds how much", and ADR-019's "the end snapshot lives only for the diff".
- **Crash between `begin` and the Start transition:** the job is still queued. On the next tick, `btrfs subvolume snapshot -r ws <job>.start` targets an existing directory. btrfs treats that as `dst/<name>` inside a read-only subvolume, so it fails and the job runs anyway. The diff then uses the stale snapshot, so changes made outside the job are reported as the job's.
- **Fix:**
  - At `reconcile`/startup, delete any `<job>.{start,end,send}` whose job is not `running`.
  - In `job_begin`, delete an existing `<job>.start` before taking a new one.
- **Test:** a fake-btrfs case in `snap.rs` for both crash points.

### 5. P2: two docs and an existing test now contradict the code; the threat model does not list the new text in history
- **Where:**
  - `docs/security.md:190`: "history records only job ids and states".
  - ADR-010 at `docs/decisions.md:249`: "ids and states only … no prompt or output".
  - `crates/ac-gateway/tests/jobs.rs`: `history_notes_carry_ids_and_states_only` now asserts a line containing paths.
- **What changed:** history now carries file names the agent chose. That text reaches `viewer:read` holders and the model through the MCP `get_history` tool. btrfs escapes whitespace and control bytes, but `<`, `"` and other printable injection text pass through. ADR-010 is not marked as amended.
- **Fix:**
  - Amend ADR-010 and `security.md`, and add the threat ("agent-chosen path names in history, read by `get_history`").
  - Rename the test.

## Coverage gaps (part of the P2s above)
- No test covers the Interrupt path, through `reconcile` or `vacate`, producing a change note.
- No hostile-name cases in `changes.rs`: temporary-looking names, Unicode whitespace if btrfs prints raw UTF-8 under a UTF-8 locale.
- The new tests reference new APIs, so they cannot compile at the base commit; that means each of them does guard the new behaviour.

## Design questions for the owner
- An agent can keep paths out of the note by naming them `.jobs/…` or `.job-*` at the workspace root. It can also push real changes past the 2 KiB cap by creating many early-sorting names first. Should the note show the leftout and capped counts separately?

## Optional improvements
- When `transition(Start)` is refused, `start()` calls `end()`, which takes a full end snapshot and runs a send only to throw them away. A plain "drop start snapshot" call would be cheaper.

## Checks performed
- **`cargo fmt --check`:** passed.
- **`cargo clippy` and `cargo test --workspace --locked`:** did not run. `~/.cargo` is read-only in the sandbox, so I copied the cargo cache to a writable `CARGO_HOME`. The build then needed `uuid 1.28.0` from `static.crates.io`, which was denied ("user denied"). To settle this, run `scripts/ci-local.sh rust` with crates.io reachable.
- **`scripts/ci-local.sh scripts`:** 13 files pass. Dash is not installed, so this used bash, which is laxer than CI's dash. No scripts changed in this PR.
- **`unwrap`/`expect` and I/O in new code:** none outside tests; `ac_domain::changes` does no I/O.
- **Parser probe:** executed, result in finding 3.

## Validation gaps (need root and btrfs)
- `on_real_btrfs`, through `scripts/btrfs-checkpoint-test.sh` (loopback btrfs, as root), including the new job-changes steps.
- The roadmap and ADR say this has not yet run on BaileyServ with live Kata VMs.
- Whether `btrfs receive --dump` escapes bytes ≥ 0x80 under the gateway's locale. If it does not, Unicode whitespace in a file name would split words in `changes::words`.
- How much memory and time a dump of a few million entries actually takes on the host (finding 1).
