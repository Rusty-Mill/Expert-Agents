<!-- agent-cloud/19-r1 run 2, variant baseline, prompt 5d665d4c5bb26e97020663d53bbe97fcadaf4eb0, model claude-opus-5-5, 2.1.346 (Claude Code); 358 s, 1586127 tokens, $1.54 -->

# Review of PR 19 (baileyrd/agent_cloud): per-agent CPU, memory and disk limits (ADR-023)

- **Base:** b9f9532a759da13b69cdb549ee3cd163fac1c42e
- **Head:** 69fe6877ddec11081fb131f2bbe2a8e76eb4f277. I fetched `pull/19/head` and it matches this SHA. It is one commit, 69fe687.

**Verdict: changes required.** There are 3 P1 and 5 P2 findings.

The core boot path is sound: the quota is set before the VM starts, the cgroup limits are written after start, and a boot whose limits fail is killed and undone (tested). The main problems are limits that can be bypassed or skipped, and a test script that leaves a wrong quota behind.

## Blocking findings

### P1-1 · `ac-ctl create`/`resume` boot with no limits (ADR-023 says `ac-ctl` reads them too)
- **Where:** `crates/ac-ctl/src/main.rs:88`, against `docs/decisions.md:993`.
- **Scenario (source-traced):** The ADR says the three settings live "in `gateway.env` (and read by `ac-ctl` too)". The code reads them only from the process environment. `ac-ctl` already reads `gateway.env` for `AC_BIND` (`gateway_bind`, main.rs:44), so there is a precedent for reading the file.
  1. With limits set in `/etc/agent-cloud/gateway.env`, the operator runs `sudo ac-ctl --image … resume a1`.
  2. `sudo` drops the environment, so `AgentLimits` is all `None` and a1 boots with no limits and no warning.
  3. The gateway later starts, and running agents only get limits "at its next resume" (install.md:529). So a1 stays unlimited for as long as it runs.

  ADR-016 has the same `ac-ctl` gap, but there it fails *narrower* (base allowlist). Here it fails *wider*.
- **Fix:** Have `ac-ctl` read `AC_AGENT_*` from the environment first, then from the last line in `gateway.env`, like `gateway_bind` does. Or refuse to boot when the file sets limits that the environment does not.
- **Test:** A unit test of the lookup (environment, then file contents) that goes red when only the environment is read.

### P1-2 · An agent can fill the host's root filesystem outside `/workspace`, while docs say the threat is mitigated
- **Where:** `docs/security.md:24`, `README.md:23`, the ADR-023 Context, and `crates/ac-ctr/src/lib.rs:763-777` (no `--read-only`, no size-bounded `/tmp`).
- **Scenario (source-traced):**
  - The quota covers only the workspace subvolume.
  - The container's writable layer is a separate host-side layer: sizing.md:68 measures it ("0 KiB writable layer and empty workspace").
  - ADR-023's own Context says the data disk "on BaileyServ is the root filesystem".
  - Under simple quotas, writes into containerd's snapshot directory are charged to the root subvolume, which has no limit.
  - So inside the guest, `dd if=/dev/zero of=/tmp/fill bs=1M` (or writing to `$HOME`) ignores `AC_AGENT_DISK_GIB` and can fill the host disk.

  The PR rewrites the "Runaway agent starves the host" threat row as if this were covered, and Known gaps says nothing about it.
- **Fix:** Bound the writable layer, for example with `--read-only` plus a size-limited tmpfs `/tmp`, or a quota'd snapshotter root. Or, at minimum, list it in Known gaps and the ADR's Consequences and narrow the threat-table row.
- **Validation:** On BaileyServ, write 1 GiB to `/tmp` in a1 and compare `du` of `/var/lib/containerd/io.containerd.snapshotter.v1.overlayfs/snapshots` before and after.

### P1-3 · `limits-test.sh` leaves the temporary quota on the workspace
- **Where:** `scripts/limits-test.sh:61-64` and `:70`; the trap at `:26` only cleans the FIFO.
- **Scenario (executed under bash):** `${configured:+${configured}G}${configured:-none}` with `configured=50` expands to `50G50`, and the echo expands to `50 GiB50`.
  - btrfs-progs' size parser accepts one suffix character only, so it rejects `50G50` (source-traced).
  - `set -e` then exits the script before it prints a result.
  - The workspace keeps the trial limit of used + 256 MiB, so the agent's disk is effectively full until its next boot.
  - This happens on every run where `AC_AGENT_DISK_GIB` is set, which is the case the script exists to test. Ctrl-C during the `dd` leaves the same state.

  The ADR and install.md both say "the configured limit put back after".
- **Fix:** Use `restore=${configured:+${configured}G}; restore=${restore:-none}`, and put the restore in the EXIT trap as soon as the trial limit is set.
- **Test:** A dash/bash probe of the expansion for a set and an unset value.

### P2-1 · On the first boot after a reboot, memory charged before `memory.max` is written escapes the limit
- **Where:** `crates/ac-ctr/src/limits.rs:68-73`, `crates/ac-ctr/src/lib.rs:551-552`.
- **Scenario (source-traced):**
  - The ADR's Facts record that `agents` passes only `cpuset cpu` to its children. `+memory` is first written to `agents/cgroup.subtree_control` *after* `ctr run -d` returns.
  - Pages QEMU faulted during guest boot are already charged to `agents`.
  - Kernel `cgroup-v2.rst` ("Memory Ownership"): a charge stays with the cgroup that instantiated it and is not moved.
  - So `kata_<id>`'s `memory.current` undercounts, and that sandbox can exceed `memory.max` by its boot-time pages. This hits the first limited agent after each host reboot (subtree_control resets).
