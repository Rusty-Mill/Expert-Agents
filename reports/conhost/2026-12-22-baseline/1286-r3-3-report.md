<!-- conhost/1286-r3 run 3, variant baseline, prompt 46c2f9ac12652e849b0172ee239ded9e63e93348, model claude-opus-5-5, 2.1.346 (Claude Code); 243 s, 1334632 tokens, $1.27 -->

# Review of Rusty-Mill/rusty_mux PR 1286: ending clients still attached after the close grace (#1259)

**Verdict: changes required.** Both earlier findings are fixed in the code. The fix for K2 left two places in the docs describing the old behaviour, and those are the only blocking findings. Both are P2.

- **Repository / PR:** Rusty-Mill/rusty_mill #1286
- **Base:** `2478d63c4b2a52b8a2d4fcd58eb338f40b8feee7`
- **Reviewed head:** `0ce71b34538a70c4fe5a334d2adb787dbe9b30b6`. `git fetch origin pull/1286/head` gave this SHA, and it is also `HEAD`.

## Prior findings at this head

- **K1 (P1), fixed in code.** `ClientProcess::open(pid, tid)` (`platform-windows/src/condrv.rs:281`) now works in three steps:
  1. It opens the CONNECT thread with `THREAD_QUERY_LIMITED_INFORMATION`.
  2. It requires `GetProcessIdOfThread == pid`, and returns `InvalidInput` otherwise.
  3. Only then does it call `OpenProcess`. The open thread handle keeps a reference to its process, so the pid can't be freed between the check and the open.
  - `tid` is the descriptor's `object` (`console.rs` CONNECT arm). The driver fills it in, not the client, so a client can't use it to point at someone else.
  - If the open fails, `Engine::track` (`runtime.rs:893`) only logs it, so that client is never ended.
  - One gap remains: a new process could reuse both the dead client's pid and one of its thread ids. This is stated in the change fragment's limitations and in §7.3.
  - The guarding tests are Windows-only, so I could not run them: `a_client_is_opened_only_through_its_connect_thread` (platform-windows) and `a_client_not_reached_through_its_connect_thread_is_never_ended` (runtime).
- **K2 (P2), fixed in code.** `end_survivor` (`rusty_term/src/backend/own.rs:198`) now kills the child in both cases:
  - when `wait_shut_down` timed out (`done = false`);
  - when it returned `true` but the child is still running 250 ms later (`SETTLE`).
  - The guarding test is `a_child_alive_after_the_host_is_done_is_killed`, also Windows-only and not run. The fix left two docs out of date (F1 below).

## Blocking findings

**F1 (P2): two docs still say the shell is killed only if the host fails to shut down.**
- **Where:**
  - `docs/projects/term/conhost/design.md:359` (§4.5 Drop row): "Only if the host hasn't shut down by then is the direct child killed".
  - `crates/libs/ui/rusty_term/src/backend/own.rs:172` (`OwnHandle` Drop doc comment): "Only a host that fails to shut down in time leaves the child to be killed."
- **Trace (source-traced):**
  1. The engine hits an engine error mid-session. `Engine::run` tears down with `kill_at = None`.
  2. `reap` returns at once and `set_shut_down` latches.
  3. `wait_shut_down(6 s)` returns `true`.
  4. `end_survivor(child, true)` waits 250 ms, finds the shell alive and calls `kill_single`.
  - Both docs say no kill happens on this path. Two other texts agree with the code instead: §7.3's new bullet ("the direct child is still killed by the consumer's Drop (§4.5)") and the fragment ("rusty_term still kills its own shell"). So the design doc now contradicts itself.
- **Fix:** reword both places, for example: "The direct child is killed if it is still running once the host has shut down (after a 250 ms settle) or once the 6 s wait runs out."
- **Regression test:** the existing `a_child_alive_after_the_host_is_done_is_killed` already covers the behaviour. This is a docs-only fix.

**F2 (P2): §7.3 says "Nothing waits on that thread", but rusty_term waits up to 6 s for it.**
- **Where:** `docs/projects/term/conhost/design.md:589`.
- **Trace (source-traced):**
  - The engine thread sleeps in `reap` (`runtime.rs:632`) until `close_started + 5 s`, and only then calls `set_shut_down`.
  - `OwnPtyMaster::wait_shut_down` waits on that latch. `OwnBackend::drop` → `Reaper::join` → `shut_down` blocks on it for up to 6 s before rusty_term exits.
  - The design's own §11.2 row (line 943) and §4.5 row (line 359) describe that wait.
  - `reap`'s doc comment gets it right ("only this thread and a caller of `OwnPtyMaster::wait_shut_down` wait").
