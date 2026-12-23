<!-- agent-cloud/14-r1 run 1, variant baseline, prompt 5d665d4c5bb26e97020663d53bbe97fcadaf4eb0, model claude-opus-5-5, 2.1.346 (Claude Code); 476 s, 3266060 tokens, $2.33 -->

**Review: baileyrd/agent_cloud PR 14**

- Base: `e51a23df087ca9d9c056fd8727da71ba1b76cbc1`
- Head: `bb1b6b382b44cb29d430f9bcfefb70881a556cc7`. `git fetch origin pull/14/head` gave exactly this SHA.
- Scope: ADR-019. When a job starts and ends from `running`, the workspace is snapshotted to `<job>.start` and `<job>.end`. The two are compared with `btrfs send --no-data` and `receive --dump`, and the changed paths are written to the agent's history.

**Verdict: changes required.** There is one P1 and three P2 findings. I could not build or test the workspace because the sandbox blocked crates.io and GitHub.

### Blocking findings

**1. P1: a job can make the root gateway hold an unlimited amount of memory, outside the tenant's limits**
- **Where:** `crates/ac-ctr/src/snap.rs:365-366`, `crates/ac-ctr/src/lib.rs:238`, `crates/ac-gateway/src/jobs.rs:991`.
- **How:** the gateway reads the whole `receive --dump` output into one buffer (`spawn_wait`, which says it is "fine for the small outputs of these programs"). `changes::paths` then builds a set of every path. The 2 KiB cap applies only afterwards, in `change_note`.
- **Trigger:** a job, or a prompt-injected agent, creates N files in `/workspace`. There is no disk or inode quota yet (security.md:44).
- **Executed:** I built a synthetic send stream with 200,000 new files and ran it through btrfs-progs 7.1 `receive --dump`. It printed 75 MB in 0.5 s and left a 48 MB `.send` file on the host disk. Running the PR's `paths()` over that dump in a scratch crate peaked at 97 MB.
- **Effect:** about 0.5 KB of gateway memory per file. 5 million files means about 2.5 GB in a root daemon. `deploy/ac-gateway.service` sets no `MemoryMax`, and admission leaves only a 512 MiB margin above the guests' `/dev/shm`. The host OOM killer can then take the gateway or another tenant's QEMU.
- **Second effect (source-traced):** the diff runs on the single tick thread, or under the `Mutex<Api>` lifecycle lock for `?force` pause or destroy. It takes up to five sequential btrfs calls, each with a 120 s timeout. Meanwhile other agents' job timeouts and starts wait, and so do the lifecycle API and the watchdog's `app.api().lock()`.
- **Fix:**
  - Stream the dump and parse it line by line, stopping once it has more than enough paths for the note (keep counting the rest).
  - Or cap the dump's size and report the excess as "(and many more)".
  - Run the diff off the tick thread and outside the Api lock.
- **Test:** a unit test that feeds `paths` a reader yielding at least 10^6 lines and asserts bounded memory or line count. Plus a `snap.rs` fake-btrfs test whose `receive` prints a huge listing and asserts the note is still produced and capped.
- **Validation gap:** whether the kernel's `send --no-data` for millions of inodes finishes inside 120 s on BaileyServ. If it doesn't, the timeout bounds the memory but the note is lost.

**2. P2: changed paths are reported under btrfs's temporary names for common operations**
- **Where:** `crates/ac-domain/src/changes.rs:41-49` and `:81-82`.
- **Why:** `is_temp` looks only at the last path component, and nothing maps a temporary name back to its real one.
- **Kernel behaviour (source-traced, `fs/btrfs/send.c` `process_recorded_refs` and `orphanize_inode`):**
  - A deleted directory that still has children is renamed to `o<ino>-<gen>-0`, its children are unlinked under that name, then it is removed.
  - A file moved into a new directory is renamed into the directory's temporary name before the directory gets its real name.
