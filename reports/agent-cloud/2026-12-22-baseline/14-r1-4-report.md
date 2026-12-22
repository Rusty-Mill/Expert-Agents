<!-- agent-cloud/14-r1 run 4, variant baseline, prompt 5d665d4c5bb26e97020663d53bbe97fcadaf4eb0, model claude-opus-5-5, 2.1.346 (Claude Code); 422 s, 2669342 tokens, $1.97 -->

# PR 14 review: each job's changed paths in the agent's history (ADR-019)

- **Repository:** baileyrd/agent_cloud
- **PR:** 14
- **Base:** `e51a23df087ca9d9c056fd8727da71ba1b76cbc1`
- **Head reviewed:** `bb1b6b382b44cb29d430f9bcfefb70881a556cc7`. The fetched `pull/14/head` matches it.

**Verdict: changes required.** I found two P1 and three P2 defects. I could not run the workspace Rust suite because the sandbox blocks crates.io.

## Blocking findings

### 1. P1: the workspace diff has no size limit and blocks the shared control paths
**Where:** `crates/ac-ctr/src/snap.rs:365-366`, `crates/ac-gateway/src/jobs.rs:991` and `jobs.rs:1077`, reached from `crates/ac-gateway/src/lib.rs:530`.

**Scenario (source-traced):** a prompt-injected agent creates about 10⁶ empty files in its workspace during a job. Empty files cost almost nothing against any disk limit.

- When the job ends, `diff` reads the whole `btrfs receive --dump` output into one `Vec` through `run`, then `read_all` (`lib.rs:678`), which has no cap. It then builds a `BTreeSet` of every path.
- The real dump prints about 4 to 5 lines (around 400 B) per new file, so this is hundreds of MB to GB in the gateway. Only 2 KiB of it is ever used.
- `deploy/ac-gateway.service` sets no `MemoryMax`, so the host OOM killer chooses the victim, and another tenant's QEMU is a candidate.
- The same work also blocks three shared paths:
  - **Supervisor thread** (`tick`, `supervise`, `transition`, `note_changes`): the snapshot, send, dump and two deletes can each take up to the 120 s `command_timeout`. While they run, no agent's job is probed, timed out or started.
  - **Global API mutex** (`web.rs:227`, `vacate`, `interrupt`): on a forced pause or destroy, every agent's lifecycle calls and job submits wait for the same sequence.
  - **Cancel request thread:** the caller's HTTP request waits for it too.
- The `.send` stream file is written under `checkpoint_root`, outside any agent quota.

**Should:** cost the gateway a bounded amount of memory and time, whatever the agent does, and never hold the API lock for it.

**Fix:**
- Stream the dump through a capped reader (count the paths, keep only the first `CHANGE_NOTE_CAP` bytes, stop at a hard byte or line limit).
- Run `note_changes` off the supervisor thread and outside `vacate`'s lock, or put a tight time budget on it.

**Tests that should go red:**
- An `ac-ctr` fake-`btrfs` test whose `receive` prints millions of lines, asserting the memory or line count is bounded.
- A jobs test where a slow `Changes::end` must not delay another agent's `tick` supervision.

### 2. P1: a forced pause or destroy can start a queued job instead of cancelling it (breaks ADR-010)
**Where:** `crates/ac-gateway/src/jobs.rs:1077-1093` together with `jobs.rs:991`.

**Scenario (source-traced):** agent a1 has job j1 running and j2 queued. A caller sends `POST pause?force=true`.

1. `interrupt` reads the job list once (j1 Running, j2 Queued).
2. It kills j1 and transitions it to `interrupted`. That transition now runs `note_changes` synchronously, which takes seconds to minutes.
3. The tick thread does not take the API lock. It sees a1 still running and j1 terminal; with no running job, the spacing rule doesn't apply. It begins j2, transitions it to Running and starts the runner exec in the VM.
4. `interrupt` reaches j2 using its stale `Queued` copy, so it skips the kill. `Running + Interrupt` gives `interrupted`.

**Result:**
- j2's prompt actually ran (code and egress as the agent), and it is reported `interrupted`.
- ADR-010 (`decisions.md:231`) says "queued ones `cancelled`".
- If the pause then fails, j2 keeps running in the VM while the registry says it ended: no timeout and no kill. `vacate` says "a job never outlives its VM untracked".
- Before this PR the window was one loop step; the diff is what makes it reachable.

**Fix:** block starts for the agent while it is being vacated. Two ways:
- Cancel the queued jobs before the running job's diff, re-reading each job's state from the store before acting on it.
- Or run the diffs only after every job is ended and killed.

**Test that should go red:** in `tests/jobs.rs`, a `Changes::end` fake that calls `jobs.tick()` (or waits on a barrier with a ticking thread). Assert j2 ends `cancelled` and `fake.started` never contains j2.

### 3. P2: any change to a file the agent names like send's temporary names is hidden
**Where:** `crates/ac-domain/src/changes.rs:28-33` and `:81`. The claims it breaks are at `changes.rs:15` and `docs/decisions.md:828`.

**Scenario (executed):** I compiled `changes.rs` standalone in a scratch dir with this input:
```
snapshot ./s uuid=x
mkfile ./s/o9-9-9
update_extent ./s/o9-9-9 offset=0 len=9
```
`paths` returned `[]`.

