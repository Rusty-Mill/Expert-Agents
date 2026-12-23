<!-- agent-cloud/14-r1 run 2, variant baseline, prompt 5d665d4c5bb26e97020663d53bbe97fcadaf4eb0, model claude-opus-5-5, 2.1.346 (Claude Code); 297 s, 1492109 tokens, $1.48 -->

# Review of baileyrd/agent_cloud PR 14: job change notes from btrfs snapshots (ADR-019)

The PR needs changes. I found three P2 defects: the change summary can be made to hide changes, a doc statement is now false, and there is a race with purge. I could not run clippy or the tests, because the network was denied.

- **Repository:** baileyrd/agent_cloud, PR **14**
- **Base:** `e51a23df087ca9d9c056fd8727da71ba1b76cbc1`
- **Head reviewed:** `bb1b6b382b44cb29d430f9bcfefb70881a556cc7`. `git fetch origin pull/14/head` returned this SHA. It contains the feature commit `29689c7` and a merge of main. That merge only brings in #13 (ADR-020) and does not touch ADR-019 code.

## Blocking findings

### 1. P2: an agent can hide writes, deletes and mode changes by naming the file like a btrfs temporary name (executed)
- **File:** `crates/ac-domain/src/changes.rs:276-282` (`note`) and `:329-339` (`is_temp`).
- **What happens:** `note()` drops every path whose last part looks like `o<digits>-<digits>-<digits>`, whatever the operation was.
- **What the docs say:** the doc comment (`changes.rs:262-263`) says such a file "is left out only where it is created or renamed to". ADR-019's Context says the note exists so the record does not depend on trusting the agent.
- **Scenario:** a prompt-injected agent keeps a pre-existing file `o5-5-5` and, during a job, writes to it, `chmod 4755`s it or deletes `src/o9-9-9`. Every one of these is missing from the note. If those are the only changes, the note says `job <id> changed no paths`.
- **Probe:** I copied `changes.rs` into a scratch crate and fed it these dump lines:
  - `update_extent ./j.end/o1-2-3 …` returned `[]`
  - `unlink ./j.end/src/o9-9-9` returned `[]`
  - `chmod ./j.end/o5-5-5 mode=4755` returned `[]`
- **Fix:** treat a name as temporary only if this stream gave it out. That is either a create command (`mkfile`, `mkdir`, `mknod`, `mkfifo`, `mksock`, `symlink`) on that path, or a `rename` whose `dest=` is that path. Drop it from the temporary set once it is renamed away. Any other operation on such a name counts as a change.
- **Regression test:** the three cases above as `changes.rs` unit tests. They go red against the head.

### 2. P2: docs/security.md now states something false about history
- **File:** `docs/security.md:190` says "history records only job ids and states."
- **Why it is false:** `jobs.rs:1002` now writes `change_note` into history. The note holds paths the agent chose, escaped for whitespace and control bytes, but `<`, `"`, `;` and plain-English instructions pass through.
- **Who sees it:** `viewer:read` holders through `GET …/history`, and MCP clients through `get_history`. An operator's LLM client that reads history now gets agent-written file names as text, which is a channel for steering that client.
- **Context:** history already carries terminal output (`security.md:94`), so the kind of risk is not new. But this sentence, and the Task API section's guidance, are wrong.
- **Fix:** update line 190, and say in the Untrusted output paragraph that change notes contain agent-chosen names and must be treated as data.
- **Test:** none (docs only).

### 3. P2: the long-poll wakes before the diff runs, so an immediate purge races the diff and can fail half-done (source-traced)
- **File:** `crates/ac-gateway/src/jobs.rs:983-991`.
- **What happens:** `transition` saves the terminal state, calls `notify_all()`, and only then calls `note_changes`. That function makes the end snapshot, runs `btrfs send` and deletes the snapshots, all on the supervisor thread without the lifecycle lock.
- **Scenario:**
  1. A client long-polls `GET …/jobs/<id>?wait=` and is woken with `succeeded`.
  2. It immediately sends `DELETE /agents/a1?purge=true`.
  3. `busy()` (`jobs.rs:1071`) is already false, so `vacate` goes ahead, and `Fleet::destroy` then `purged` then `CtrRuntime::purge` (`snap.rs:473-483`) runs while the diff is still working on `<job>.start` and `<job>.end`.
