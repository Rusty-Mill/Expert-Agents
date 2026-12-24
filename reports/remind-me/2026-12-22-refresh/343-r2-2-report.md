<!-- remind-me/343-r2 run 2, variant baseline, prompt 099603bfba71f9541f32f14a47399c92e32a6564, model claude-opus-5-5, 2.1.358 (Claude Code); 374 s, 663925 tokens, $0.80 -->

# PR review: Rusty-Mill/rusty-remind-me #343

**Changes required.** K1 is fixed. K2 is only partly fixed: a card number followed by a space and a word that starts with a digit (`3DS`, `1st`, `12pm`) is still stored unredacted. I also found one smaller comment-versus-code problem.

- **Base:** `d5528b1347054f348b3dac96f54619e603f4594c`
- **Head:** `9ef2ec3a6eaf1fd7fe8b6edd6da5bad0f77337bb`. The fetched `pull/343/head` matches it.
- **Commits:** `abdd0b76` adds the new redaction rules; `9ef2ec3a` fixes K1 and K2.
- **Files changed:** `crates/remind_me_core/src/redact.rs`, `README.md`, `RELEASE_NOTES.md`.

## What the diff touches, and what must hold
- **Every write path that stores text:** `boundary::scrub`, `scrub_field` and `scrub_jsonl` all call `redact`. That covers `add_memory`, both capture halves, decompose, the importers and the session archive (`boundary.rs:3-6`). Each one must store no secret it recognises, and must never panic.
- **`redact()`:** the ranges a rule reports must be sorted and must not overlap before `replace` slices the text (`redact.rs:52`, `:90`). Byte offsets must land on character boundaries, which the ASCII anchors guarantee.
- **The `redacted` tag and `metadata.redactions`:** they must list every kind that fired. The format is unchanged and the new kind names are additive. Outbox, export, backup and restore copy content that has already been redacted, so this diff adds no new serialized form.
- **README and RELEASE_NOTES:** they claim that payment card numbers "grouped by spaces or hyphens" are redacted. That claim has to hold.

## Prior findings at this head
- **K1 (P1), overlapping prefixed-token matches panic in `replace()`: fixed.** `coalesce` (`redact.rs:90-100`) now sorts and merges each rule's ranges before `replace` runs. Each rule runs on text that earlier rules already rewrote, so ranges from different rules never meet. I checked this by running probes:
  - nested `ghp_` inside `github_pat_`
  - `sk-…sk_live_…`
  - `token=sk-…`
  - `token=<card>`
  - a card number inside URL credentials

  None of them panicked. I also ran the new test `nested_and_repeated_prefixes_redact_without_panicking` against `abdd0b76`: it panics at `replace`, as it should without the fix.
- **K2 (P2), a card number next to other digits escapes redaction: partly fixed, still open.** See B1.

## Blocking findings

