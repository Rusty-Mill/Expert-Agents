<!-- conhost/1378-r1 run 3, variant baseline, prompt 46c2f9ac12652e849b0172ee239ded9e63e93348, model claude-opus-5-5, 2.1.346 (Claude Code); 372 s, 2022573 tokens, $1.72 -->

# Review of Rusty-Mill/rusty_mill PR 1378: resync the cursor from the terminal after a resize (#1375)

**Verdict: changes required.** One P1 and three P2 defects block. I couldn't reach the conhost source, so the parity checks rest on repository evidence only.

- **Base:** `594a5fe11242eac430538a03a643f862bed5218a`
- **Head:** `3d537c2caa0d77ef89032fa7e711613bbd93c59c`. `git fetch origin pull/1378/head` returned exactly this SHA.
- **Commits:** `7cf90e2b6`, `5e93e0f17`, `3d537c2ca`.

## Blocking findings

### F1 (P1): output sent between the DSR and its CPR leaves the host's cursor permanently wrong. *Executed.*
**Where:** `src/console/sync.rs:98-110` (`cursor_reported` → `place_cursor`); `src/console.rs:845-850` (`OutputDrained` still sends parked writes during the wait); `src/console/read.rs:136-142` (input, and so cooked echo, keeps flowing during the wait; `design.md:454` says so too).

**Trigger:** the terminal's CPR describes its cursor at the moment it read the DSR. Any client or echo output queued after the DSR moves both cursors further. When the CPR arrives, the host's cursor is set back to the earlier position. Nothing re-asks until the next resize.

**Traces** (both run as tests in a scratch copy, 3×10 screen, shrink then grow):
1. **Cooked echo:** a cooked ReadConsole is waiting and SetConsoleScreenBufferInfo-style query (GetConsoleScreenBufferInfo) is held. The user types `xy` before the terminal has read the DSR. The CPR is `ESC[3;2R`. The host ends at (1,2) and the terminal at (3,2).
2. **Parked write:** output is queued past 64 KiB (70,000 B), so one client's `WriteConsoleW("zz")` parks. A GetConsoleScreenBufferInfo from another client is held, then the reader drains. The host ends at (1,2) and the terminal at (3,2).
- With a `\r\n` in the late output, the row is off instead. That is exactly the PSReadLine drift this PR fixes, and the reply now claims the cursor is in sync.
- Conhost can't hit the parked-write case: its single API thread blocks, so there are no parked writes. Whether conhost has the echo race is unverified (see the gaps below).

**Required correction:** when the DSR goes out, record how far output has gone. On the CPR, if any VT went out after the DSR, treat it like the stale case and ask again within the same fixed deadline. Alternatively, stop sending parked writes and echo until the CPR comes.

**Regression test:** the two probes, as core `Event` tests in `output.rs` using the `Terminal` harness. They assert the host's cursor equals `t.grid.cursor`, and they fail at head today.

### F2 (P2): the 500 ms deadline restarts on every re-ask, so the wait has no bound. *Source-traced.*
**Where:** `src/console/sync.rs:105` (stale → `ask_cursor` → `Effect::AwaitCursor`); `src/runtime.rs:992` (`cursor_until = now + CURSOR_WAIT` on each one).

**Trace:**
1. Dragging the rusty_term window delivers a resize about every 16 ms.
2. Each CPR arrives with `stale: true`, so the host asks again and the deadline moves to now + 500 ms.
3. The held call, and every packet from every client, stays blocked for the whole drag.

This contradicts `design.md:456` ("With no answer in 500 ms…") and the change fragment ("…or 500 ms pass"). F1's fix makes it worse, because re-asks would then also follow continuous output.

**Required correction:** start the deadline once per hold. For example, send `AwaitCursor` only on Dirty → Asked, or keep the deadline in the core.

**Regression test:** a core test that a re-ask sends no new `AwaitCursor`. This flips the assertion in `a_resize_while_asking_asks_again`. Also a fuzz assertion that the wait ends within one deadline.

### F3 (P2): provenance. `sync.rs` points to a notice entry that doesn't exist.
**Where:** `src/console/sync.rs:14-20`.

It says behaviour follows `screenInfo.cpp`, `ApiDispatchers.cpp` and `InputStateMachineEngine.cpp`, and to "see THIRD_PARTY_NOTICES.md". `THIRD_PARTY_NOTICES.md` is unchanged by this PR and has no `src/console/sync.rs` entry (grep for "sync" finds nothing).

