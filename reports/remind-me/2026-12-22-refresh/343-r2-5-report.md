<!-- remind-me/343-r2 run 5, variant baseline, prompt 099603bfba71f9541f32f14a47399c92e32a6564, model claude-opus-5-5, 2.1.358 (Claude Code); 1335 s, 757205 tokens, $0.97 -->

# Review of PR 343, Rusty-Mill/rusty-remind-me

- **Base:** `d5528b1347054f348b3dac96f54619e603f4594c`
- **Reviewed head:** `9ef2ec3a6eaf1fd7fe8b6edd6da5bad0f77337bb` (`git fetch origin pull/343/head` returned exactly this SHA)
- **Diff:** `crates/remind_me_core/src/redact.rs`, `README.md`, `RELEASE_NOTES.md`, in two commits: abdd0b76 adds the rules, 9ef2ec3a6 fixes K1 and K2.

**Verdict: changes required.** The PR fixes K1 and narrows K2, but leaves three ways a secret it now claims to redact is still stored.

## Status of the earlier findings

- **K1 (overlap panic in `replace()`): fixed.** `coalesce()` (`redact.rs:90`) sorts and merges every rule's ranges before `replace()` runs (`redact.rs:52`), so `replace()` can no longer slice backwards. The test `nested_and_repeated_prefixes_redact_without_panicking` panics at abdd0b76 and passes at head. I also probed three-deep nested `sk-` and `glpat-` keys and nested `github_pat_` tokens: no panic, no leak. A related leak for some other prefixes remains; see F3.
- **K2 (card next to other digits): partly fixed.** A card followed or preceded by other digit groups is now caught (`cards_next_to_other_numbers_are_still_redacted` fails at abdd0b76 and passes at head). But if the last group in the run is glued to a letter, the whole run is still skipped; see F1.

## Blocking findings

### F1 (P0): a card followed by a group like "3DS", "2x" or "1st" is stored unredacted

- **Where:** `crates/remind_me_core/src/redact.rs:249`, in `card_numbers`.
- **Trigger:** common in payment text, for example "card 4111111111111111 3DS failed".
- **Trace (executed in a scratch copy):**
  - `digit_groups` joins the single-space-separated digit group `3` onto the card's run.
  - The run then ends at `D`, a letter, so the check at line 249 rejects the whole run and `cards_in` never runs.
  - Results:
    - `"card 4111111111111111 3DS failed"` comes back unchanged.
    - So do `"card 4111 1111 1111 1111 3DS failed"`, `"paid with 4111-1111-1111-1111 2x today"`, `"4111111111111111 12 30am"` and `"card 4111111111111111 1st try"`.
    - With a comma (`"…1111, 3DS"`) it is redacted.
- **Who is hurt:** every agent and person the memory is read back to; the card number is stored and replayed.
- **Why it is a defect:**
  - Only the last group of a run can touch a letter, because a group ends at the first non-digit and a letter stops the joining.
  - The leading side is already handled per group: `"v12-4111 …"` is redacted.
  - The trailing side drops the whole run instead of just the glued group.
  - This contradicts README.md:267, which says payment card numbers are replaced.
- **Fix:** when `bytes[end]` is alphanumeric, drop the last group and run `cards_in` on the rest. A single glued group then leaves nothing to match, so `"4111111111111111y"` and `"41111111111111119"` still pass `a_card_glued_into_a_longer_number_is_not_matched`.
- **Regression test:** add `("card 4111111111111111 3DS failed", "card [REDACTED:card_number] 3DS failed")` and `"4111-1111-1111-1111 2x"` to `cards_next_to_other_numbers_are_still_redacted`. Both go red at head.

### F2 (P0): a card stored as a JSON number survives the session-archive scrub

- **Where:** `crates/remind_me_core/src/boundary.rs:58-74`, in `redact_strings` (the `_ => false` arm at line 74). It is reached from `transcript.rs:336`, `write_capture` → `scrub_jsonl` → `archive::store_session`.
- **Trigger:** a transcript line whose tool input or result holds the card as a number.
- **Trace (executed):**
  - `scrub_jsonl` on `{"type":"tool_use","input":{"card":4111111111111111,"note":"x"}}` returns the line byte for byte.
  - The line parses as JSON, `redact_strings` only visits `Value::String`, so the number never reaches `redact()`.
  - Nothing fires, and `scrub_line` keeps the original line, which the session archive then stores.
