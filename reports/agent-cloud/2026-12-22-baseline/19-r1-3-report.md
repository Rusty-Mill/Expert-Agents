<!-- agent-cloud/19-r1 run 3, variant baseline, prompt 5d665d4c5bb26e97020663d53bbe97fcadaf4eb0, model claude-opus-5-5, 2.1.346 (Claude Code); 330 s, 1484180 tokens, $1.40 -->

I found five defects, so the verdict is **changes required**.

- **Repository:** baileyrd/agent_cloud, PR #19
- **Base:** `b9f9532a759da13b69cdb549ee3cd163fac1c42e`
- **Reviewed head:** `69fe6877ddec11081fb131f2bbe2a8e76eb4f277`. `git fetch origin pull/19/head` returned the same SHA.
- **Scope:** one commit, "Per-agent CPU, memory and disk limits (ADR-023)".

## Blocking findings

### 1. P1: `limits-test.sh` leaves the 256 MiB trial quota on a live workspace whenever a disk limit is configured
- **Where:** `scripts/limits-test.sh:58–64`
- **What happens (executed):**
  - Line 64 builds its argument as `"${configured:+${configured}G}${configured:-none}"`. When `AC_AGENT_DISK_GIB=50`, both halves expand, so the argument is `50G50`. I confirmed this under bash.
  - btrfs-progs v7.1 rejects that value before it touches the path: `ERROR: 50G50 is not a valid numeric value with supported size suffixes`, exit 1. I ran this locally.
  - Under `set -e` the script then exits 1 before it prints the result. The `EXIT` trap (line 25) only kills the FIFO holder.
  - The workspace is left with the trial limit from line 61 (current use + 256 MiB). The tenant gets `EDQUOT` until the agent's next resume.
- **Same leak on any configuration (executed):** if `ctr task exec` fails at line 62 (the VM died, a timeout, Ctrl-C), `out=$(gx …)` exits under `set -e` the same way. I confirmed this with a bash probe. If `AC_AGENT_DISK_GIB` is unset, `limit_disk` never rewrites the quota, so the trial limit stays for good.
- **Why it matters:** ADR-023 says "the configured limit put back after". That is false on every run where a disk limit is set.
- **Line 70 has the same bug:** it echoes `50 GiB50`.
- **Fix:**
  - Use `if [ -n "$configured" ]; then lim=${configured}G; else lim=none; fi`.
  - Restore the limit from the `EXIT` trap once the trial limit has been set.
  - Strip quotes from the value read out of `gateway.env`.
- **Test that should go red:** a dash/bash unit run of the restore-argument function with `configured` set to `""`, `50` and `"50"`, and a fake `btrfs` on `PATH` that records its argv while `ctr` fails.

### 2. P1: `ac-ctl create` and `resume` boot agents with no limits on a configured host
- **Where:** `crates/ac-ctl/src/main.rs:88`
- **What happens (source-traced):**
  - ADR-023 (decisions.md:993) says the settings are "in `gateway.env` (and read by `ac-ctl` too)".
  - `ac-ctl` actually reads them only from its own environment: `AgentLimits::from_lookup(|k| std::env::var(k).ok())`. It reads `GATEWAY_ENV` only for `AC_BIND` (main.rs:40–53).
  - `sudo ac-ctl create a1` (sudo drops the environment) on a host whose `gateway.env` sets all three limits therefore gets `AgentLimits::default()`. It boots with no `cpu.max`, `memory.max` or quota, and logs nothing.
- **Why it matters:** `ac-ctl` create and resume are a supported path (ADR-016 at decisions.md:670 and :692; install.md:445). The limit is silently not applied, and the ADR claim is false.
- **Fix:** fall back to the last `KEY=` line of `gateway.env`, as `gateway_bind` does, or refuse to boot when that file cannot be read. Print the limits in effect.
- **Test that should go red:** a unit test where the environment is unset and a `gateway.env` text holds `AC_AGENT_MEMORY_MIB=2560`, expecting `memory_mib == Some(2560)`.

### 3. P2: Oversized limit values wrap into tiny limits instead of being refused
- **Where:** `crates/ac-domain/src/limits.rs:123` (`m << 20`) and `:129` (`g << 30`)
- **What happens (executed with `rustc -C debug-assertions=on`):**
  - `AC_AGENT_MEMORY_MIB=17592186044417` gives `memory.max` = 1048576 bytes, and `check(2048)` still passes. The first boot is OOM-killed.
  - `AC_AGENT_DISK_GIB=17179869184` gives a qgroup limit of 0 bytes; one more gives 1 GiB.
- **Why it matters:** ADR-023 says "Zero or anything malformed refuses the start." A left shift drops high bits without panicking, even in debug builds.
- **`check()` has a related overflow:** `guest_mib + MIN_OVERHEAD_MIB` overflows the same way when `AC_VM_MEMORY_MIB` is huge.
- **Fix:** use `checked_mul(1 << 20)` and `checked_mul(1 << 30)`, refuse values above a sane ceiling at parse time, and use `checked_add` in `check()`.
- **Test:** extend `malformed_values_name_their_variable` with these values.

### 4. P2: Unsetting `AC_AGENT_DISK_GIB` does not remove a quota that was already applied
- **Where:** `crates/ac-ctr/src/limits.rs:299–301`; `deploy/gateway.env:18`; decisions.md:995
- **What happens (source-traced):**
  - The docs say "unset is unlimited" and "applied on every create and resume".
  - `limit_disk` returns early when there is no limit, so a workspace limited at 50 GiB keeps 50 GiB on every later boot after the variable is removed.
  - The CPU and memory limits do reset, because Kata makes the cgroup fresh on each boot.