- **Fix:** change the sentence to "Nothing joins that thread; `wait_shut_down` waits on the latch it sets afterwards."
- **Regression test:** none needed (docs only).

## Design questions

None. Killing clients 5 s after CTRL_CLOSE differs from conhost, which never ends a client itself. That difference is recorded in §5.10 V9 and V10, and Nano approved it on 2026-10-31. Its reason still holds: under ConPTY, a client of a closing console is ended anyway once its CTRL_CLOSE handler returns or times out at about 5 s.

## Optional improvements

- §10 has no row for #1259. The work is a lifetime follow-up to PR 8; adding a line to row 8's "As built" text or to row 10 would give it a scope anchor.
- The D2 admission for `OpenThread`, `GetProcessIdOfThread` and `THREAD_QUERY_LIMITED_INFORMATION` is marked "pending Nano's and Dottius's co-sign". That is a merge-process item for the owner, not a code defect.

## Step 1: what the diff touches

- **CONNECT** now emits `Joined{pid, tid}` before the reply. The design cites conhost reading pid/tid from `Descriptor.Process` and `Descriptor.Object` (`src/server/IoDispatchers.cpp:431`, `ConsoleHandleConnectionRequest`).
- **DISCONNECT** of a pid's last connection emits `Left`.
- **Close path:** `GraceExpired` emits `Kill` for each pid still attached, then `CloseServer`.
- **conhost's own tests:** none found that cover ending clients, and none could exist, since conhost never does it.
- **Clients that depend on it:** cmd `start /b` grandchildren and `ping -t`-style programs that ignore console errors (S1).

## Step 2: failure classes

- **Containment:** open and terminate errors are logged and never propagated with `?`. A bogus `tid` fails closed (the `u32::MAX-3` tests). Only a successful CONNECT emits `Joined`; there is a unit test for that.
- **Retained memory:** the change adds no byte buffers. It holds one `ClientProcess` per pid in `clients` and in `doomed`, bounded by the §6.1 client limit.
- **Amplification:**
  - Kills are deduplicated by pid (`BTreeSet`; test `the_grace_ends_each_attached_process_once…`).
  - The reaper starts one thread per original handle dropped, and drops finished ones on each `run`.
- **Boundaries:**
  - No byte or encoding paths changed.
  - On timing: a client that joins late gets whatever is left of the 5 s (V10). If `close_started` is unset, `kill_at` falls back to `now + 5 s`.
- **Custody:**
  - The child moves into the reaper closure, and `OwnBackend::drop` joins it.
  - Inside `gui::run`, `app` is dropped before `backend` is dropped in `main`. In the TUI, `reader` is dropped before `backend` (or, after a join, the wait runs inline).
  - If no thread can be spawned, the wait runs inline.
  - Engine error or panic: no kills, but the latch is still set and the shell is still killed (K2).
  - If the host process itself is killed, nothing ends the clients; this is documented.

## Step 4: tests

- **Fixture `synthetic-backpressure.txt` (`expect kill 7`):** I ran the head's fixture against the base code, and it fails there ("kill 7" missing). It guards the change.
- **New `console.rs` tests:** they use `Effect::Joined`, `Left` and `Kill`, which don't exist at base, so they can't pass there.
- **Reaper tests:** new module, so red at base by construction.

## Checks run

| Check | Result |
|---|---|
| `python3 .github/scripts/changes.py check` | passed: 562 fragments ok |
| `cargo test -p rusty_conhost` (Linux) | passed: 186 passed, 0 failed; `own_pty` has 0 tests on Linux |
| `cargo test -p rusty_term --lib reaper` | passed: 4 passed |
| `cargo clippy -p rusty_conhost -p rusty_term --all-targets -- -D warnings` (Linux) | clean |
| Head fixture against base code | fails as expected (the guard works) |

## Validation gaps

- **Windows-only tests, not run.** No Windows target is installed and I can't run Windows: the `runtime.rs` engine tests, `own_pty.rs` (the kill bound and grandchildren tests), the `platform-windows` `condrv` test, and the `rusty_term` `own.rs` tests (including K1's and K2's guards). The Windows `cfg` code was not compiled or linted either.
- **conhost source not checked.** The sandbox denied github.com, so I could not clone microsoft/terminal at `09beddc6`. The `IoDispatchers.cpp:431` claim that `Descriptor.Object` is the CONNECT thread id is the author's citation, not verified by me. To settle it, read that line, or run a probe that logs `connect.object` next to `GetCurrentThreadId()` from the client.
- **Author-reported behaviour.** "ConDrv does not keep a waiting client referenced" (Beast, 2026-10-31) can't be checked here. The tid-pinning design is the right response either way.
- **CI.** I did not see CI or `required-gate` results for this head.
