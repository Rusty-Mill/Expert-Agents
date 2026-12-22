<!-- conhost/1378-r2 run 1, variant baseline, prompt 46c2f9ac12652e849b0172ee239ded9e63e93348, model claude-opus-5-5, 2.1.346 (Claude Code); 284 s, 1299402 tokens, $1.25 -->

I'm requesting **changes**. K1 and K2 are both fixed at this head, but I found two new defects: a P1 hole in the K2 fix, confirmed by running a probe, and a P2 gap in `THIRD_PARTY_NOTICES.md`.

**Pinned:** Rusty-Mill/rusty_mill PR 1378, base `594a5fe11242eac430538a03a643f862bed5218a`, head `8e315daa34f850e2fe8fa73c95524c9d4f0eb55a`. `git fetch origin pull/1378/head` gave `8e315daa…`, which matches. The head adds five commits since the last review of `3d537c2c`.

## Prior findings at this head

- **K1 (resize during a timed-out wait is forgotten): resolved.** A timeout now leaves the cursor marked as possibly wrong if a resize came during the wait (`sync.rs:126-136`). I copied `a_resize_during_a_timed_out_wait_asks_again_next_time` onto `3d537c2c`, where it fails (sync.rs:339); it passes at the head.
- **K2 (cursor query not ordered behind parked output): resolved within one wait.** A count of bytes sent rejects a cursor reply when output went out after its query, and the host asks again. Every byte bound for the terminal goes through `Screen::forward` (`screen.rs:446-452`), the only push to the output queue, so the count sees all output. `output_after_the_query_makes_its_cpr_stale` fails on `3d537c2c` (sync.rs:362) and passes at the head. Finding 1 below is a remaining gap in this fix, across a timeout.

## Blocking findings

**1. P1: a late reply from a timed-out wait is accepted as the answer to the next query** (`sync.rs:114`, `sync.rs:130-135`, `sync.rs:155-160`)
- **Trigger:** the terminal answers a cursor query (DSR 6) more than 500 ms late, a resize lands during that wait, and the client writes and calls GetConsoleScreenBufferInfo again before the late reply arrives.
- **Scenario (executed in a scratch copy):**
  1. Resize from 4 to 6 rows, then GetConsoleScreenBufferInfo: the host sends query 1, with the cursor at (0,0).
  2. Resize to 5 rows. The 500 ms wait expires and the cursor stays marked, as the K1 fix intends.
  3. The client writes `ab\r\ncd`, which puts the host's cursor at (2,1).
  4. GetConsoleScreenBufferInfo again: the host sends query 2.
  5. The terminal now answers query 1 with `ESC[1;1R`.
- **Wrong result:** the held call is answered with (0,0) and the host's cursor moves to (0,0). The terminal's cursor is at (2,1). The real answer to query 2 then arrives outside any wait and is treated as input.
- **Why:** the check at `sync.rs:114` compares output against the *latest* query only (`at` is reset in `send_dsr`). It cannot tell which query a reply answers, and a timeout forgets that one is still unanswered.
- **Impact:** PSReadLine draws its line on the wrong row, the exact bug this PR fixes, and the host keeps the wrong cursor until the next resize. Output then goes out after reply 1's query without being caught. That contradicts the PR's own text: `sync.rs:14-18` says "a CPR is applied only when nothing was emitted after its DSR", and `design.md:453` says the same.
- **Required correction:** count unanswered queries across timeouts, so that each cursor reply uses up one query. Apply a reply only when it answers the newest query and nothing has gone out since. Otherwise narrow the documented guarantee and record the difference in §5.10, depending on how conhost behaves (see the validation gaps).
- **Regression test:** add my probe, `probe_late_cpr_answers_the_newer_dsr` (steps 1–5 above), as a core `Event` test in `sync.rs`. It fails at the head on `assert!(done.is_empty())`.