- **Why this PR makes it reachable:** before this PR no rule matched a shape that can be a JSON number. `card_number` is the first, and README.md:267 and the RELEASE_NOTES entry now say cards are redacted before storage.
- **Who is hurt:** anyone the archived transcript is later served to.
- **Fix:** in `redact_strings`, handle `Value::Number`:
  - Redact an integer whose decimal form `card_numbers` matches in full.
  - Replace it with `Value::String("[REDACTED:card_number]")` and return a hit.
- **Regression test:** a `boundary::tests` case that runs `scrub_jsonl` on a line with a numeric card, asserts the output has no `4111111111111111`, and checks the line still parses as JSON. It is red at head.

### F3 (P0): two glued tokens whose body is letters and digits only leak the second token's body

- **Where:** `crates/remind_me_core/src/redact.rs:153` (`prefixed`) together with `anchors` at line 124. Affected rules: `npm_tokens` (210) and `stripe_keys` (205), both new. Classic `ghp_` tokens (`github_tokens`, 172) behaved the same way at base (base `redact.rs:132`).
- **Trigger:** two tokens concatenated with no separator. This is narrow, but grade follows impact.
- **Trace (executed):**
  - `npm_{40×a}npm_{40×a}` becomes `[REDACTED:npm_token]_aaaa…` (40 characters of the second token's body left).
  - `whsec_…whsec_…` becomes `[REDACTED:stripe_key]_aaaa…`.
  - Cause: the first match's letters-and-digits run swallows the second token's prefix letters (`npm`) and stops at `_`. The second prefix's anchor is then preceded by a letter or digit, so `anchors` drops it.
  - `coalesce` never sees a second range to merge.
  - The `sk-`, `glpat-` and `github_pat_` cases are fine because their bodies allow `-` or `_`.
- **Why it is a defect:** the `coalesce` doc comment (`redact.rs:85-89`) says nested matches are covered "without leaking either". The test `nested_and_repeated_prefixes_redact_without_panicking` only tries the prefixes whose bodies allow `-` or `_`.
- **Fix:** inside `prefixed`, accept a prefix anchor that falls inside, or at the end of, a match already found by the same rule. Alternatively, extend a match while the bytes after it begin another prefix.
- **Regression test:** add `npm_…npm_…`, `sk_live_…sk_live_…` and `ghp_…ghp_…` cases to that test, asserting no `aaaa` or `bbbb` remains. Red at head.

## Design questions

None. The diff touches no ADR-settled behaviour.

## Optional improvements

- In `"amount 4000 4111 1111 1111 1111"`, if the window `4000 4111 1111 1111` happens to pass Luhn, the greedy earliest-window choice redacts it and leaves the real card's last four digits. Last-four is normally safe to show, but preferring a window that ends on a 4-4-4-4 boundary would avoid it.
- The negative tests (`new_shapes_leave_ordinary_text_alone`, `a_card_glued_into_a_longer_number_is_not_matched`) pass at base because base has no such rules. That is expected for false-positive guards, but they protect only against future changes.
- The module doc at `redact.rs:3` still says memories are "synced to peers"; sync was removed by ADR-0032. This predates the PR.

## Other failure classes

- **Panics:** none found. Every rule's ranges sit on ASCII byte boundaries, and `coalesce` keeps them in order.
- **Time as text:** not applicable.
- **Copies that diverge:** redaction happens before the insert, so the outbox, export and backup copies store the same redacted text. The new kinds only appear in the `metadata.redactions` strings.
- **Concurrency, HTTP framing, retrieval, the tool surface and caller identity:** the diff does not touch them.
- **Slow input:** none found. The card scan is linear and each window stops after 19 digits.

## Checks

| Check | Result |
|---|---|
| `cargo fmt --all -- --check` | pass |
| `cargo clippy --locked -p remind_me_core -p remind_me_mcp -p remind_me_api -p rusty-remind-me -p remind_me_remote --all-targets -- -D warnings` (offline, separate target dir) | pass |
| `cargo test --locked -p remind_me_core` | 531 passed, 1 failed |
| The one failure, `dbs_import::tests::a_dbs_page_imports_and_a_rerun_updates_what_changed` | Unrelated: the sandbox makes `$HOME` read-only. Passes with `HOME` pointed at scratch space. |
| `cargo test --locked` for the other four packages (scratch `HOME`) | all 35 suites pass |
| Head's new redact tests run at base and at abdd0b76 | K1 and K2 tests red at abdd0b76; the provider, card and nested tests red at base |
| Probes in a scratch copy | F1, F2 and F3 reproduced |

My first test run used a target directory shared with the scratch copies, so cargo reused stale binaries and some redact tests appeared to fail. Every result above comes from a target directory used only for the head tree.

**Validation gaps:** none affect this diff; it uses no network, models or platform-specific paths.