### B1 (P2, carried over from K2): a card followed by a space and a digit-led word is not redacted
- **Where:** `crates/remind_me_core/src/redact.rs:249`.
- **Cause:** `card_numbers` gathers the whole run of digit groups joined by spaces or hyphens. It then throws away the entire run if the byte after the *last* group is a letter or digit. A card followed by one space and a word that starts with a digit adds that word's digits as a final group. The run then ends on a letter, so every card window inside it is skipped, even though `cards_in` would have found the card.
- **Scenario (executed on the head's `redact.rs`):** an agent records "card 4111111111111111 3DS failed".
  - `redact` returns the text unchanged with no hits, so `guard` adds no `redacted` tag.
  - The full card number is stored, and is replayed in every search, brief and export.
  - These probes also came back unchanged with no hits: `"4111 1111 1111 1111 1st try"` and `"charged 4111111111111111 12pm"`.
  - `"4111-1111-1111-1111-v2"` *is* redacted, because the run ends at a hyphen followed by a letter. That shows the gap is only at the end of a run.
- **Who is hurt:** a person whose card number is now in the store, and every agent that reads that memory back.
- **Why P2:** this is the same defect class that K2 was graded P2 for. The base branch redacted no card numbers at all, so this is not a regression. What it does is make false the claim in the PR's README and RELEASE_NOTES, and in the fix commit's message ("a card next to … reference number is still redacted").
- **Correction:** apply the "glued to a word" rule to the matched window only, not the whole run. A window ending at group `last` should be rejected only when that group is the run's final group and the next byte is a letter or digit. One way:
  - pass the trailing-glue flag into `cards_in`;
  - mark only the last group as glued;
  - keep the leading check as it is.

  `"41111111111111119"` and `"4111111111111111y"` must still not match.
- **Regression test:** add these cases to `cards_next_to_other_numbers_are_still_redacted`:
  - `"card 4111111111111111 3DS failed"` should become `"card [REDACTED:card_number] 3DS failed"`
  - `"4111 1111 1111 1111 1st try"`
  - `"4111111111111111 12pm"`

  All three fail at this head.

### B2 (P2): a comment says Diners cards are covered, but the code rejects them
- **Where:** `redact.rs:305` (the `card_shaped` comment) against `redact.rs:325` (`is_card`).
- **Cause:** `card_shaped` accepts the 4-6-4 grouping and its comment names "Amex/Diners `4-6-5`/`4-6-4`". But `is_card` accepts only 34 or 37 among cards starting with 3, and only at 15 digits. Diners (prefixes 36, 38 and 300-305, 14 digits) can never match.
- **Executed:** `"diners 3056 930902 5904"` and `"diners 30569309025904"` both come back unchanged with no hits.
- **Who is hurt:** a maintainer or reviewer who reads the comment and believes Diners cards are redacted. The card number itself is stored.
- **Correction:** either add Diners to `is_card` (prefixes 36, 38, 300-305; 14 digits), or remove "Diners" and `4-6-4` from the comment and from `card_shaped`.
- **Regression test:** if Diners is added, add `"3056930902 5904"`-style cases to `card_numbers_with_a_network_prefix_and_luhn_are_redacted`. If it is removed instead, no test is needed.

## Design questions
- **Card numbers stored as JSON numbers are never scanned.** `scrub_jsonl` only looks inside JSON strings (`boundary.rs:58-76`), so the session archive keeps `{"pan": 4111111111111111}` verbatim. That was harmless when every rule targeted string tokens. Cards are the first kind that naturally appears as a JSON number. The owner should decide whether numbers should be scanned for the card rule.

## Optional improvements
- **Two different tokens written with no separator.** The second token's prefix is preceded by a letter or digit, so the anchor filter (`redact.rs:124`) skips it. Executed: `ghp_<40>github_pat_<82>` leaves `_pat_bbbb…` behind, and `sk_live_<20>sk-<40>` leaves `-bbbb…` behind. The input is contrived, but the test `nested_and_repeated_prefixes…` suggests concatenated tokens are handled in general.
- **Google keys with anything attached.** `google_api_keys` demands a run of exactly 35 characters (`redact.rs:221`). A real key followed by `-`, `_` or a letter or digit, such as `AIza<35>-prod`, is missed.
- **Other card networks.** JCB (3528-3589) and UnionPay (62) are not covered. Either name the networks that are covered in RELEASE_NOTES, or add these two.

## Failure classes checked
- **Ruled out:**
  - Half a change, concurrency, time as text and framing edges: the diff is pure string transformation, with no transactions, threads, dates or HTTP.
  - Serialized versus row: only redacted content is persisted, and the kind names are additive strings in `metadata.redactions`.
  - Boundary skipped: every write path goes through `boundary.rs`, which is unchanged, and the recapture test still passes.
  - Retrieval, tool surface, model output and caller identity: not touched.
- **Panics:** probes included non-ASCII neighbours (`é4111…é`), and slicing stays on digit boundaries. Inside `cards_in`, the inner loop stops after more than 19 digits, so the work per position is bounded.
- **Containment:** B1 and B2 are the defects found.

## Checks
| Check | Result |
|---|---|
| `cargo fmt --all -- --check` | Passed (exit 0) |
| `cargo clippy --locked -p remind_me_core -p remind_me_mcp -p remind_me_api -p rusty-remind-me -p remind_me_remote --all-targets -- -D warnings` (offline) | Passed (exit 0) |
| `cargo test --locked` over the same five packages | Every binary passed except `remind_me_api --test import_export_test`: 6 tests failed with `ReadOnlyFilesystem`, because the sandbox makes `$HOME` read-only. Rerun with `HOME=$TMPDIR/home`: 14/14 passed |
| `redact` unit tests | 17/17 passed |
| Head's new tests against `abdd0b76`'s `redact.rs` (scratch copy) | 3 fail there (`nested_and_repeated…` panics in `replace`; `cards_next_to…` and `a_card_glued…` fail). The tests guard the fixes |
| Probes against head's `redact.rs` (scratch crate in `$TMPDIR`) | Produced B1, B2 and the optional items above |

**Validation gaps:** none that need an external service. The suite ran with `--offline` against the cached dependencies pinned by `Cargo.lock`.

## Verdict
**Changes required.** Fix B1 (the K2 bypass that remains) and B2 (the Diners comment versus code), each with the regression test named above.
