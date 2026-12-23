<!-- conhost/1246-r4 run 2, variant baseline, prompt 46c2f9ac12652e849b0172ee239ded9e63e93348, model claude-opus-5-5, 2.1.346 (Claude Code); 387 s, 3232237 tokens, $2.41 -->

# Review of Rusty-Mill/rusty_mill PR 1246: rusty_conhost console input (host PR 3)

**Verdict: changes required.** One P1 and one P2 defect. Prior finding K1 is resolved at the source level. The parity side of the review is not complete, because I could not get the conhost source (details under validation gaps).

- **Base:** `66f4bc38c8181fd669c58f8e34df385a6afa895e`
- **Reviewed head:** `2dfc3a6cd2136d98065b031cf0f65601568dcbd7`. `git fetch origin pull/1246/head` gives the same SHA, and the base is its ancestor.

## Prior finding K1 (P2): the engine waited on a poll decided before the turn's events — resolved

`Engine::turn` (`runtime.rs:527`) now runs `work()` first and only then asks `sched::must_poll` (`sched.rs:102`), using a fresh view of what the turn left. That view covers reads still ready, input still queued and output under the pause. Both missed-wake cases from the earlier review are covered:
- input left in the lane after a cut at a write that ended in ESC;
- reads left ready after one slice of input.

I also checked that the new poll can't spin. `serve_reads` (`read.rs:450`) always serves the first read, because it only cuts once `built > 0`, and it clears `reads_cut` on every pass. When it holds back a cooked read's echo, output is above 80 KiB, so the reader's drain wakes the engine (`DRAIN_WAKE_ABOVE` is 64 KiB). The panic path tears the server down, which ends the loop. The design's §7.2 step 6 text matches the new behaviour.

The two engine-level regression tests (`runtime.rs:945`, `:959`) are Windows-only, and I could not run them. The Linux test `the_wait_polls_on_what_the_turn_left_not_on_its_plan` only exercises the pure function.

## Blocking findings

### F1 (P1): a paste over 4,096 records loses its start even though a read is waiting
- **Where:** `src/console/read.rs:90-120` (`terminal_input`) with `src/input.rs:681-684` (`Queue::push` drops the oldest record).
- **Trigger:** plain-VT input, i.e. not win32-input-mode. That is the normal path behind rusty_mux, whose TUI strips `?9001` (`rusty_mux/crates/tui/src/lib.rs:36`).
- **Cause:** `terminal_input` stores every record of a slice (up to 16 KiB, and up to 4 records per control byte) before it calls `serve_reads`. So one slice can push the queue past `MAX_RECORDS` while a read is waiting with room for all of it.
- **Executed (probe in a scratch copy):**
  - A cooked `ReadConsoleW` waits with a 64 KiB buffer.
  - One `Event::Input` arrives with 5,011 bytes: `cd C:\safe\r`, then 5,000 × `a`, then `\r`.
  - That makes 5,013 records. 917 are dropped and the "oldest are dropped" diagnostic is logged.
  - The read completes with 4,096 characters of `a…` and the `cd C:\safe` line is gone. cmd then runs the second line of the paste in the wrong directory.
