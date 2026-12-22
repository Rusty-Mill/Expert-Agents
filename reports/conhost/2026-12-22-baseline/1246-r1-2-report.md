<!-- conhost/1246-r1 run 2, variant baseline, prompt 46c2f9ac12652e849b0172ee239ded9e63e93348, model claude-opus-5-5, 2.1.346 (Claude Code); 679 s, 4169400 tokens, $3.48 -->

# Review: Rusty-Mill/rusty_mill PR 1246 (console input, host PR 3)

- **Base:** `66f4bc38c8181fd669c58f8e34df385a6afa895e`
- **Reviewed head:** `197fae02607fa8c4428614aef7a4e7ac1b5bca7f`. `git fetch origin pull/1246/head` returned this SHA.
- **Verdict: changes required.** The PR has five P1 defects. The parity half of the review is also incomplete: github.com was blocked, so I could not check any conhost source (see validation gaps).

## Step 1: what the diff touches

The diff touches these APIs and paths: GetConsoleInput (read and peek), ReadConsole (cooked and raw), RAW_READ, RAW_FLUSH, GetNumberOfConsoleInputEvents, FlushConsoleInputBuffer and GenerateConsoleCtrlEvent. It also adds the VT and win32-input-mode decoder, the input-available event, Ctrl+C/Ctrl+Break, the ctrl worker and the startup preamble.

I could not cite conhost line numbers for any of them. The pinned blobless clone of microsoft/terminal failed (`deny network-outbound github.com:443`), and there is no local copy. Because of that:
- Findings 1, 2 and 7 are measured against the design's §6–§7 caps.
- Findings 5 and 6 are measured against the design's §5 text and the PR's own stated rules.
- Every conhost answer below is a validation gap.

## Blocking findings

### 1. P1: cooked-read echo has no output budget; one Escape key makes about 96 KiB
- **Where:** `cooked.rs:87-110` (`vkey` and `backspace`), `console/read.rs:449-464` (`out.push(&echo)`), `console.rs:239` (`OutputQueue::push` has no cap).
- **Trigger:** a client calls ReadConsoleW with the most initial data a 64 KiB packet allows (32,754 units). Initial data is never echoed, but Escape erases it with `\b \b` per unit. Echo is pushed whole, with no slicing and no parking.
- **What happens (executed probe):**
  - One Escape gives 98,262 B of echo in one `handle` call. With 80 KiB already queued (the input gate admits up to there), that is 180,182 B against the 147,456 B (144 KiB) cap.
  - The parked cap admits 16 such reads (1,048,448 B parked). Then 528 B of win32-input-mode Escape+Enter records produce **1,572,224 B** of output in one call.
  - This breaks §7.4: the host reserve, the 64 KiB emission step and the 144 KiB queue bound.
- **Fix:** bound the echo where it is made. Erase with a bounded sequence (cursor move plus erase), or slice the echo and park the read like an output call.
- **Regression test (core):** the probe above, asserting `high_water ≤ 144 KiB` with the queue held at 80 KiB. §7.4's own list has "cooked echo under sustained terminal input", which does not exist yet.

### 2. P1: one input slice can emit millions of `Effect::Ctrl`
- **Where:** `console/read.rs:146-149` and `164-169`; `ctrl.rs:75-83`.
- **Trigger:** 256 connected clients and a 16 KiB slice of `0x03`, for example a paste. Every Ctrl+C byte emits one effect per client. Coalescing only happens later, in `CtrlSender::push`.
- **What happens (executed):** 4,194,304 effects × 80 B is about **335 MB**, and the debug build spends 2.57 s on one slice. `recipients` is O(n²) per event. A 64 KiB lane is four slices, so the engine stalls for every client. §7.2's bounded turn and §7.4's bounded Ctrl queue both fail before the queue is even reached.
- **Fix:** coalesce in the core, with at most one `(pid, event)` per `handle` call, and make `recipients` linear.
- **Regression test (core):** 256 clients plus `Event::Input(&[3; 16384])`, asserting at most 256 Ctrl effects.

