<!-- agent-cloud/14-r1 run 3, variant baseline, prompt 5d665d4c5bb26e97020663d53bbe97fcadaf4eb0, model claude-opus-5-5, 2.1.346 (Claude Code); 382 s, 1912474 tokens, $1.77 -->

**PR 14 review: baileyrd/agent_cloud, each job's changed paths in the agent's history (ADR-019)**

- **Repository:** baileyrd/agent_cloud, PR 14
- **Base:** `e51a23df087ca9d9c056fd8727da71ba1b76cbc1`
- **Head:** `bb1b6b382b44cb29d430f9bcfefb70881a556cc7`. I fetched `pull/14/head` and it matches this SHA.
- **Commits:** `29689c7` (the feature) and `bb1b6b3` (a merge of main; the only conflict was in `docs/decisions.md`).

The PR adds two things. First, read-only snapshots `checkpoints/<id>/<job>.start` and `.end`. Second, a run of `btrfs send --no-data -p` followed by `receive --dump`, which `ac_domain::changes::paths` parses into a history note.

What holds up:
- Every argv value is a validated agent id or job id, never tenant text.
- Root never opens anything inside the workspace.
- I checked whether a tenant's file names could forge dump lines and they can't. I built a send stream by hand and ran it through `btrfs receive --dump` (btrfs-progs 7.1). A symlink target, a rename destination and a link destination each held a newline, a space, ESC and `\001`. All of them came out escaped (`dest=a\ b\nunlink\ ./j1.end/\e[31mFAKE\001`). No extra line appeared and no control byte reached the parser.

## Blocking findings

### 1. P1: A tenant's job sets an unbounded amount of work and gateway memory, run on the shared supervisor thread
**Where:** `crates/ac-ctr/src/snap.rs:365`, `crates/ac-ctr/src/lib.rs:678`, `crates/ac-domain/src/changes.rs:16`, `crates/ac-gateway/src/jobs.rs:991` and `:1077`

**Scenario (source-traced):**
- An agent's job creates many files, say `for i in $(seq 3000000); do : > f$i; done`. There is no per-agent disk quota (ADR-018 Consequences; `security.md:44` is unchecked), so empty files cost the tenant nothing.
- When the job ends, the single `jobs.tick()` thread (`main.rs:508`) runs `note_changes` synchronously: an end snapshot, then `send`, then `receive --dump`.
- `read_all` reads the whole dump into an unbounded `Vec`. That is several lines and roughly 300 B per new file, so about 1 GB for 3M files.
- `paths()` then builds a `BTreeSet` holding every path. The 2 KiB `CHANGE_NOTE_CAP` only cuts what goes into the note, not what is held in memory.
- `ac-gateway.service` has no `MemoryMax`. Under host memory pressure, the OOM killer's largest target is a tenant's QEMU, so one tenant's job can get another tenant's VM killed.
- Each `btrfs` call is allowed 120 s. A diff can therefore hold the tick thread for about 6 minutes, plus the two deletes. During that time no other agent's job is polled, timed out (ADR-010) or started (ADR-013).
- On `?force=true` pause or destroy, the same work runs inside `interrupt()` under the global `Mutex<Api>`. That blocks every lifecycle call for every agent.

`security.md`'s threat table does not list "an agent starves the control plane".

**Required correction:**
- Read the `receive --dump` output as a stream with a bounded parser: keep paths up to the note cap, then only count the rest (or cap the bytes read and say the listing was truncated).
- Run the diff off the tick thread: keep the end snapshot, and diff it later on a worker.
- Add the threat to `security.md`.

**Regression tests:**
- A jobs test with a `Changes` fake whose `end()` blocks. It should assert that another agent's job still times out on the next tick.
- A `changes` test feeding a dump of 10^6 lines through the bounded reader. It should assert that what is kept stays within the cap.

### 2. P2: A tenant's file names can hide real changes from the summary
**Where:** `crates/ac-domain/src/changes.rs:43`, `:50`, `:81`, and the doc comment at `:15`

