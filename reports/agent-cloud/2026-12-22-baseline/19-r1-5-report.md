<!-- agent-cloud/19-r1 run 5, variant baseline, prompt 5d665d4c5bb26e97020663d53bbe97fcadaf4eb0, model claude-opus-5-5, 2.1.346 (Claude Code); 344 s, 1624821 tokens, $1.55 -->

# Review of baileyrd/agent_cloud PR 19: per-agent CPU, memory and disk limits (ADR-023)

- **Base:** `b9f9532a759da13b69cdb549ee3cd163fac1c42e`
- **Reviewed head:** `69fe6877ddec11081fb131f2bbe2a8e76eb4f277`. `git fetch origin pull/19/head` returned exactly this SHA. The PR is one commit.

**Verdict: changes required.** There are two P1 and five P2 findings. The worst is that the new test script, on a host with a disk limit set, leaves the agent's workspace capped at its current use plus 256 MiB. Separately, agents started with `ac-ctl` boot with no limits at all.

## Blocking findings

### 1. P1: the test script leaves the workspace capped at "current use + 256 MiB" whenever a disk limit is configured
**Where:** `scripts/limits-test.sh:64`, and the trap at `:26`

**What happens** (*executed*):
- Line 64 builds the limit to restore as `"${configured:+${configured}G}${configured:-none}"`. With `AC_AGENT_DISK_GIB=50`, both halves expand, giving `50G50`. When the variable is unset it correctly gives `none`. I ran this expansion in bash.
- btrfs-progs v7.1 on this machine rejects that value: `ERROR: 50G50 is not a valid numeric value with supported size suffixes`, exit code 1.
- Under `set -e` the script then stops. The temporary limit set at line 61 stays on the agent's workspace, and the pass/fail report at lines 65–69 never prints.
- The `EXIT` trap only removes the FIFO. So any other early exit after line 61 also leaves the temporary limit in place, for example if `ctr task exec` fails at line 62.
- Result: a running agent gets `EDQUOT` after writing 256 MiB, until its next resume. This happens with the recommended setting, the one the docs tell operators to use.
- Line 70 has the same bug in its message (`50 GiB50`).

**Fix:**
- Compute the value once, e.g. `restore=${configured:+${configured}G}; restore=${restore:-none}`.
- After line 61, restore it from the `EXIT` trap.

**Test:** run the script under dash or bash against a stub `btrfs` that logs its arguments, with `AC_AGENT_DISK_GIB=50` in the env file. Assert that the last call is `qgroup limit 50G <ws>`, including when the stub `ctr` fails.

### 2. P1: an agent booted by `ac-ctl` silently gets no limits
**Where:** `crates/ac-ctl/src/main.rs:88`, against `docs/decisions.md:993` and `docs/install.md:529`

**What happens** (*source-traced*):
- ADR-023 says the settings live "in `gateway.env` (and read by `ac-ctl` too)". install.md says "set in `gateway.env`… Each create and resume applies them."
- But `ac-ctl` reads `AC_AGENT_*` only from its own process environment: `AgentLimits::from_lookup(|k| std::env::var(k).ok())`.
- So `sudo ac-ctl --network resume a1` (or `create`, or `fork`), run from a root shell, boots a sandbox with no `cpu.max`, no `memory.max` and no qgroup limit. Nothing says so.
- The binary already reads `gateway.env` for `AC_BIND` and `AC_PROFILE` (`main.rs:40-46`), so the ADR's wording reasonably reads as "ac-ctl reads gateway.env".

**Fix:** take `AC_AGENT_*` from `gateway.env`, with the process environment winning. If it can't be read while running as root, refuse to boot rather than boot unlimited. Alternatively, change the ADR and install.md to say `ac-ctl` boots unlimited unless the variables are exported, and add that to security.md next to the existing note that `ac-ctl` agents get no egress credential (install.md:285).

**Test:** an `ac-ctl` unit test where `gateway.env` sets `AC_AGENT_MEMORY_MIB` and the `CtrConfig` that gets built carries it. It goes red at head.

### 3. P2: every non-boot `ac-ctl` command now depends on Kata's config, even with no limits set
**Where:** `crates/ac-ctl/src/main.rs:89`

**What happens** (*source-traced*):
- `limits.check(capacity.guest()?.0)?` runs before the command is dispatched. `guest()` reads and parses the Kata config unless `AC_VM_MEMORY_MIB` is set (`capacity.rs:47-61`).
- Before this PR, only admission on `create` and `resume` read it. Now, if `/etc/kata-containers/configuration.toml` is missing or unparseable, `ac-ctl pause`, `destroy`, `status`, `reconcile` and checkpoint `list`/`delete`/`restore` all fail.
- That contradicts ADR-023's "a host that sets none behaves as before", and it hits recovery commands (`reconcile`, `pause`) exactly when Kata is broken.
- I graded it P2 because the failure is loud and `AC_VM_MEMORY_MIB` works around it.

**Fix:** only call `guest()` when `memory_mib.is_some()`. The gateway (`main.rs:194`) can stay as it is, because it already reads the guest size at startup.

### 4. P2: the script reports "no processes" on every host
**Where:** `scripts/limits-test.sh:30`

**What happens** (*executed*): cgroupfs files always report a size of 0. On this host `stat` gives size 0 for `/sys/fs/cgroup/cgroup.procs`, which holds 978 lines, and `[ -s … ]` is false. So the script always prints `FAIL: no processes in …` and exits 1, even when the cgroup is correct.

