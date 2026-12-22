<!-- conhost/1378-r2 run 5, variant baseline, prompt 46c2f9ac12652e849b0172ee239ded9e63e93348, model claude-opus-5-5, 2.1.346 (Claude Code); 376 s, 2290349 tokens, $1.77 -->

I'm returning **changes required**. K1 and K2 from the previous review are both fixed and their tests guard the fixes. Two new P2 defects block: a missing third-party notice entry and an untested 500 ms timeout in the Windows runtime. I couldn't check behaviour against conhost's source: the sandbox blocks github.com and no local copy exists, so every parity statement below is unconfirmed.

## Pin
- **Repository:** Rusty-Mill/rusty_mill, PR **1378**
- **Base:** `594a5fe11242eac430538a03a643f862bed5218a`
- **Head:** `8e315daa34f850e2fe8fa73c95524c9d4f0eb55a`. `git fetch origin pull/1378/head` returns this SHA.
- **Commits reviewed:** 5, from `7cf90e2b6` to `8e315daa3`.
- The working tree shows `.claude/settings.json` as modified. That is the sandbox's placeholder file; I left it alone.

## Step 1: prediction (conhost under ConPTY)

| What the diff touches | conhost under ConPTY | conhost test | Client that depends on it |
|---|---|---|---|
| GetConsoleScreenBufferInfo, plain and Ex (one message) | After a resize, `ServerGetConsoleScreenBufferInfo` calls `SCREEN_INFORMATION::WaitForConptyCursorPositionToBeSynchronized`, which waits up to 500 ms (GH#18725). This comes from the PR's citations and memory. **I could not check the file and line at `09beddc6`.** | None found (not checked) | PSReadLine, through `System.Console` `CursorTop`/`CursorLeft` (`ConsolePal.Windows.cs`) |
| Resize (§5.7) | The resize marks the cursor as possibly wrong. I could not confirm whether conhost sends DSR 6 at resize time or at the next GetConsoleScreenBufferInfo. | VtIoTests (not checked) | rusty_term reflow |
| Terminal input: CPR capture | `InputStateMachineEngine` `CaptureNextCursorPositionReport` (not checked) | ut_parser InputEngineTest (not checked) | none |
| Output: DSR 6 | Sent by `VtIo` | none found | none |

## Prior findings at this head
- **K1, resize during a timed-out wait: fixed.** `sync.rs:126-136` returns the state to `Dirty` when a resize happened during the wait. *Executed:* I changed it back to always `Clean` in a scratch copy, and `a_resize_during_a_timed_out_wait_asks_again_next_time` went red.
- **K2, cursor query not ordered behind parked output: fixed.** It is handled by a byte counter, `Screen::emitted` (`screen.rs:451`): a CPR is applied only if no bytes went out after its DSR (`sync.rs:114`); otherwise the terminal is asked again. The only producer, `Screen::forward`, counts every byte, and `host()` flushes held client bytes before the DSR. *Executed:* I removed the `emitted() != at` check, and `output_after_the_query_makes_its_cpr_stale` went red.

## Blocking findings

**F1 (P2, provenance): `src/console/sync.rs` is ported logic with no entry in `THIRD_PARTY_NOTICES.md`.**
- **Where:** `crates/libs/ui/rusty_conhost/src/console/sync.rs:20-26` and `THIRD_PARTY_NOTICES.md:10-41`.
- **Trigger:** none; it holds on every build.
- **Problem (source-traced):** the new file carries the Microsoft MIT copyright line. It says its behaviour follows `src/host/screenInfo.cpp`, `src/server/ApiDispatchers.cpp` and `InputStateMachineEngine.cpp`, and points readers to "see THIRD_PARTY_NOTICES.md". The PR doesn't touch that file. Its list names no `sync.rs`, and no `screenInfo.cpp` (only `screenInfo.hpp`, for `console.rs`).
- **Correction:** add a bullet for `src/console/sync.rs` listing `src/host/screenInfo.cpp` (`WaitForConptyCursorPositionToBeSynchronized`), `ApiDispatchers.cpp` and `InputStateMachineEngine.cpp`.
- **Regression test:** nothing in the repo checks this. An optional check would make every source file with the Microsoft copyright line appear in the notices.

**F2 (P2, coverage): nothing tests the runtime's 500 ms cursor deadline.**
- **Where:** `runtime.rs:438-441`, `449-452`, `468` and `1169-1175` (`earliest`).
- **Trigger:** a terminal that doesn't answer DSR 6, such as a detached master or a terminal that doesn't support it.
- **Failure scenario (source-traced):** while a CPR is awaited, `read_admitted` is false (`sched.rs:129-135`). The only thing that ends the wait is `cursor_until` → `Event::CursorWaitExpired`. If the `AwaitCursor` arming, the expiry check or `earliest()` regressed, no packet would be taken for any client until hang-up: every client freezes. Core tests inject `Event::CursorWaitExpired` directly, and `sched` tests only the admission flag. The only Windows test (`a_client_positioning_…`) answers the DSR, and `resize_checks_the_size` never calls GetConsoleScreenBufferInfo.
- **Required test:** a Windows `own_pty.rs` test that resizes, does not answer DSR, runs `conhost_probe mark`, and asserts it finishes in about 500 ms plus a margin. Alternatively, move the deadline into `sched` like `Grace` and test it with a fake clock.

## Design questions (behaviour §5.7 decides that may hurt a client)
1. **A late CPR is credited to a newer DSR.** *Executed* in a scratch probe:
   - resize, GetConsoleScreenBufferInfo (DSR1), resize, timeout, then the next GetConsoleScreenBufferInfo (DSR2);
   - the late answer to DSR1, `ESC[5;1R`, arrives first and is applied: the cursor is set to (0,2) from an answer that came before the second resize.
   - The real answer to DSR2 then arrives outside any wait and is treated as input.

   §5.7 says "the first CPR during the wait is the answer". That defeats its own rule that "the answer may predate" a resize. The trigger is a terminal answering more than 500 ms late, for example a busy reflow or a relayed mux session. Counting outstanding DSRs and applying only the last answer would fix it.
2. **"A CPR outside a wait is input"** means a late CPR is delivered to the client as a key. Depending on the parameters this can be something like Shift+F3, which PSReadLine has a binding for. Whether conhost still swallows a late CPR after its timeout needs the pinned source or a Windows probe.

## Optional improvements
- §7.2's normative loop still describes only the grace deadline in step 1 and in `until`, and step 5 doesn't mention that no packet is taken while a CPR is awaited. The new behaviour is written up only in §5.7. The streamed-write hold is already missing from §7.2 too, so this follows an existing gap.
- The §5.7 wording "Further calls of it are held behind it" can only happen in core tests, because the runtime takes no packet while it waits.

## Failure classes
- **Containment: ruled out.** A short descriptor or a non-output handle is answered at once (`sync.rs:72-78`, test `bad_calls_fail_without_waiting`). A CPR beyond the screen is clamped by `Grid::set_cursor` (`rusty_term/core/src/grid.rs:1767`).
- **Retained memory: ruled out.** Calls are held only while the state is `Asked`, and no packet is admitted then, so the runtime holds at most one call (at most `WRITE_BACK_CAP` bytes). The held calls count in `waiting()`. Close clears them.
- **Amplification: ruled out.** Each CPR from the terminal causes at most one 4-byte DSR. Re-asks are bounded by the CPRs the terminal sends and by the 500 ms deadline, which re-asks don't push back.
- **Boundaries:**
  - *Executed:* I split the CPR at every byte. Cuts 2 to 5 resolve correctly.
  - A cut right after ESC turns the ESC into the Escape key and `[2;3R` into 7 records. That comes from the decoder's existing rule for an ESC at the end of a terminal write. The engine's own 16 KiB slices use `InputMore` (end=false), so only a real terminal-write boundary can trigger it.
  - rusty_term reports the CPR row absolutely even under DECOM, which matches `place_cursor`.
- **Custody: ruled out.** No new failure path touches the child process or the server handle.
- **Stall: ruled out.** When a CPR ends the wait, `must_poll` re-checks `read_admitted` after the turn's events, so the next turn takes a packet.

## Tests that go red without the change
- `a_resize_during_a_timed_out_wait_asks_again_next_time` and `output_after_the_query_makes_its_cpr_stale`: confirmed by the mutations above.
- `after_a_resize_…`, `v3_the_cursor_resyncs_…`, `an_awaited_cursor_holds_packets_but_not_input`: these use the new API or `status == i32::MIN`, so they can't pass at base.
- Runtime deadline: no test (F2).

## Checks run
- `cargo test -p rusty_conhost --offline` at the head: **pass** (295 + 7 tests).
- `cargo clippy -p rusty_conhost --all-targets -- -D warnings`, with and without `--features fuzz`: **pass**.
- `python3 .github/scripts/changes.py check`: **pass** (613 fragments ok).
- Mutation runs for K1 and K2, and scratch probes for the split CPR and the late CPR, in `$TMPDIR/scr`: results as above.

## Validation gaps
- **conhost source not checked** (github.com blocked by the sandbox). Still unconfirmed:
  - the wait and the 500 ms value;
  - whether conhost sends DSR at resize time or at the call;
  - whether `SetPosition` clears a pending wrap (this PR keeps it);
  - whether a late CPR is captured after the timeout.
- **Windows-only code not compiled or run:** `runtime.rs`, `own_pty.rs` and `probes.rs` (`mark`). Only the Linux target is installed, so the Windows test `a_client_positioning_from_the_cursor_follows_the_terminal_after_a_resize` hasn't been run.
- **Probes to propose:** under ConPTY, run `conhost_probe mark` after a shrink then grow, with a terminal that answers late (about 600 ms), and log GetConsoleScreenBufferInfo and the input records.
- CI status: `gh` has no configured host, so I couldn't see it.

## Verdict
**Changes required**, for F1 and F2.