- **Executed (scratch-crate probes against the PR's parser):**
  - `rm -rf build`: the listing `rename ./j.end/build dest=./j.end/o257-7-0`, `unlink ./j.end/o257-7-0/a.o`, `rmdir ./j.end/o257-7-0` gives `["build","o257-7-0/a.o","o257-7-0/b.o"]`.
  - `mkdir newpkg && mv src/x newpkg/` gives `["newpkg","o300-8-0/x","src/x"]`.
- **Impact:** the history shows paths that never existed. This breaks ADR-019's purpose: "what a job did is known from the filesystem".
- **Fix:** keep a map from each temporary name to its real name, filled from both directions of `rename`, and rewrite path prefixes before inserting them.
- **Tests:** the two probes above, as `changes.rs` cases. Also extend `on_real_btrfs` (`snap.rs:900-918`) with a directory tree removal and a move into a new directory, so the listing is checked against the real kernel.

**3. P2: `docs/security.md` is now wrong about history and checkpoints, and the new threat is not in its table**
- `docs/security.md:190` says "history records only job ids and states". History now holds file names the agent chose, which the gateway parses from btrfs output. The test name `history_notes_carry_ids_and_states_only` (`tests/jobs.rs:407`) now asserts a path, which contradicts that name.
- `docs/security.md:17` says snapshots that keep deleted data are "capped per agent". `<job>.start` snapshots are not counted under `AC_CHECKPOINT_MAX` and are not listed. ADR-018 also says "the cap bounds how much".
- If the gateway dies mid-diff (crash, OOM from finding 1, or systemd stop), the job is already terminal (it is persisted before `note_changes`). It is never diffed again, so its `.start`, `.end` and `.send` stay until purge, holding the deleted data.
- **Fix:**
  - Add the new threat to the table: names the agent chose reach history, and job snapshots keep deleted data outside the cap.
  - Correct line 190.
  - Either sweep leftover job snapshots at startup for jobs that are not running, or document that they stay until purge.
- **Test:** a `snap.rs` test that leaves a `.start` for a finished job and asserts the startup sweep deletes it.

**4. P2: purge and startup changes lack honest coverage, and the readiness budget no longer holds**
- **Purge coverage:** at `snap.rs:479` purge now deletes job snapshots. But the fake btrfs's `snapshot -r` is a plain `cp -a`, so `remove_dir_all` would delete it anyway. The purge assertion in the fake test passes without the new loop. Make the fake's read-only snapshot something `rm` cannot delete, or assert the log contains `subvolume delete …/<job>.start`.
- **Vacuous assertion:** `snap.rs:918` says "no job snapshot left" but counts `checkpoints()`, which never lists job snapshots. Assert that the directory contents are gone instead.
- **Readiness budget:** `main.rs:490` runs `jobs.reconcile()` before READY. After a host reboot, every running job is interrupted there and each one is now diffed, which is up to five btrfs calls of up to 120 s each. The unit's `TimeoutStartSec=180` was chosen to outlast "one external command hitting its 120 s timeout during the reconcile" (`deploy/ac-gateway.service:15-16`), so ADR-015's readiness assumption no longer holds. Defer the diffs until after READY, or update the unit and ADR-015, and cover it in `post-reboot-check.sh`.

### Ruled out
- **Control characters or forged lines in history (executed):** btrfs-progs 7.1 escapes paths, symlink targets, xattr names and xattr data. A crafted stream with `\n`, ESC and U+202E in all of them came out escaped (`\n`, `\e`, `\342\200\256`), so no forged dump lines are possible. This is unconfirmed for 6.6.3 (see validation gaps).
- **Argv:** every btrfs argument is a path the gateway builds from a parsed `AgentId` or `JobId`. None is tenant text.
- **Restore and fork:** restore is refused while a job exists. Forks copy no job snapshots.
- **Clashing names:** job snapshot names cannot be valid `CheckpointId`s, so the checkpoints API lists and deletes them correctly (404 for those names).
- **Other:** no `unwrap` or `expect` outside tests, and no I/O in `ac-domain`.

### Design questions
- The note credits the job with every workspace change between its two snapshots. That includes the interactive session, a human take-over, and, after a cancel, the next job, which can start before the cancelled job's end snapshot.
- A failed `runner.start` still gets a "changed N paths" note.
- Paths under `.jobs/` or named `.job-*` at the root are hidden from the note. ADR-019 settles this, but it gives a prompt-injected job a place to hide files. Should the note at least count them?

### Optional improvements
- Diffing a refused start just to drop its snapshot runs a full send. A plain delete of `<job>.start` would do.
- The ADR says control bytes print as `\ooo`. btrfs-progs actually prints `\n`, `\e`, `\a` and so on.

### Checks performed
| Check | Result |
|---|---|
| `scripts/ci-local.sh rust` | **Not run.** Cargo could not load the pinned rusty_mill rev: `~/.cargo` is read-only and GitHub and static.crates.io were denied. Clippy and workspace tests are unverified. |
| `rustfmt --check` on the 4 changed Rust files | pass |
| `changes.rs` unit tests (scratch crate, std only) | 5/5 pass. My 2 probes fail as described in finding 2. Clippy `-D warnings` on that crate is clean. |
| `scripts/ci-local.sh scripts` | 13 files pass, but checked with bash `sh -n`: dash is not installed |
| btrfs-progs 7.1 `receive --dump` on crafted streams | escaping and size measured as above |
| New tests at base | they cannot compile there (new APIs), so they guard the change |

### Validation gaps (need root, btrfs or BaileyServ)
- `sudo scripts/btrfs-checkpoint-test.sh` (`on_real_btrfs`), plus the extensions from findings 2 and 4.
- btrfs-progs 6.6.3, as on BaileyServ, escaping symlink targets and xattr data, which only 7.1 was shown to do.
- How long `send --no-data` takes for millions of inodes.
- A gateway restart and a host reboot with a running job (`post-reboot-check.sh`).
- The ADR-019 flow on BaileyServ, which the roadmap marks "not yet".
