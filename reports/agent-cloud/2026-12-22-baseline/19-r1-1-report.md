<!-- agent-cloud/19-r1 run 1, variant baseline, prompt 5d665d4c5bb26e97020663d53bbe97fcadaf4eb0, model claude-opus-5-5, 2.1.346 (Claude Code); 328 s, 1568959 tokens, $1.44 -->

# Review: baileyrd/agent_cloud PR #19, per-agent CPU, memory and disk limits (ADR-023)

- **Base:** `b9f9532a759da13b69cdb549ee3cd163fac1c42e`
- **Head reviewed:** `69fe6877ddec11081fb131f2bbe2a8e76eb4f277`. The fetched `pull/19/head` matches it, and so does the working tree. It is one commit, "Per-agent CPU, memory and disk limits (ADR-023)".

**Verdict: changes required.** There are two P1 and four P2 findings. The worst: `scripts/limits-test.sh` leaves a running agent with only 256 MiB of disk headroom on every run where a disk limit is configured, and `ac-ctl create`/`resume` boot agents with no CPU or memory limit.

## Blocking findings

### 1. P1: `limits-test.sh` never puts the configured disk limit back
**Where:** `scripts/limits-test.sh:64`, `:61`, `:62` (executed)

- **The bug:** the restore line is `btrfs qgroup limit "${configured:+${configured}G}${configured:-none}"`. When `configured=50`, this expands to `50G50`. That is the case the script exists to test, since `AC_AGENT_DISK_GIB` is set.
- **Probe:** under bash it printed `50G50`. The local btrfs-progs is 7.1, the same version BaileyServ runs. It rejects that value before touching the filesystem: `ERROR: 50G50 is not a valid numeric value with supported size suffixes`, rc=1.
- **What follows:** under `set -e` the script exits at line 64.
  - The workspace keeps the trial limit set at line 61, which is current use plus 256 MiB.
  - The disk verdict is never printed.
  - The trap only kills the stdin holder.