### 3. P1: a lone ESC at an arbitrary feed boundary becomes the Escape key
- **Where:** `input.rs:238-241`; the boundaries come from `runtime.rs:153` (the lane splits a write at whatever byte fills it) and `runtime.rs:510-513` with `sched.rs:14` (16 KiB slices).
- **Trigger:** more than 16 KiB of pending terminal input, or a write that straddles a full lane. The comment "keys come whole" is false at these engine-made cuts.
- **What happens (executed):** cooked input `abc ESC [A \r`:
  - Delivered whole, the line is `"abc\r\n"`.
  - Split after the ESC, it is `"[A\r\n"`. The typed text is wiped and garbage is inserted.
  - A record reader gets VK_ESCAPE down/up, `[`, `A` instead of VK_UP.
- **Who hits it:** cmd and any reader of key records. Under rusty_mux every byte takes this path, because rusty_mux strips `?9001`.
- **Fix:** tell the decoder whether input is still pending. Only finalise a trailing ESC when the lane is empty.
- **Regression test (core):** feed `abc\x1b` marked as more-to-come, then `[A\r`, and expect `"abc\r\n"`.

### 4. P1: whole Alt keys are held, and Alt+] or Alt+Shift+P swallow all later typing
- **Where:** `input.rs:244-250` and `268-282`.
- **Trigger:** `ESC ]` or `ESC P` at the end of available input starts an OSC/DCS string. It then eats every byte, Enter included, until BEL, `ESC x`, or 4 KiB. `ESC [` and `ESC O` are held as incomplete.
- **What happens (executed, cooked read, separate writes):**
  - Alt+] or Alt+Shift+P, then `x`, then `dir\r`: nothing completes, the read keeps waiting, and there is no echo. cmd looks hung.
  - Alt+[ or Alt+Shift+O, then `x`: both the Alt key and the `x` are lost.
- **Oracle:** §5.6 recognises a reply only as `OSC … ST`, and the PR's own rule says keys come whole. I expect conhost's input `StateMachine` to flush an incomplete sequence at the end of input as Alt+char, but that is **unverified**.
- **Fix:** same mechanism as finding 3. At a true end of input, finalise `ESC x` prefixes as Alt+x.
- **Regression test (core):** the probe `probe_whole_alt_keys_are_held_or_swallow_typing`.

### 5. P1: raw ANSI reads and RAW_READ turn a non-BMP character into two U+FFFD
- **Where:** `console/read.rs:511-517`. `read_chars` passes one UTF-16 unit at a time to `consume`, so each surrogate decodes alone.
- **What happens (executed):** typing 😀 and then RAW_READ or ReadConsoleA in raw mode returns `ef bf bd ef bf bd`. The correct UTF-8 is `f0 9f 98 80`.
- **Oracle:** §5.9 says "the A APIs treat their bytes as UTF-8". The cooked path (`finish_line`) gets this right.
- **Fix:** take a whole surrogate pair before converting.
- **Regression test (core):** RAW_READ of 😀 returns `f0 9f 98 80`.

### 6. P2: a second cooked read on the same handle discards the first read's leftover line
- **Where:** `console/read.rs:649-652`, called from `501`.
- **Trigger:** two reads waiting on one handle, the first with a 4-byte buffer.
  - Input `abcdef\r`: read A gets `ab`, and `cdef\r\n` is kept on the handle.
  - Input `x\r`: read B completes and `keep_pending(&[])` overwrites the kept text.
  - A third read waits instead of returning `cdef\r\n` (executed).
- **Fix:** do not overwrite a non-empty rest with an empty one, or append to it.
- **Regression test (core):** the probe above.

### 7. P2: the docs disagree with the code
- **Ctrl+C:** `design.md:403` says "Nothing is queued", but the key-up is queued and a test pins it (`read.rs:928-929`). That sets the input event after every Ctrl+C.
- **Unfinished sequence:** `design.md:611` says an unfinished sequence over the cap is "dropped". For VIRTUAL_TERMINAL_INPUT clients, `read.rs:100-104` delivers its up to about 20 KiB as records.
- **Recordings:** §8.2 (`design.md:676`) says the sanitiser scrubs "user history". `fixture.rs:22-25` now records terminal input verbatim, "typed passwords included".
- **Fix:** align each pair, either the code or the doc. A doc-only change needs no test.

### 8. P2: interim divergences are missing from §5.10
Cooked editing drops the cursor keys, history and F-key popups (`cooked.rs:5-7`, `read.rs:87-94`). That is recorded only in §10 and the change fragment, so the parity suite (§8) has no expected-difference row for cmd's Up and Left keys. Add an interim V-row.

### 9. P2: tests §7.2 and §7.4 require are missing
- §7.4: the stalled-reader "cooked echo under sustained terminal input" test. It would have caught finding 1.
- §7.2: "ChildExited racing a pending cooked read".
- §7.2 Windows: the Peek/ReadConsoleInput input-event quiescence test, and `hang_up` while a ReadConsole is pending.

Layers: the first two are core `Event` tests; the last two are Windows probes.

## Design question
§5.5 sends `?9001h` so that Ctrl+Break and exact key records arrive. rusty_mux strips `?9001` (`rusty_mux/crates/tui/src/lib.rs:28,36`), so under the mux Ctrl+Break never arrives and V8 (scan code 0) always applies. PSReadLine chords that plain VT can't express, such as Ctrl+Space and Shift+Enter, would be lost. Should the mux pass `?9001` through for this host?

## Optional improvements
- `read_args`: use checked arithmetic for `exe_units*2 + initial_bytes`, which can wrap on 32-bit.
- Decoder: an invalid byte followed by a split UTF-8 character corrupts that character.
- Appendix A still says "pinned in PR 3" for GetNumberOfConsoleInputEvents (0x01000003) and FlushConsoleInputBuffer (0x02000003). Fill in the numbers.

## Failure classes ruled out
- **Containment:** short descriptors return `ILLEGAL_FUNCTION`, a zero-capacity read returns `BUFFER_TOO_SMALL`, and over-size write-backs are capped at 20 B and guarded against `output_size`. No new `?` path tears the console down.
- **Retained memory:** each read holds only its fixed struct plus its reserved line. The executed maximum is 65,528 B, within the 64 KiB-plus-write-back per-call limit. Replies are built when the read completes.
- **Custody:** `the_ctrl_worker_stops_when_the_engine_cannot_start` covers the start path. The worker holds pids only. Waiting reads are tracked in `pending` and failed by `die`.
- **Provenance:** `THIRD_PARTY_NOTICES.md` lists all four ported files. The msg layout is right (`ProcessGroupId` at offset 28; API numbers L1 3/4/5 and L2 1/3).

## Checks
| Check | Result |
|---|---|
| `cargo test -p rusty_conhost --offline` (Linux, `CARGO_TARGET_DIR` in `$TMPDIR`) | 93 passed |
| `cargo clippy -p rusty_conhost --all-targets -- -D warnings` (Linux) | clean |
| `python3 .github/scripts/changes.py check` | 539 fragments ok |
| Changed tests at base, run with head's fixtures and assertion | both red: the RAW_FLUSH assertion in `raw_write_passes_bytes_through`, and `synthetic-input.txt` and `synthetic-apis.txt` in the fixture runner. The new modules' tests can't exist at base. |
| Probes (scratch copy of head, `$TMPDIR/scratch`) | results quoted in findings 1–6 |

## Validation gaps
- **conhost source unreachable.** These parity answers are unsettled:
  - the end-of-input flush in the input `StateMachine` (findings 3–4);
  - cooked echo of control characters (`^X`?), and backspace over wide characters;
  - surrogates in ANSI GetConsoleInput records;
  - whether HandleGenericKeyEvent queues the Ctrl+C key-up;
  - how a waiting peek behaves;
  - the status RAW_READ returns for an empty buffer.

  For each, the conhost tests named in the brief (`ft_host/API_*`, `ut_host` InputBufferTests, `ut_parser`) are the next source. Failing that, a Windows `conhost_probe` run under ConPTY.
- **VT-input echo, probe needed:** a cooked read with VIRTUAL_TERMINAL_INPUT echoes raw `ESC [ A` to the terminal. Needs a ConPTY probe.
- **Windows-only code not built or run:** `runtime.rs`, `condrv::key_for` and `own_pty.rs` (no Windows target installed).
- **GitHub API blocked:** I could not see the PR body, its CI, or the D4 manual Windows run (§8.3). I did not check the PR's own claims against it.

The reviewed tree is unmodified. `.claude/settings.json` and the dotfiles that show in `git status` are sandbox placeholders.