- **Outcomes:**
  - btrfs refuses to delete a subvolume while a send is reading it (the kernel's "Attempt to delete subvolume … during send", EPERM). So `purge` fails after the VM and workspace are already gone, and the API returns 500 with the purge half done.
  - Or the diff makes `<job>.end` after `job_snapshots` has listed the directory. `remove_dir_all` then fails inside the read-only snapshot.
  - Either way, the change note can also land in history after the purge.
- **Recovery:** a retry of the purge recovers (`fleet` line 238), but the first reply reports a partial failure.
- **Fix:** do the diff before the terminal state is published, or keep `busy()` true until `note_changes` has finished.
- **Regression test:** in `tests/jobs.rs`, a fake `Changes` whose `end` blocks on a barrier. Assert that `busy(a1)` stays true, or that `DELETE ?purge=true` gets 409, until `end` returns.

## Design questions
- `change_note` hides any root `.job-*` name and anything under `.jobs/`. An agent can put real work under those names and it will not appear. ADR-019 documents this, so it is a question for the owner, not a finding.

## Optional improvements
- A crash in the middle of a diff leaves `<job>.end` (and maybe `<job>.start` and `<job>.send`) behind until a purge. They are not counted under `AC_CHECKPOINT_MAX` and they keep data the tenant deleted. The ADR says purge deletes them, so the docs are consistent. Even so, a sweep during `reconcile` for leftovers of jobs that have already ended would close the gap.
- Kernel send orphanizes a deleted non-empty directory before deleting it. So `rm -rf dir/` probably shows up as `dir` plus `o<ino>-<gen>-0/file`, not as `dir/file`. Hostile-input cases for this belong in `changes.rs`.

## Checks performed
- **Pinning:** FETCH_HEAD equals the head SHA. ✅
- **`scripts/ci-local.sh rust`:** **not completed.** `~/.cargo` is read-only in the sandbox, and fetching the pinned `rusty_mill` git dependency from github.com was denied. An offline run with a copied git cache also failed (`uuid v1.28.0` is not cached). As a partial substitute, `rustfmt --check` on the four changed Rust files passed. Clippy and `cargo test --workspace` were **not run**, so I make no claim that they pass.
- **`changes.rs` alone in a scratch crate (no dependencies):** the PR's 5 tests passed. My 3 hostile-name probes failed, which is finding 1.
- **`scripts/ci-local.sh scripts`:** passed, 13 files. dash is not installed, so it checked with bash `sh -n`, which is laxer than CI.
- **Unwrap and I/O check:** the only `unwrap` in new non-test code is `unwrap_or` in `is_temp`, which is fine. `ac-domain/changes.rs` does no I/O.
- **Ruled out:**
  - CheckpointId, AgentId and JobId all reject `.`, so `<job>.start` and `<job>.end` never collide with a checkpoint or label name and are never listed.
  - Restore refuses a running or busy agent.
  - Pause and destroy with force do run the diff under the lifecycle lock (`web.rs:54`, `lib.rs:517`), as the ADR says.
  - btrfs is called with path values, not text from the agent.

## Validation gaps (need root, btrfs or the real host)
- Run the real-btrfs adapter test (`AC_BTRFS_TEST_DIR`, `scripts/btrfs-checkpoint-test.sh`) with job snapshots. The roadmap says this has not yet been done on BaileyServ.
- Dump a job that runs `rm -rf` on a non-empty directory, to settle the orphan-name question above.
- Trigger the purge-during-send race from finding 3 on a loaded disk.

## Verdict
**Changes required.**