- **Same leak on other exits:** the trial limit is also left behind on every other early exit after line 61. Examples are `out=$(gx disk …)` failing because `ctr task exec` failed, which I confirmed with a fake `ctr`, or Ctrl-C during the 512 MiB `dd`.
- **Quoted values:** a quoted `AC_AGENT_DISK_GIB="50"` (systemd's EnvironmentFile accepts quotes) produced the command `"50"G"50"` in my probe.
- **Effect:** a live tenant gets `EDQUOT` once it uses 256 MiB more than it does now. That lasts until its next resume re-applies the configured limit. ADR-023 promises "the configured limit put back after". The gateway's boot path does not reset the limit when the variable is unset.
- **Fix:**
  - Use `${configured:+${configured}G}` with a separate `none` fallback, and strip quotes and whitespace from the value.
  - Capture the workspace's current `max_rfer` before the trial.
  - Restore it from the EXIT trap, so it is given back on every exit path. Also remove `.ac-limit-test` there.
- **Test:** a dash- or bash-run probe with fake `btrfs` and `ctr` binaries on `PATH`, as I ran. It should assert that the last `qgroup limit` call is `50G` (or the captured old value), both on success and when the disk exec fails.

### 2. P1: `ac-ctl create`, `resume` and `snap fork` boot with no CPU or memory limit
**Where:** `crates/ac-ctl/src/main.rs:88` (source-traced)

- **The bug:** `AgentLimits::from_lookup(|k| std::env::var(k).ok())` reads only the process environment.
- **Why that loses the limits:**
  - install.md, gateway.env and ADR-023 all say to set the limits in `/etc/agent-cloud/gateway.env`. ADR-023 says this at `docs/decisions.md:993`: "in `gateway.env` (and read by `ac-ctl` too)".
  - Operators run ac-ctl as `sudo ac-ctl …`, as the docs show. sudo strips the environment, and nothing loads gateway.env into it.
- **What happens:** `sudo ac-ctl resume a1` or `create` gets `AgentLimits::default()`. `limit_cgroup` returns early, and the new `kata_a1` cgroup has `cpu.max max` and no `memory.max`. There is no warning.
- **Precedent:** ac-ctl already reads gateway.env for `AC_BIND` and `AC_PROFILE` (`main.rs:44`, `doctor.rs`).
- **Fix:** resolve each `AC_AGENT_*` key as the environment variable, else the last line in gateway.env, using the same helper as `gateway_bind`. If gateway.env cannot be read, fail rather than boot unlimited.
- **Test:** an ac-ctl unit test that feeds a gateway.env text with `AC_AGENT_MEMORY_MIB=2560` and an empty environment, and expects `memory_mib == Some(2560)`.

### 3. P2: very large limit values wrap to wrong ones, and the startup log shows the unwrapped value
**Where:** `crates/ac-domain/src/limits.rs:123`, `:129`, `:94` (executed)

- **The bug:** `m << 20` and `g << 30` are not overflow-checked. Shifting bits off the top does not panic, in debug or release.
- **Scratch-copy test results:**
  - `AC_AGENT_MEMORY_MIB=17592186044416` passes `check` and writes `memory.max = "0"`, so the VM is OOM-killed at once.
  - `AC_AGENT_DISK_GIB=17179869185` sets a 1 GiB quota.
  - In both cases the startup log says `memory 17592186044416 MiB, disk 17179869185 GiB`.
- **Also:** `guest_mib + MIN_OVERHEAD_MIB` at line 94 is unchecked as well.
- **Fix:** use `checked_mul`/`checked_shl` with a range check in `from_lookup`, so an out-of-range value refuses the start.
- **Test:** hostile-input cases in `malformed_values_name_their_variable`.

### 4. P2: `limits-test.sh` dies silently when the memory controller is not enabled
**Where:** `scripts/limits-test.sh:34` (executed)

- **The bug:** `grep … "$CG/memory.events" 2>/dev/null | tr …` runs under `set -o pipefail`. When `memory.events` is absent, grep exits 2 and the whole script exits 2.
- **When it happens:** `memory.events` is absent when only `AC_AGENT_CPUS` is set, or when `+memory` was not delegated.
- **What the operator sees:** no `FAIL:` line, and the CPU and disk checks never run. The probe showed exit 2 right after the `memory.peak` line.
- **Same pattern:** a missing `cpu.stat` (wrong cgroup) kills the script inside `stat()` in the same way.
- **Fix:** add `|| true`, or test the file first and report `bad`.

### 5. P2: unsetting `AC_AGENT_DISK_GIB` does not remove an applied quota
**Where:** `crates/ac-ctr/src/limits.rs:31-33`, `deploy/gateway.env:18`, `docs/decisions.md:995` (source-traced)

- **The bug:** `limit_disk` returns early when there is no disk limit, and nothing in the tree ever runs `qgroup limit none`.
- **Effect:** an agent booted under the limit keeps its quota forever after the variable is unset. This contradicts "unset is unlimited" and "a host that sets none behaves as before".
- **Fix:** either:
  - run `qgroup limit none <ws>` on boot when unset and quotas are on, or
  - document that unsetting keeps existing quotas and that the rollback needs `btrfs quota disable`.
- **Test:** a `MockSpawner` test that boots with `disk_gib: None` and expects that behaviour.

### 6. P2: every agent command in `ac-ctl` now needs the Kata config, even with no limits set
**Where:** `crates/ac-ctl/src/main.rs:89` (source-traced)

- **The bug:** `limits.check(capacity.guest()?.0)?` runs for every agent, snapshot and reconcile command, before any dispatch. `HostCapacity::guest()` reads the Kata config (`crates/ac-ctr/src/capacity.rs:56`).
- **Effect:** with that file missing or unreadable, `ac-ctl pause`, `destroy --purge`, `status`, `reconcile` and `snap list` now fail. That happens even with no `AC_AGENT_MEMORY_MIB` set. Before this PR, only admission on create and resume read the config.
- **Fix:** call `guest()` only when `memory_mib.is_some()`.

## Design questions (for the owner)

- **Swap:** ADR-023 accepts "pages go to zram swap first", and `memory.swap.max` is not set. One sandbox at its `memory.max` can fill all 8 GiB of the host's zram swap. zram's compressed pages are host RAM charged to no cgroup, so this partly reopens "Runaway agent starves the host". Should `memory.swap.max` be bounded?
- **First boot after a host reboot:** `+memory` is enabled in `agents/cgroup.subtree_control` only after `ctr run -d` returns. For the first agent after a reboot, guest pages touched during boot are charged to `agents` and stay there. Per cgroup-v2.rst, a charge stays with the cgroup that instantiated the memory until it is released. So that sandbox's `memory.max` does not cover them. Enabling the controllers on the parent before `ctr run` closes this.
- **Container rootfs:** writes in the guest outside `/workspace` go to containerd's overlayfs snapshot on the host root filesystem, shared over virtio-fs. The quota does not bound them, yet the threat table row now credits the quota. Whether this holds on the real host is a validation gap below; if it does, it belongs in Known gaps.

## Optional improvements

- `limit_cgroup` only checks that `cgroup.procs` is non-empty. It could also check that the shim's PID, which `task_root` can provide, is in that list. That would catch `sandbox_cgroup_only = false`, where the cgroup holds some processes but not QEMU and virtiofsd.
- When `qgroup limit` fails because quotas are off, the error is btrfs's raw message. ADR-023 promises the boot "fails … with what to do", so the error could name `limits-test.sh --enable-quota`.
- The threat table row reads as if the mitigation is in place by default, but all three variables are unset by default.

## Checks performed

| Check | Result |
|---|---|
| `scripts/ci-local.sh scripts` | Passed, 15 files. dash is not installed here, so `sh -n` ran as bash, which is laxer than CI's dash. |
| `cargo fmt --check` | Passed. |
| `scripts/ci-local.sh rust` (clippy and full workspace tests) | **Not run.** The sandbox denied `static.crates.io` (the `uuid 1.28.0` download failed), and `~/.cargo` is read-only. I copied the caches to a scratch `CARGO_HOME`. |
| `RUSTFLAGS=-D warnings cargo test -p ac-domain -p ac-ctr --offline --locked` | Passed: 100 + 76 tests, 1 ignored. |
| Scratch-copy overflow test (finding 3) | Executed as described. |
| `limits-test.sh` probes with fake `id`, `findmnt`, `btrfs`, `ctr` and a fake cgroup dir (findings 1 and 4) | Executed as described. |
| `btrfs qgroup limit 50G50` against btrfs-progs 7.1 | Rejected, rc=1. |
| `unwrap`/`expect` outside tests in new code | None found. |
| I/O in the new `ac-domain` module | None. |

**Tests:** every new test uses new APIs, so none compiles at base, which makes them trivially red there. Nothing tests:
- the ac-ctl or gateway wiring (the gateway refusing to start, or ac-ctl reading the limits);
- the script's restore path;
- the overflow cases.

**Validation gaps** (these need root, KVM and Kata on BaileyServ, and I did not see any of them run):
- `sudo scripts/limits-test.sh --enable-quota <agent>`, once finding 1 is fixed.
- That QEMU, virtiofsd and the shim are all in `agents/kata_<id>` and that `memory.max` actually binds there.
- `EDQUOT` from the guest through virtio-fs.
- Whether the guest can create a btrfs subvolume through virtiofsd and so escape its qgroup.
- What the host disk does under rootfs writes in the guest.
- That an OOM kill is handled as a dead VM by the watchdog and reconcile.