- **Fix:** either run `btrfs qgroup limit none <ws>` on subvolume workspaces when quotas are enabled, or document that only `btrfs quota disable` removes the quota.
- **Test:** an `ac-ctr` fake-port test with `disk_gib: None` on a subvolume, asserting a `qgroup limit none` call (or no call, if you choose the docs fix).

### 5. P2: `memory.max` misses guest RAM touched before the controller was enabled, so "guest RAM included" is not fully true
- **Where:** `crates/ac-ctr/src/lib.rs:552` and `crates/ac-ctr/src/limits.rs:68–73`
- **What happens (source-traced against the kernel's cgroup-v2 docs):**
  - The adapter writes `+memory` to `<ns>/cgroup.subtree_control` only after `ctr run -d` returns.
  - The ADR's own Facts say `agents` passes only `cpuset cpu`. Until the write, every page QEMU faults in, including the guest RAM touched while the guest kernel and container start, is charged to `agents`.
  - The kernel's cgroup-v2 doc, "Memory Ownership": "A memory area is charged to the cgroup which instantiated it and stays charged to the cgroup until the area is released."
  - So for the first boot after `agents` is created (at least after each host reboot, when Kata creates it), those pages never count against `kata_<id>`. That sandbox can hold `memory.max` plus its boot-time pages. The excess is bounded by guest size.
- **Fix:** create `<cgroup_root>/<ns>` if it is missing and enable the controllers before `start_container`. Keep the per-sandbox `cpu.max` and `memory.max` write after start, which is the ordering ADR-023 settled.
- **Test:** a fake-port test asserting `subtree_control` is written before the `ctr run` argv is logged.
- **Host check:** compare `memory.current` of `kata_a1` with its `/dev/shm` pages on the first boot after a reboot.

### Also P2: `ac-ctl` commands that never boot now fail when Kata's config is unreadable
- **Where:** `crates/ac-ctl/src/main.rs:89`
- **What happens (source-traced):** `limits.check(capacity.guest()?.0)` now runs for every fleet command (`pause`, `destroy`, `status`, `snap`, `reconcile`), even with no memory limit set. If `AC_KATA_CONFIG` is missing or lacks a parsable `default_memory`, those commands now fail; before, only admission read that file.
- **Fix:** call `guest()` only when `memory_mib.is_some()`.

## Design questions for the owner
- Restoring a workspace resets its quota count; the ADR says so. A caller with `agents:write` can therefore repeat checkpoint, restore and write, and the agent's total disk use grows past `AC_AGENT_DISK_GIB`. The old charge is only freed when the checkpoints are deleted. Is that acceptable for jobs tokens that are combined with `agents:write`?
- With the recommended `AC_AGENT_CPUS=2` on 2 vCPU guests, the throttling check in `limits-test.sh` sits right at the guest's own ceiling. It may report "no throttling" even though `cpu.max` is set. Loading more than `default_vcpus`, or setting a temporary lower `cpu.max` for the test, would settle it.

## Optional improvements
- When quotas are off, the boot error is btrfs's raw message. ADR-023 says the failure should say what to do (`btrfs quota enable --simple <mount>`).
- `stat()` in `limits-test.sh` shadows `/usr/bin/stat`; rename it to something like `cgstat`.

## Checks performed
- **PR head:** fetched and matches the given head SHA.
- **`scripts/ci-local.sh scripts`:** passed (15 files). dash is not installed here, so it fell back to bash's `sh -n`, which is laxer than CI's dash.
- **`scripts/ci-local.sh rust`:** could not run. Network access to github.com and static.crates.io was denied by the sandbox, and `uuid 1.28.0` is not in the local cache.
  - Offline instead, with a scratch `CARGO_HOME` and `CARGO_TARGET_DIR`:
    - `cargo fmt --check`: passed.
    - `cargo clippy -p ac-domain -p ac-ctr --all-targets --locked` with `-D warnings`: exit 0.
    - `cargo test -p ac-domain`: 9 limits tests passed.
    - `cargo test -p ac-ctr`: 76 passed, 1 ignored, including the 5 new ones.
  - **Not run:** `ac-ctl` and `ac-gateway` (they need the missing crate), and the workspace-wide clippy and test.
- **New tests at base:** not run. The new `ac-ctr` tests use the new `CtrConfig` fields, so they cannot compile at base.
- **Code scan:** no `unwrap` or `expect` outside tests, and no I/O in `ac_domain::limits`.
- **Probes I ran:** the bash expansion and `set -e` behaviour behind finding 1, btrfs-progs 7.1 size parsing, and the Rust shift wrap behind finding 3.

## Validation gaps (need root, KVM, Kata or btrfs)
- Run `sudo scripts/limits-test.sh --enable-quota a1` on BaileyServ after fixing finding 1. Until then:
  - Writing `subtree_control` on `agents` is untested (it would get EBUSY if `agents` held processes).
  - It is unknown whether Kata later rewrites `cpu.max` or `memory.max` on the sandbox cgroup.
  - `EDQUOT` passing through virtiofs to the guest is unverified.
  - The `btrfs qgroup show -re --raw -f` column layout that `used` relies on is unverified.
- A reboot followed by the first boot would settle finding 5.

## Verdict
**changes required**