**Scenario (executed in a scratch crate over the PR's `changes.rs`):**

| Dump input | `paths()` returns |
|---|---|
| `update_extent ./j.end/o1-2-3 …` | `[]` |
| `unlink ./j.end/o1-2-3` | `[]` |
| `chmod ./j.end/secrets/o7-7-7 mode=4755` | `[]` |

Any path whose last component looks like `o<n>-<n>-<n>` is dropped on every command, at any depth. The doc comment says such names are "left out only where it is created or renamed to", which is not what the code does. So a prompt-injected agent can hide its edits, deletions and mode changes by naming files this way. That undercuts the purpose ADR-019 states: "known from the filesystem, not from the agent's account".

As I recall the kernel source, send's `gen_unique_name` only makes temporary names in the subvolume's root directory (inode 256), so a nested match is never a send temporary. I haven't re-checked that here.

**Required correction:** treat a name as temporary only when it is at the top level and was introduced in this same stream, by `mk*`, `symlink`, or as a rename's destination.

**Regression test:** the three cases in the table above should each list the path.

### 3. P2: Crash and race windows leave job snapshots that are never retried or removed, or that make a destroy with purge fail
**Where:** `crates/ac-gateway/src/jobs.rs:905` to `:915` (`begin` runs before the `Start` transition) and `:973` to `:991` (the terminal state is saved before `note_changes`); `snap.rs:473` to `:482`

**Scenarios (source-traced):**
- **(a) Crash after the terminal state is saved, before or during `end()`.** `.start` (and possibly `.end` or `.send`) stays until a purge. It holds deleted tenant data outside the `AC_CHECKPOINT_MAX` cap for as long as the agent lives.
- **(b) Crash after `begin()`, before the `Start` transition.** The job is still `queued`. On the next start, `snapshot -r ws <job>.start` targets an existing read-only subvolume and fails; this is only logged. The job then runs against the stale snapshot from before the crash, so the summary also shows changes made outside the job. If the job is cancelled instead (queued to cancelled), `.start` leaks as in (a).
- **(c) Race with destroy.** The tick thread is not under the lifecycle lock. It can call `begin()` for a job that `interrupt()` has just ended, while a destroy with purge is running. If the snapshot lands between `job_snapshots()` and `remove_dir_all`, the purge fails on a read-only subvolume and the destroy reports an error halfway through.

**Required correction:**
- Take the snapshot after the `Start` transition and before `runner.start`, serialised with the agent's lifecycle.
- At startup, reconcile `<job>.*` entries that belong to no running job.

**Regression test:** in the jobs tests, a `Changes` fake that already holds a snapshot for a queued job, then `reconcile` or cancel. It should assert that the snapshot is dropped.

### 4. P2: ADR-010 and security.md now describe history wrongly
**Where:** `docs/decisions.md:248` to `:250`, `docs/security.md:190`, and the test name at `crates/ac-gateway/tests/jobs.rs:407`

ADR-010 *Events* says history holds "ids and states only … no prompt or output". `security.md:190` says "history records only job ids and states." This PR adds agent-chosen path names to history, which is served under `viewer:read` and by the MCP `get_history` tool. Neither line was changed, and ADR-019 does not say it supersedes them. The test `history_notes_carry_ids_and_states_only` now asserts a note containing paths.

**Required correction:** update ADR-010 *Events*, `security.md:190` and the Task API section to cover the change notes, saying the names are untrusted text. Rename the test.

### 5. P2: The real-btrfs check that job snapshots are deleted can never fail
**Where:** `crates/ac-ctr/src/snap.rs:918`

`assert_eq!(rt.checkpoints(&a1).len(), 2, "no job snapshot left")` cannot go red: `checkpoints()` skips every name containing a `.`, so a leftover `.start`, `.end` or `.send` is invisible to it. The final `purge` would then delete any leftovers without a word.

**Required correction:** assert that `checkpoints/a1` contains no `<job>.*` entries, as the fake test at `:804` already does.

## Design questions
- ADR-019 deliberately runs the diff under the lifecycle lock on pause or destroy. Even with a bounded parser, a large `send` holds every tenant's lifecycle API for minutes. Is a deferred diff acceptable to the owner?
- The `.jobs/` and root `.job-*` exclusions follow the ADR, but they let an agent hide anything placed there (for example `.job-notes`). Should the exclusion be narrowed to this job's own id?

## Optional improvements
- The ADR text and the `changes.rs` doc say control bytes print as `\ooo`. btrfs-progs actually prints `\n`, `\t`, `\e` and similar as letter escapes (I saw this when I ran it). The safety claim still holds, but the wording is inaccurate.
- When a start is refused, `end()` takes a full end snapshot and runs a send only to throw the result away. Deleting `.start` directly would be enough.
- If `receive --dump` fails with empty stderr, `failure()` copies its entire stdout into the journal line.

## Checks performed
| Check | Result |
|---|---|
| `scripts/ci-local.sh scripts` | Pass, 13 files. **dash is not installed**, so these ran under bash's `sh -n`, which accepts more than CI's dash. No scripts changed. |
| `cargo fmt --check` | Pass |
| `scripts/ci-local.sh rust` | **Could not finish.** The download of `uuid 1.28.0` from static.crates.io was denied by the sandbox. Clippy for the workspace and the whole `ac-gateway` build and tests (including `tests/jobs.rs`) **were not run**. |
| `cargo test -p ac-domain --offline` with `-D warnings` | Pass, 84 tests, including the 5 new `changes` tests |
| `cargo test -p ac-ctr --offline` with `-D warnings` | Pass, 63 tests and 1 ignored (`on_real_btrfs`) |
| `btrfs receive --dump` on a hand-built hostile stream (btrfs-progs 7.1) | `dest=` is escaped; no lines injected |
| Parser probe (scratch crate) | Finding 2 reproduced |
| `unwrap`/`expect` and I/O in new code | No `unwrap`/`expect` outside tests. `ac-domain/changes.rs` is pure. |

The new tests use APIs that don't exist at the base, so they fail at the base by not compiling.

**Validation gaps** (need root, btrfs or the real host):
- ADR-019's Status says the adapter test ran on real btrfs (6.6.3, kernel 6.18). I did not see that run. It would be settled by `scripts/btrfs-checkpoint-test.sh` with `AC_BTRFS_TEST_DIR`, as root.
- The send and dump time and memory for 10^5 to 10^6 files on BaileyServ's rotational disk, which would show how real Finding 1 is in practice.
- The roadmap itself says this has not yet been verified on BaileyServ.

## Verdict
**Changes required.**