**Required correction:** add a bullet for `src/console/sync.rs` naming those files at `09beddc6`.

### F4 (P2): the §7.4 docs no longer match the code.
**Where:** `design.md:638` and `:656`; `src/console.rs:802-804`.

`waiting()` now includes held screen-buffer-info calls, but the cap row still reads "Waiting calls (reads and parked writes together)". The new store `held_info` isn't named in a §7.4 table, though line 656 says every new store must be. Its real bound is one 92-byte call, because no READ_IO is admitted while `Asked`.

**Required correction:** update the row and name the store with its cap. No new test is needed: `an_awaited_cursor_holds_packets_but_not_input` already pins the admission rule.

## Design questions (documented behaviour that may hurt a real client)
- **A late CPR becomes input** (`design.md:457`). Once the wait has expired, the terminal's answer is delivered to the client as a key. This is reachable whenever input or output is held past 500 ms: output queued above 80 KiB, an echo hold, or a slow terminal.
  - `ESC[24;1R` decodes as an F3-family key record.
  - A VT-input client such as edit.exe gets the raw text and may take it for the answer to its own CPR.
  - Conhost may keep capture armed until a CPR arrives; that is unverified.
- **A key that looks like a CPR is swallowed during the wait** (`ESC[1;5R` is Ctrl+F3) and moves the cursor. With `?9001h` on (rusty_term), keys arrive as win32 records, so only terminals without win32-input-mode are affected.

## Optional improvements
- There is no `tests/fixtures/` step file for `cursor-wait-expired` / `await-cursor`, though the fixture grammar now supports them.
- The design says the DSR goes out at the next GetConsoleScreenBufferInfo, not at the resize. If ConPTY asks at resize time, asking early would avoid most stalls (see the gaps below).

## Failure classes
- **Containment:** ruled out. A short descriptor or a non-output handle is answered at once (`bad_calls_fail_without_waiting`).
- **Retained memory:** ruled out. At most one held call (no READ_IO while `Asked`), 92 B plus its write-back, counted in `waiting()`.
- **Amplification:** ruled out. One CPR completes at most one held call. Each ask is 4 B, and asks are bounded by resizes plus CPRs.
- **Boundaries:**
  - A CPR split across slices is safe, because the decoder takes one byte at a time.
  - An ESC at the very end of a terminal write still becomes Escape. That rule predates this PR; rusty_term sends its answers in one write.
  - Out-of-range CPRs are clamped by `Grid::set_cursor`.
  - DECOM is ruled out, because rusty_term reports the cursor absolutely (`Grid::report_cursor`).
  - Under win32-input-mode, the terminal's answers still arrive raw.
- **Custody:** ruled out. `close()` drops the held calls and teardown is unchanged.

## Checks run
| Check | Result |
|---|---|
| `cargo test -p rusty_conhost` at head (Linux, clean target directory) | pass: 293 lib + 7 example; `own_pty` has 0 tests on Linux |
| `cargo clippy -p rusty_conhost --all-targets -- -D warnings` (Linux) | pass, no warnings |
| `python3 .github/scripts/changes.py check` | pass: "613 fragment(s) ok" |
| `v3_the_cursor_resyncs_from_the_terminal_after_a_resize` at base | fails ("held for the CPR"), so it guards the change |
| New `sync.rs` and `sched.rs` tests at base | don't compile there (they need the new APIs), so they guard the change |
| F1 probes at head | both fail as traced |

## Validation gaps
- **Conhost source:** the sandbox denied access to `github.com`. So I have no `path:line` evidence for:
  - `WaitForConptyCursorPositionToBeSynchronized`, or GH#18725 behind it;
  - whether ConPTY sends DSR 6 at the resize or at the call;
  - its timeout, and whether it keeps CPR capture armed after the timeout;
  - the CPR viewport offset;
  - which reply fields PSReadLine and `System.Console` read.

  The PR's "as ConPTY does" claims are unchecked. A conhost probe under ConPTY that times the first GetConsoleScreenBufferInfo after a resize, against a terminal that doesn't answer, would settle lazy versus early asking and the timeout.
- **Windows:** I couldn't run `a_client_positioning_from_the_cursor_follows_the_terminal_after_a_resize` or the `mark` probe, and I haven't seen their results at either SHA.
- **CI:** I didn't see CI results for this head.

The scratch copies are in `$TMPDIR`. The sandbox's placeholder files (`.bashrc`, `.claude/...`) show up in `git status`; I didn't touch them.
