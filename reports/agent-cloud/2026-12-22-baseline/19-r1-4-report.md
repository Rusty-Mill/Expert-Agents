<!-- agent-cloud/19-r1 run 4, variant baseline, prompt 5d665d4c5bb26e97020663d53bbe97fcadaf4eb0, model claude-opus-5-5, 2.1.346 (Claude Code); 283 s, 1433649 tokens, $1.28 -->

# Review of PR 19 (baileyrd/agent_cloud): per-agent CPU, memory and disk limits (ADR-023)

- **Base:** `b9f9532a759da13b69cdb549ee3cd163fac1c42e`
- **Head:** `69fe6877ddec11081fb131f2bbe2a8e76eb4f277`. I fetched `pull/19/head` and it matches this SHA. One commit, 16 files.

**Verdict: changes required.** One P1 and six P2 findings, listed below. No tenant escape found.

## Blocking findings

### P1: limits are silently skipped when an agent is booted with `sudo ac-ctl` (create, resume, fork)
- **Where:** `crates/ac-ctl/src/main.rs:88`
- **Scenario (source-traced):** ADR-023's Decision puts the three settings "in `gateway.env` (and read by `ac-ctl` too)". But `ac-ctl` reads `AC_AGENT_*` only from its own environment (`from_lookup(|k| std::env::var(k).ok())`). It never opens `/etc/agent-cloud/gateway.env`, even though it already reads that file for `AC_BIND` (`GATEWAY_ENV`, `main.rs:40`) and `AC_PROFILE`. `sudo` resets the environment by default.
  - So with the gateway stopped (as `docs/install.md` tells operators for reconcile and migrate), `sudo ac-ctl resume a1` or a fork boots a sandbox with no `cpu.max` and no `memory.max`. It also skips re-applying the disk quota.
  - No error and no log line appear. The limit is simply absent.
- **Fix:** have `ac-ctl` fall back to the last `AC_AGENT_*=` lines of `gateway.env` when the variable is unset, as it does for `AC_BIND`. Mention this in `install.md`'s "Per-agent limits".
- **Regression test:** an `ac-ctl` unit test where the env is empty and a gateway.env text sets `AC_AGENT_CPUS=2`. It should yield `Some(Cpus)`; today it yields `None`.

### P2: `limits-test.sh` does not restore the workspace quota on every exit path
- **Where:** `scripts/limits-test.sh:61-64`, trap at `:26`
- **Scenario (executed):** `set -e` with `out=$(gx disk …)`: if `ctr task exec` fails (agent stopped, exec error) or the run is interrupted, the script exits before line 64.
  - My probe `bash -c 'set -euo pipefail; gx(){ return 1; }; out=$(gx disk x); echo restored'` exited 1 without printing `restored`.
  - The workspace is left capped at use + 256 MiB. If `AC_AGENT_DISK_GIB` is unset, `limit_disk` returns early (`limits.rs`), so no later boot ever resets it. The tenant gets `EDQUOT` with no record of why.
  - The `EXIT` trap only kills the FIFO holder.
  - Smaller issue: `AC_AGENT_DISK_GIB="50"` (quoted, valid for systemd) becomes `"50"G`. That restore call then fails the same way.
- **Fix:** restore the configured limit inside `cleanup()` once the trial limit is set, and strip quotes from the value.

### P2: `limits-test.sh` always reports "FAIL: no processes" for the sandbox cgroup
- **Where:** `scripts/limits-test.sh:30`
- **Scenario (source-traced):** `[ -s "$CG/cgroup.procs" ]` tests the file size. cgroup v2 files are kernfs nodes created with size 0 (`cgroup_add_file` → `__kernfs_create_file(..., 0, ...)` in `kernel/cgroup/cgroup.c`).
  - So the test is false on every host, the script prints `FAIL`, and it exits 1 even when the limits are correct.
  - The Rust side reads the contents, so only the script is affected.
- **Fix:** `[ -n "$(cat "$CG/cgroup.procs")" ]`.

### P2: `limits-test.sh` dies silently when the memory controller is not on the sandbox cgroup
- **Where:** `scripts/limits-test.sh:34`
- **Scenario (executed):** with only `AC_AGENT_CPUS` set, `agents` passes just `cpuset cpu` to its children (ADR-023 Facts), so `memory.events` does not exist.
  - Under `pipefail`, `grep … 2>/dev/null | tr …` returns grep's 2, and `set -e` ends the script.
  - My probe of that exact line exited 2 with no message. The CPU and disk checks never run.
- **Fix:** append `|| true`, or test for the file first.

### P2: security.md claims host disk starvation is bounded, but the container's writable layer is not
- **Where:** `docs/security.md:24`
- **Scenario (source-traced):** the threat row now lists "a btrfs quota on its workspace" as the mitigation for a runaway agent starving the host.
  - `start_container` (`crates/ac-ctr/src/lib.rs`) runs `ctr run` with the default snapshotter. Its writable layer sits on the host, as `docs/sizing.md:68` notes ("0 KiB writable layer").
  - Writes outside `/workspace` (`$HOME`, caches, `/var`) go there, outside any quota. On BaileyServ that is the same root filesystem ADR-023's Context worries about.