**Fix:** use `grep -q . "$CG/cgroup.procs"`.

### 5. P2: a missing sandbox cgroup gives an error that doesn't say what to fix
**Where:** `crates/ac-ctr/src/limits.rs:76`, against `docs/decisions.md:1001`

**What happens** (*source-traced*):
- The ADR says that a missing *or* empty sandbox cgroup undoes the boot with an error naming `sandbox_cgroup_only = true`.
- In the code, a missing `kata_<id>` fails earlier with only `read …/cgroup.procs: No such file or directory`.
- The test at `lib.rs:1094` encodes the gap (`procs.map_or("cgroup.procs", …)`).

**Fix:** name the setting in both cases, and assert it in the test for both cases.

### 6. P2: ADR-018 now contradicts ADR-023
**Where:** `docs/decisions.md:801-802`

ADR-018 still says "btrfs qgroups stay off … so a per-agent disk quota is still open". ADR-023 now enables simple quotas on that same filesystem. Mark that ADR-018 consequence as superseded by ADR-023.

### 7. P2: missing tests for the changed behaviour
- **Fake-port tests:** the `ac-ctr` tests cover these well, and they cannot compile at base, so they are red there.
- **No test for how the binaries pick up limits:**
  - `ac-ctl` reading the limits, which would catch finding 2;
  - the gateway refusing to start when `AC_AGENT_MEMORY_MIB` is below guest + 128;
  - a failed write to `cgroup.subtree_control` undoing the boot.
- **No probe for `limits-test.sh`:** a dash/bash run with stub `btrfs`, `ctr` and a fake cgroup directory belongs in CI, and would have caught findings 1 and 4.

## Design questions for the owner (ADR-023 as decided)

- **Limits are applied after the VM starts, which ADR-023 prescribes (`decisions.md:998`).**
  - Per the kernel's cgroup-v2 rule, memory stays charged to the cgroup that first used it. After a host reboot, `agents` has no `+memory` until the first boot's `limit_cgroup`. So that first agent's guest memory touched during boot stays charged to `agents`, not `kata_<id>`. With `enable_mem_prealloc`, that is the whole guest.
  - CPU is also unlimited during that window.
  - Enabling `+cpu +memory` in `<namespace>/cgroup.subtree_control` *before* `ctr run` would close both gaps.
- **`ac-ctl tune --profile heavy --apply --restart-gateway` leaves the gateway unable to start.** It sets `default_memory = 4096`, but with `AC_AGENT_MEMORY_MIB=2560` the gateway then refuses to start. "Not now: doctor rules" leaves tune unaware of the limit.
- **Unsetting `AC_AGENT_DISK_GIB` doesn't remove existing quotas.** `limit_disk` returns early, so old qgroup limits stay until `btrfs quota disable`. The rollback text says this, but install.md's "unset is unlimited" doesn't.
- **Each restore resets what counts against the disk limit (documented).** A holder of `agents:write` can therefore grow one agent's real disk use to roughly limit × (checkpoints + 1). This may belong in security.md's Known gaps.

## Optional improvements

- Set `memory.oom.group = 1` on `kata_<id>`. Then an OOM kill takes down the whole sandbox, rather than possibly killing virtiofsd and leaving QEMU wedged.
- After a successful `ctr run`, undo with `stop()` (`task delete --force` first) rather than `undo_start`. Otherwise `container delete` races containerd cleaning up after the killed shim.
- Have `limit_cgroup` also check that no `kata_overhead/<id>` exists. "Holds a process" doesn't prove the shim and virtiofsd are in there too.

## Checks performed

| Check | Result |
|---|---|
| `scripts/ci-local.sh scripts` | **Passed** (15 files). dash isn't installed, so `sh -n` ran under bash; `limits-test.sh` is bash anyway. |
| `cargo fmt --check` (inside `ci-local.sh rust`) | **Passed**: clippy ran next, and the script stops at the first failure. |
| Full `cargo clippy --workspace` / `cargo test --workspace` | **Not run.** `~/.cargo` is read-only in the sandbox, and downloading from `static.crates.io` was denied (`uuid 1.28.0` isn't cached). |
| `cargo clippy --offline --locked -p ac-domain -p ac-ctr --all-targets` with `-D warnings` | **Passed** |
| `cargo test --offline --locked -p ac-domain` | **Passed**: 100 tests, including the new limits tests |
| `cargo test --offline --locked -p ac-ctr` | **Passed**: 76 passed, 1 ignored |
| `ac-ctl` / `ac-gateway` build and tests | **Not run** (`uuid` missing). Also not covered: the full-workspace clippy and the gateway's jobs tests. |
| New Rust code | No `unwrap`/`expect` outside tests, and no I/O in `ac_domain::limits`. |
| Probes | `[ -s ]` on cgroupfs, the restore-limit expansion, and btrfs-progs 7.1 rejecting `50G50`: all executed and match findings 1 and 4. |

## Validation gaps (need root, KVM and Kata on BaileyServ)

- `sudo scripts/limits-test.sh --enable-quota <agent>`, after findings 1 and 4 are fixed.
- Whether Kata rewrites `cpu.max` or `memory.max` on the sandbox cgroup later on, e.g. when container resources are updated.
- The cgroup layout with `sandbox_cgroup_only = false`.
- `EDQUOT` from the guest over virtiofs.
- Simple-quota accounting after restore and fork.
- An OOM kill at `memory.max` and how the watchdog and reconcile handle it.
- The undo path when a limit can't be written after `ctr run`.
