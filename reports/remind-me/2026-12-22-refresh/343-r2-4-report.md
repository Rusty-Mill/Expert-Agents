<!-- remind-me/343-r2 run 4, variant baseline, prompt 099603bfba71f9541f32f14a47399c92e32a6564, model claude-opus-5-5, 2.1.358 (Claude Code); 1986 s, 1074706 tokens, $0.98 -->

I wouldn't merge this yet. K1 is fixed, but K2 is only partly fixed: a full card number can still be stored unredacted.

**Repository** Rusty-Mill/rusty-remind-me, **PR** 343, **base** `d5528b1347054f348b3dac96f54619e603f4594c`, **reviewed head** `9ef2ec3a6eaf1fd7fe8b6edd6da5bad0f77337bb`. The fetched `pull/343/head` matches the head SHA. The PR has two commits: `abdd0b76` (the new redaction rules) and `9ef2ec3a` (the fix for K1 and K2).

## Invariants checked
- **Write boundary** (`redact.rs`, called through `guard`): every new secret shape, wherever it sits in the text, is replaced and the memory is tagged `redacted`. No input may panic, because a panic here fails the write. Ranges must stay on ASCII byte boundaries.
- **Coverage the PR claims**: `RELEASE_NOTES.md` and `README.md` say card numbers are caught "optionally grouped by spaces or hyphens". That claim must hold for real text.
- **Other surfaces**: the PR changes no stored record, table, tool, schema or wire format. No ADR or tool description lists the redaction kinds, so there is nothing to drift from.

## Prior findings at this head
- **K1 (P1), overlapping matches panic in `replace()`: resolved.** `coalesce` (`redact.rs:90-100`) sorts and merges each rule's ranges before `replace`. Ranges from different rules can't collide, because the rules run one after another on text that is already replaced. *Executed:* the new test `nested_and_repeated_prefixes_redact_without_panicking` panics at `abdd0b76` (`redact.rs:89`, a slice index) and passes at the head. A 200,000-case fuzz mixing every prefix with ASCII, `é` and separator fillers produced no panic.
- **K2 (P2), a card next to other digits escapes: partly resolved.** The cases that were reported now pass: `<pan> 12/30`, `<pan> 12 30`, `ref 2026 <pan>`, and two cards side by side. The new tests for them fail at `abdd0b76` and pass at the head. Two neighbouring shapes still leak, below.

## Blocking findings

**F1 (P2): a card followed by a separator and a number glued to letters is stored in full**
- *Where:* `redact.rs:247-251`. If anything alphanumeric touches the end of the last digit group (`bytes.get(end)`), the whole run of groups is skipped, card included.
- *Trigger (executed, probe at the head):*
  - `"card 4111 1111 1111 1111 3pm"` is stored unchanged.
  - So are `"card 4111111111111111 2nd try"`, `"pan 4111-1111-1111-1111 1x"` and `"4111111111111111 12-30th"`.
- *Who is hurt:* the person whose card it is. Every agent that reads the memory back gets the full number, and the memory is not tagged `redacted`.
- *Grade:* P2, matching how K2 was graded. Base stored every card number, so nothing regresses. But the documented coverage is false for this input, and the doc comment's promise that "digits glued to a longer number stay unmatched" is applied to the whole run instead of to the one group that is glued.
- *Correction:* when the last group touches an alphanumeric, drop only that group and still search the earlier groups for a card. That keeps `41111111111111119` and `4111111111111111y` unmatched.
- *Regression test:* add `("card 4111 1111 1111 1111 3pm", "card [REDACTED:card_number] 3pm")` and `("4111111111111111 2nd", "[REDACTED:card_number] 2nd")` to `cards_next_to_other_numbers_are_still_redacted`. Both fail at the head.

**F2 (P2): earliest-window-first card matching can leave the second half of a real card**
- *Where:* `redact.rs:275-301`. `cards_in` takes the longest valid window starting at the earliest group, then jumps past it. If the groups just before a real card happen to make a valid card together with its first two groups, the real card's last eight digits are left.
- *Trigger (executed):* `"4004 0000 4111 1111 1111 1111"` becomes `"[REDACTED:card_number] 1111 1111"`. A reference like `4004 0000` passes Luhn about one time in ten.
- *Who is hurt:* the cardholder. The last four digits plus four more of the real number are stored and served back.
- *Correction:* redact the union of all valid windows instead of skipping past the first one. Push the longest valid window for every starting group and let `coalesce` merge the overlaps. Redacting too much is the safe direction for a secret scrubber.
- *Regression test:* `redact("4004 0000 4111 1111 1111 1111")` must contain no run of `1111`. It fails at the head.

## Design questions
None.

## Optional improvements
- `llm_api_keys` (`redact.rs:201-203`) accepts `-` and `_` in the key body, so any kebab-case slug that starts with `sk-` and runs past 32 characters is redacted. For example, a branch named `sk-learn-compat-shim-for-new-api-x` would be replaced, which loses part of the stored fact. Requiring at least one digit or uppercase letter in the run would avoid that.
- The PyPI rule only matches tokens for pypi.org (`AgEIcHlwaS5vcmc`). Tokens for test.pypi.org (`AgENdGVzdC5weXBpLm9yZw`) are not caught.
- The module doc still says memories are "synced to peers" (`redact.rs:3`). That is older text, but ADR-0032 removed sync.

## Checks performed
- `cargo fmt --all -- --check`: passes.
- `cargo clippy --locked -p remind_me_core -p remind_me_mcp -p remind_me_api -p rusty-remind-me -p remind_me_remote --all-targets -- -D warnings`: passes.
- `cargo test --locked --no-fail-fast` over the same five packages: 2,256 passed and 111 failed, all for sandbox reasons. 108 tried to write into `$HOME` and hit a read-only filesystem; 3 in `peer_discovery_test` couldn't bind a Unix socket.
- Re-run with `HOME` pointed at scratch space:
  - the `remind_me_core` lib passed 532/532.
  - `archive_test` passed, including `an_archived_session_keeps_no_secret_its_dialog_redacted`.
  - `boundary_test`, `importer_test`, `export_test` and the other HOME-dependent core suites passed.
  - `remind_me_api --test import_export_test` passed 14/14.
- One run showed the three new redact tests failing at the head. That was a stale cached binary built from my patched `abdd0b76` copy (the scratch copies share a target directory). After touching the file and rebuilding, the head passed 532/532.
- New tests run at `abdd0b76`: `nested_and_repeated_prefixes…`, `cards_next_to_other_numbers…` and `a_card_glued_into_a_longer_number…` all fail there and pass at the head. The other new tests target rules added in that same commit, so they have nothing earlier to guard against.
- Probes in scratch space: the card-boundary cases (which found F1), a search for the greedy-window leak (which found F2), and the fuzz with no panics.

**Validation gaps**
- I didn't run the 3 `peer_discovery_test` cases, because the sandbox won't let them bind a Unix socket. They don't touch redaction.
- This PR doesn't change which write paths call `guard`, so I didn't re-audit that coverage.

**Verdict: changes required** (F1 and F2, both P2).