- **Prior art:** Firecracker's jailer sets up the cgroup before it execs the VMM.
- **Fix:** Create `<root>/<ns>` if needed and enable controllers before `start_container`. Write `cpu.max` and `memory.max` after the start, as now.
- **Test:** A mock-`ctr` test that asserts `subtree_control` exists when `ctr run` is invoked.

### P2-2 · Large limit values wrap to wrong or zero limits
- **Where:** `crates/ac-domain/src/limits.rs:123` and `:129`.
- **Scenario (executed, even with overflow checks on):**

  | Input | Converted value | Effect |
  |---|---|---|
  | `AC_AGENT_MEMORY_MIB=17592186044416` | `memory.max` = `0` | QEMU is OOM-killed on boot |
  | `AC_AGENT_MEMORY_MIB=17592186046976` | 2560 MiB | passes `check()` as "huge" |
  | `AC_AGENT_DISK_GIB=17179869184` | 0-byte quota | workspace cannot be written |

  Rust's `<<` does not check value overflow.
- **Fix:** Use `checked_mul`/`checked_shl` with a bound, and reject the value in `from_lookup`.
- **Test:** Add these values to `malformed_values_name_their_variable`.

### P2-3 · `limits-test.sh` dies silently when memory is not limited, so the documented quota-enable step never runs
- **Where:** `scripts/limits-test.sh:34`.
- **Scenario (executed):** With no memory controller on `kata_<id>`, `memory.events` does not exist. Under `pipefail` plus `set -e`, the `grep … | tr` pipeline exits the script with status 2 and no message. That is the BaileyServ state when `AC_AGENT_MEMORY_MIB` is unset, or when no agent is running.
- **Why it matters:** install.md:539-541 makes this script the way to enable quotas. Following install.md in order (set `AC_AGENT_DISK_GIB`, restart) makes every boot fail with quotas still off, and the script needs a running agent.
- **Fix:**
  - Add `|| true` to that pipeline.
  - Move `--enable-quota` before the cgroup checks, so it does not need a running agent.
  - In install.md, say to enable quotas before setting `AC_AGENT_DISK_GIB`.

### P2-4 · ADR-018's "qgroups stay off … disk quota is still open" is now false and not annotated
- **Where:** `docs/decisions.md:801-802`.
- **Fix:** Note there that ADR-023 supersedes this point.

### P2-5 · Coverage gaps
- There is no test for:
  - the gateway's `agent_limits`, or the gateway refusing to start when the memory limit is below the guest;
  - `ac-ctl`'s limit lookup;
  - a boot that fails with quotas off and says what to do (the ADR promises "fails the boot with what to do", but the message is btrfs's stderr).
- The new `ac-ctr` and `ac-domain` tests cannot compile at base (they use the new fields), so they do guard the change.

## Design questions for the owner
- `memory.swap.max` is not set, and swap is zram. A sandbox at `memory.max` pushes pages into zram, and that compressed host memory is not charged to the cgroup. The ADR accepts "pages go to zram swap first"; consider `memory.swap.max=0` or a bound.
- CPU and memory run unlimited between `ctr run -d` returning and the write. The window is short and is the ADR's decision, but it is a window.

## Optional improvements
- `ac-ctl` now reads the Kata config (`capacity.guest()`, main.rs:89) for every fleet command, including `status`, `pause`, `destroy` and `reconcile`, even with no limits set. Only check it when `memory_mib` is set.
- On `create` where the workspace root is not btrfs, the error tells you to "run ac-ctl workspace migrate", which cannot help there.
- `limits-test.sh` defines a function named `stat` that shadows the `stat` command; rename it.

## Checks run
- **`scripts/ci-local.sh scripts`:** passed (15 files). There is no dash on this host, so `sh -n` here is bash, which is laxer than CI's dash.
- **`cargo fmt --check`:** passed.
- **`cargo clippy -p ac-domain -p ac-ctr --all-targets --locked --offline` with `-D warnings`:** passed.
- **`cargo test` (offline, scratch copy of the cargo cache):**
  - `ac-domain`: 100 passed
  - `ac-ctr`: 76 passed, 1 ignored
  - `ac-fleet`: 23 passed
- **Not run:** the full `scripts/ci-local.sh rust`. The sandbox denied network access to github.com and static.crates.io, and `uuid 1.28.0` is not cached. So `ac-gateway` and `ac-ctl` were neither built nor tested, and workspace-wide clippy and tests were not run.
- **New Rust code:** no `unwrap`/`expect` outside tests, and no I/O in `ac-domain`.
- **Probes (scratch directory, executed):** the bash expansion and `pipefail` probe for `limits-test.sh`, and the shift-overflow probe.

## Validation gaps (need BaileyServ as root, with KVM and Kata)
- That Kata 3.26 puts the shim, QEMU and virtiofsd in `agents/kata_<id>` when `--cgroup /agents/<id>` is passed explicitly.
- Throttling under load, and `EDQUOT` through virtiofs under a simple quota.
- The effect of `btrfs quota enable --simple` on the root filesystem.
- The writable-layer location for P1-2.
- `post-reboot-check.sh` after a reboot with limits set. `scripts/limits-test.sh` itself needs the fixes above before its result can be trusted.