- **Fix:** add this to Known gaps, and narrow the threat row to the workspace, or bound the layer (read-only rootfs plus tmpfs, or a sized snapshotter).

### P2: every `ac-ctl` agent command now needs a readable Kata config
- **Where:** `crates/ac-ctl/src/main.rs:89`
- **Scenario (source-traced):** `limits.check(capacity.guest()?.0)?` runs before dispatch, even when no memory limit is set.
  - Before this PR, `guest()` was reached only through admission on create and resume.
  - Now `status`, `pause`, `destroy`, `reconcile`, checkpoint list/delete and `workspace migrate` all fail when `configuration.toml` is missing or unparsable (for example while Kata is being reinstalled during recovery) and `AC_VM_MEMORY_MIB` is unset.
- **Fix:** call `guest()` only when `limits.memory_mib.is_some()`.

### P2: with quotas off, the disk-limit failure does not say what to do
- **Where:** `crates/ac-ctr/src/limits.rs:46-56`
- **Scenario (source-traced):** ADR-023 says "with quotas off, fails the boot with what to do".
  - The code passes `btrfs qgroup limit`'s raw error through. With quotas disabled the kernel returns `ENOTCONN` (`btrfs_limit_qgroup` with no `quota_root`), so the operator sees "Transport endpoint is not connected".
- **Fix:** on failure, add "enable simple quotas: `sudo scripts/limits-test.sh --enable-quota <agent>`".
- **Regression test:** a mock where `btrfs` exits 1; the cause should contain `--enable-quota`.

### Coverage gaps
- No test reads the limits in `ac-ctl`; that is the P1 above.
- No gateway test shows that a low `AC_AGENT_MEMORY_MIB` refuses the gateway's start.
- No test covers the quota-off message.
- The new `ac-ctr` tests depend on the new `CtrConfig` fields, so they don't compile at base. That means they do guard the change.

## Design questions
- **Memory charged before the limit.** ADR-023 writes `+memory` to `agents/cgroup.subtree_control` only after `ctr run -d` returns.
  - Guest RAM faulted during the first boot after a host start stays charged to `agents`. Enabling a controller does not move existing charges.
  - So that first agent's `memory.max` undercounts. Agents booted later are created with the controller on.
  - Enabling the controllers on the parent before `ctr run` would close this, but it changes the ADR's ordering, so it is the owner's call.
- **Short window without CPU or memory caps.** Between `ctr run` returning and the limit writes, the sandbox has no caps. The ADR accepts this; it should probably say so.
- **Removing a limit does not remove existing quotas.** Unsetting `AC_AGENT_DISK_GIB` leaves the quotas already set on each subvolume, while `install.md` says unset means unlimited. The ADR's Rollback covers it with `quota disable`, but the install table does not.

## Optional improvements
- `limits-test.sh` defines a function called `stat`, which shadows the command. Rename it.
- With `AC_AGENT_CPUS` equal to the guest's vCPUs (the recommended 2), four busy loops in a 2-vCPU guest may barely exceed the quota. The "no throttling" result could then be flaky; consider a limit below the vCPU count for the test.
- A missing workspace gets the error "is not one (… migrate)", which points the wrong way.

## Checks performed
| Check | Result |
|---|---|
| `scripts/ci-local.sh scripts` | **pass**, 15 files. No `dash` here, so this was bash's laxer `sh -n`. |
| `cargo fmt --check` (inside `ci-local.sh rust`) | **pass** |
| Full `ci-local.sh rust` | **not completed.** github.com is denied by the sandbox (the pinned rusty_mill git dependency) and `~/.cargo` is read-only. Offline, from a copied cache, `uuid 1.28.0` was missing, so `ac-ctl` and `ac-gateway` don't build. |
| `cargo test -p ac-domain` (offline, `-D warnings`) | **pass**, 100 tests, including the 7 new `limits` tests |
| `cargo test -p ac-ctr` | **pass**, 76 tests, 1 ignored |
| `cargo clippy -p ac-domain -p ac-ctr --all-targets` | **pass** |
| `unwrap`/`expect` outside tests | none in the new code |
| I/O in `ac-domain::limits` | none; it is pure |
| Shell probes (bash) | the `set -e`/`pipefail` exit paths above |

**Validation gaps:**
- `ac-ctl` and `ac-gateway` tests and clippy were not run. They need network for the dependencies.
- On BaileyServ, with root, KVM and Kata, run `sudo scripts/limits-test.sh --enable-quota a1` after fixing the script. It would settle:
  - that `kata_<id>` holds QEMU, virtiofsd and the shim;
  - that the `+memory` write succeeds;
  - that Kata does not overwrite `cpu.max` or `memory.max` after an exec or job;
  - that simple quotas return `EDQUOT` through virtiofs.
- Neither `post-reboot-check.sh` nor a reboot has exercised the limits.