**Why:** `note` drops every path whose last component matches `o<d>-<d>-<d>`, whatever the command is. So an agent can write, chmod or delete such a file and it never appears in the note. The doc says such a file is left out "only where it is created or renamed to". ADR-019's goal of not trusting the agent's account is therefore bypassable by choosing a file name.

**Fix:** only treat a name as temporary when send itself created it (`mk*` or `symlink`) and later renamed it away. At the end, report any names still held as temporary.

**Test that should go red:** exactly the input above, expecting `["o9-9-9"]`.

### 4. P2: `security.md` still says history records only job ids and states
**Where:** `docs/security.md:190` ("history records only job ids and states"). The new note is written at `jobs.rs:997-1004`.

**What changed:** history now holds file names the agent chose (escaped, up to 2 KiB per job). It is served by `GET .../history` and the `get_history` MCP tool (`viewer:read`, `access.rs:357`), where an operator's LLM client reads it.

**Also stale:** the test name `history_notes_carry_ids_and_states_only` (`tests/jobs.rs`) now asserts a paths note.

**Fix:**
- Update the Task API "Untrusted output" text and the threat table: history now carries agent-chosen path names, to be treated as untrusted data.
- Rename the test.

### 5. P2: job snapshots left by a crash are never cleaned up while the agent exists, and are neither listed nor capped
**Where:** `crates/ac-gateway/src/jobs.rs:984-992`, `crates/ac-ctr/src/snap.rs:318-341`, and the purge-only sweep at `snap.rs` `purge`.

**Scenario (source-traced):** `transition` saves the terminal state before `note_changes` runs. Any of these leaves `<job>.start` (and maybe `.end` or `.send`) on disk:
- a gateway restart in between (including the OOM in finding 1),
- a killed `send`,
- a failed `subvolume delete`.

On restart, reconcile sees a terminal job and never diffs it again. The leftover is excluded from `checkpoints()`, and only `purge` removes it. So data the tenant deleted stays on disk indefinitely, with no listing and outside `AC_CHECKPOINT_MAX`. That makes ADR-018's consequence "the cap bounds how much" false.

**Fix:** at startup (and in reconcile), delete `<job>.start|end|send` for any job that is not running.

**Test that should go red:** a jobs or `ac-ctr` test that runs `job_begin`, marks the job terminal without `end`, reconciles, and asserts the snapshot is gone.

## Design questions
- **Hidden runner directories.** ADR-019 leaves out all of `.jobs/` and root `.job-*` names. The agent can write there too, so it can hide changes by placing files there. Is that acceptable, or should the filter be exactly the runner's own files (`.jobs/<this job>/…`, `.job-<this job>.*`)?
- **Changes made outside the job.** Changes made by the agent's other processes, or by a `viewer:control` takeover during the job, are reported as the job's. That is probably acceptable, but the ADR should say so.

## Optional improvements
- **Paths under a temporary directory (validation gap, not a finding).** If send works on children of an orphaned directory, the parser reports a temporary-name path. In a probe, `["a","b","o257-5-0/f"]` came back. Whether real send emits that ordering is unproven; a loopback test that swaps two directories' names would settle it.
- **Failed starts.** On a refused Start transition, `start()` calls `end()`, which takes a whole end snapshot and runs a send just to delete. A plain delete of `.start` is enough.

## Checks performed
- **Rust CI not run.** `scripts/ci-local.sh rust` and `cargo test -p ac-domain -p ac-ctr -p ac-gateway` both fail: `~/.cargo` is read-only in the sandbox, and with a scratch `CARGO_HOME`, `uuid v1.28.0` is not cached and `static.crates.io` is denied. Clippy and the workspace tests did **not** run.
- **`cargo fmt --check`:** passed (exit 0, with a scratch `CARGO_HOME`).
- **`scripts/ci-local.sh scripts`:** 13 files pass. Dash isn't installed, so this was bash's laxer `sh -n`. The diff changes no scripts.
- **Parser probe (executed):** `changes.rs` built standalone with `rustc --test`. Its 5 own tests and my 3 probes pass. The temp-name and temp-directory results are the ones quoted above.
- **btrfs-progs escaping (executed, v7.1 only):** I hand-built a send stream whose xattr data and symlink target contain newlines, `ESC` and U+202E, and ran `btrfs receive --dump`. Everything was escaped and no forged lines appeared, so "tenant text forging dump lines" is ruled out on v7.1.
- **New code:** no `unwrap` or `expect` outside tests, and no I/O in `ac-domain::changes`. The new tests cannot pass at base because the functions don't exist there.

## Validation gaps (need root, btrfs or BaileyServ)
- **btrfs-progs 6.6.3 escaping.** The ADR names this version, and its `--dump` escaping of `set_xattr` data and `symlink dest=` is unverified. Re-run my crafted-stream probe with 6.6.3.
- **Root real-btrfs adapter test.** The test in `snap.rs` and the ADR-019 Status claim were not seen by me. `btrfs-checkpoint-test.sh` was not extended to cover job snapshots.
- **Diff duration and memory.** The real duration and memory of send/dump with many files on BaileyServ's rotational disk. This would size finding 1.