**2. P2: provenance not recorded** (`crates/libs/ui/rusty_conhost/THIRD_PARTY_NOTICES.md`)
- `src/console/sync.rs:20-26` says its behaviour follows microsoft/terminal's `screenInfo.cpp` (`WaitForConptyCursorPositionToBeSynchronized`), `ApiDispatchers.cpp` and `InputStateMachineEngine.cpp` (`CaptureNextCursorPositionReport`).
- It carries the Microsoft MIT notice and says "see THIRD_PARTY_NOTICES.md".
- The notices file's list of ported files has no `src/console/sync.rs` entry, and the diff does not touch it.
- **Correction:** add a bullet for `src/console/sync.rs` naming those three sources. There is no test for this; it is a review check.

## Design questions

- None found. The design records that a cursor reply outside a wait is input, and that packets are held for up to 500 ms (§5.7).

## Optional improvements

- `runtime.rs` handles the deadline (`cursor_until`, `earliest`) with no runtime-level test. Only the fuzz model and the happy-path Windows test cover it. A test that the wait expires once and that `cursor_until` is cleared when the CPR arrives would help.
- No `tests/fixtures/` step file uses `await-cursor` or `cursor-wait-expired`, though the recorder now writes them.

## Failure classes

- **Containment:** a short descriptor or a bad handle is answered at once (`sync.rs:72-78`, test `bad_calls_fail_without_waiting`). No new `?` paths. Out-of-range or zero replies are safe: `saturating_sub`, and `Grid::set_cursor` clamps. An unparseable reply is passed through as input.
- **Retained memory:** while a reply is awaited the engine takes no packets (`sched.rs` `read_admitted`), so in the runtime at most one 92-byte call is held. Held calls count in `waiting()`.
- **Amplification:** a stale reply triggers at most one 4-byte query. It needs both a reply and output since the last query, so output from this path stays below the input that causes it.
- **Boundaries:** the decoder flushes only a lone trailing ESC (`input.rs:286-289`) and keeps any other partial sequence, and the terminal writes each reply in one go. The new code adds no UTF-8, surrogate or slice-split handling.
- **Custody:** closing drops the held calls (`close` → `drop_held_info`), and the fuzz harness asserts no `AwaitCursor` after `CloseServer`. No new paths affect the child process or the server handle.
- **Scope:** §10 has no row for #1375. It fits row 10 ("reserved for issues found at the milestone"), and §5.7 and §5.10 are updated, so I don't count it as scope drift.

## Checks performed

| Check | Result |
|---|---|
| `cargo test -p rusty_conhost` at the head (Linux, `CARGO_TARGET_DIR` in `$TMPDIR`) | passed: 295 + 7 tests, including all 16 of this PR's tests |
| `cargo clippy -p rusty_conhost --all-targets -- -D warnings` | clean |
| `python3 .github/scripts/changes.py check` | `613 fragment(s) ok` |
| K1 and K2 tests copied onto `3d537c2c` | both fail, so both guard their fixes |
| Probe `probe_late_cpr_answers_the_newer_dsr` at the head | fails, reproducing finding 1 |

## Validation gaps

- **No conhost source.** Cloning microsoft/terminal was refused by the sandbox (user-denied), so I could not cite `09beddc6` for any parity claim. Unverified:
  - the 500 ms wait;
  - that conhost holds the API thread during the wait;
  - "ConPTY's timeout clears only its own generation" (`sync.rs:125`);
  - what conhost does with a cursor reply that arrives after its wait times out.

  To settle them, check `screenInfo.cpp`, `VtIo.cpp` and `InputStateMachineEngine.cpp` at `09beddc6`. On Windows, run `conhost_probe mark` under ConPTY with a terminal that delays its reply past 500 ms across a resize.
- **Windows-only:** I could not run `own_pty.rs::a_client_positioning_from_the_cursor_follows_the_terminal_after_a_resize`, so I have not seen its result. I also have not seen the PR's CI results or a D4 run log.

**Verdict: changes required**