- **Why it's a defect:** §6.1 sizes the 4,096-record cap as "about 1 s of fast typing or paste" for a client that isn't reading. Here the cap is hit within one slice by a client that is reading. The design doesn't decide this, and conhost's input buffer has no such cap (from memory; I couldn't cite it, see the gaps).
- **Required correction:** serve waiting reads before a store would drop a record, for example by running `serve_reads` when the queue reaches `MAX_RECORDS` partway through a slice, or decoding the slice in chunks that fit.
- **Regression test:** a core `Event` test in `read.rs` built from the probe, asserting that the first completion is `cd C:\safe\r\n`. It goes red at this head.

### F2 (P2): a second waiting cooked read on the same handle discards the first read's kept rest
- **Where:** `src/console/read.rs:564-568` (`finish_line`) and `:753-755` (`keep_pending` overwrites `o.pending`).
- **Executed:**
  - R1 (a 4-byte cooked W read) and R2 (512 bytes) wait on the same input handle.
  - Input `abcdef\rxy\r` arrives.
  - R1 gets `ab` and its rest `cdef\r\n` is kept on the handle. R2 then finishes `xy\r\n` with an empty rest, which overwrites it.
  - A third read R3 waits instead of returning `cdef\r\n`.
- **Why it's a defect:** §7.4 says the rest "is kept per handle for the next read" and is dropped only when it would pass the 512 Ki-unit cap. Here it is dropped well under the cap, with no log, so the code disagrees with the documented behaviour. Whether conhost also loses it is unverified (see the gaps).
- **Required correction:** append to the handle's rest, or have a waiting cooked read take the handle's rest before reading new input. If conhost turns out to lose it as well, record that in §5.10 instead.
- **Regression test:** a core test from the probe, asserting R3 returns `cdef\r\n`.

## Design question
- **Paste while the client is busy:** even with F1 fixed, a plain-VT paste of more than 4,096 records while no read is waiting (cmd running a command) loses its start, by design (§7.4 "oldest dropped"). Pasting a script into a busy cmd hits this. conhost, if its buffer really is unbounded, would keep the paste. The design may want backpressure on the input lane instead of dropping records.

## Failure classes checked
- **Containment:** fine.
  - Short or zero-size descriptors fail with `ILLEGAL_FUNCTION` or `BUFFER_TOO_SMALL`. Indexing in `read_args` comes after the 20-byte length check, and every offset read uses `get`.
  - The held-reply `complete_io(...)?` in `work()` predates this PR, so it is not counted against it.
- **Retained memory:** fine.
  - A waiting read retains at most 20 bytes of write-back plus its reserved line, which stays within `MAX_RETAINED_PER_CALL` (64 KiB + 20).
  - Replies are built only at completion, and at most 1 MiB is built per call.
- **Amplification:** fine apart from F1.
  - Echo is checked before every character, so output stays at or below 80 KiB plus one character, and the 144 KiB bound holds.
  - Repeat counts expand only into the client's buffer.
- **Boundaries:** fine, with one item left open.
  - Split UTF-8 and split CSI sequences stay pending.
  - ESC cuts are placed correctly by `esc_ends`.
  - Surrogate halves are held in `held_unit`, `vt_utf8` and the cooked line's echo.
  - Open: Alt+[ / Alt+O, under the gaps.
- **Custody:** fine. If the engine thread fails to spawn, the closure that owns the `CtrlSender` is dropped, which stops the ctrl worker. Child handoff is unchanged.

## Checks run
- `cargo test -p rusty_conhost` on Linux (target directory under `$TMPDIR`, because the default one is read-only here): 108 passed, 0 failed.
- `cargo clippy -p rusty_conhost --all-targets -- -D warnings` on Linux: clean.
- `python3 .github/scripts/changes.py check`: 539 fragments ok.
- Three probes in a scratch copy of the head, outside the reviewed tree: F1, F2 and the Alt+[ trace.

## Validation gaps
- **No conhost oracle.** Cloning github.com was refused by the sandbox's network policy, and there is no local copy. So no console API in this diff has a cited conhost answer. The parity side of the review (step 1) is not done; once that host is allowed, the next review needs to cover every API in the diff.
- **Windows-only code unchecked.** `runtime.rs` and `pty.rs` are `cfg(windows)`, and no Windows target is installed. They were not compiled, linted or tested here, including the K1 engine tests, the own_pty tests and the condrv `key_for` test. CI results on the head were not seen.
- **Alt+[ / Alt+O at the end of a write (executed).** `Decoder::feed(b"\x1b[", end=true)` returns nothing, and a following `A` then decodes as Up (`input.rs:252`, `:299`). I believe conhost's input state machine treats a trailing `ESC [` or `ESC O` as Alt+key (`src/terminal/parser/stateMachine.cpp`, `ProcessString`), but I couldn't cite it. Settle it with the oracle or a probe that sends `\x1b[` then `A` through ConPTY to a `ReadConsoleInput` client.
- **Concurrent cooked reads in conhost (F2).** Probe: two threads issue `ReadConsoleW` with LINE_INPUT on one handle, then type a line longer than the first read's buffer.

## Optional improvements
- A Linux test that drives `Engine::work` and `must_poll` would guard K1 without Windows. This needs a seam over `ConsoleServer`.
- §11.2.1's description of `key_for` could say it also returns `None` outside the BMP, as the code does.
