<!-- remind-me/343-r2 run 1, variant baseline, prompt 099603bfba71f9541f32f14a47399c92e32a6564, model claude-opus-5-5, 2.1.358 (Claude Code); 2171 s, 1127908 tokens, $1.06 -->

I found two blocking defects and two smaller ones. K1 is fixed. K2 is still open in another form.

# Review: Rusty-Mill/rusty-remind-me PR #343

- **Base:** `d5528b1347054f348b3dac96f54619e603f4594c`
- **Reviewed head:** `9ef2ec3a6eaf1fd7fe8b6edd6da5bad0f77337bb`. I fetched `pull/343/head` and it matches.
- **Diff:** `crates/remind_me_core/src/redact.rs`, `README.md`, `RELEASE_NOTES.md`. The commits are abdd0b76 (the new rules) and 9ef2ec3a6 (the fixes for K1 and K2).

## What the diff touches, and what must hold

- **The write-time redaction rules** (`redact()`, `guard()`). Every write path goes through `boundary::scrub` or `scrub_field` (`capture.rs:110,382`, `queries.rs:56`, `importer.rs:1412`, `project.rs:998`, `project_backfill.rs:162`, `project_proposals.rs:309`, `transcript.rs:482`), and the session archive goes through `scrub_jsonl`. What must hold: no secret shape that the README or release notes promise to catch reaches a stored row, a revision or the archive. A redaction never panics on a write path (ADR-0029 §40: "write-time redaction holds on every path").
- **`project::looks_secret`.** This calls `scrub`, so every new rule also decides which claim values, session `cwd`/`git_remote` values and backfill paths are refused. What must hold: an ordinary identifier is not refused as a secret.
- **The `metadata.redactions` kinds.** These are new strings, and they ride inside the existing metadata JSON. No other code lists the kinds, so export, backup and restore are unaffected.

## Prior findings at this head

- **K1 (P1, overlapping prefixed-token matches panic in `replace()`): fixed.** Each rule's ranges now pass through `coalesce` before `replace` (`redact.rs:52`, `redact.rs:90-100`). The test `nested_and_repeated_prefixes_redact_without_panicking` panics at abdd0b76 (`redact.rs:89:27`) and passes at this head. My probe of `sk-…-sk-…` and `github_pat_…_github_pat_…` produced a single marker and leaked nothing.
- **K2 (P2, a card number next to other digits escapes redaction): partly fixed, still open.** Digits next to a card (`<pan> 12 30`, `2026 <pan>`, two cards in a row) are now handled, and `cards_next_to_other_numbers_are_still_redacted` fails at abdd0b76 and passes here. The bypass still works whenever the next group of digits continues into a letter. That is finding B1.

## Blocking findings

### B1 (P1): A card number followed by a word that starts with a digit is not redacted at all (K2 still open)

- **Where:** `crates/remind_me_core/src/redact.rs:243-246`, together with `digit_groups` at `:252-265`.
- **Trigger and impact:** any memory, capture or import with text like "card `<pan>` 2nd try". A payment card number is stored in plain text, and every agent that reads the memory later sees it. Because the payment-card shape this PR adds fails to fire, I grade it P1, not P0.
- **Failure scenario (*executed*, in a probe in a scratch copy):**
  - `digit_groups` joins a single space or hyphen followed by a digit. So in `4111111111111111 2nd`, the `2` becomes a second group.
  - That group ends at `n`. The check at `:244` rejects the whole run because the run's last byte touches a letter, so `cards_in` is never called and the card in the first group is never examined.
  - Probe results at this head, all with no redaction and `hits = []`:
    - `"card 4111111111111111 2nd try"`
    - `"card 4111 1111 1111 1111 3x"`
    - `"4111111111111111 1st payment failed"`
    - `"4111-1111-1111-1111-2a"`
    - `"card 4111 1111 1111 1111 30days"`
  - Only the last group's right edge should decide whether that group can be used. A gluing letter cannot disqualify the earlier groups.
- **Required fix:** when the run's final group touches a letter, drop just that group (and also apply the same rule to the first group if it is glued on the left, which the loop already does). Then call `cards_in` on what is left. Do not discard the whole run.
- **Regression test:** add these to `cards_next_to_other_numbers_are_still_redacted`. Each should come out as `"[REDACTED:card_number] …"`, and each currently fails:
  - `"4111111111111111 2nd try"`
  - `"4111 1111 1111 1111 3x"`
  - `"4111-1111-1111-1111-2a"`

  Also keep `"41111111111111119"` and `"4111111111111111y"` in `a_card_glued_into_a_longer_number_is_not_matched`, so the "glued" rule stays tight.

### B2 (P2): The new `sk-` rule redacts ordinary kebab-case names, and `looks_secret` then refuses them as identifiers

- **Where:** `crates/remind_me_core/src/redact.rs:201-203` (`llm_api_keys`: `prefixed(text, &["sk-"], is_b64url, 32)`).
- **Who is reached:**
  - `project.rs:962` (`looks_secret`)
  - `project_proposals.rs:474` (`path_evidence` drops the session's `cwd`)
  - `project_backfill.rs:80` (a crate directory is refused)
  - `project.rs:977` (a claim value is refused)
- **Trigger:** any word that starts with `sk-` after a non-alphanumeric character and is followed by 32 or more characters from `[A-Za-z0-9_-]`. The `is_b64url` run includes `-`, so a plain hyphenated name qualifies.
- **Failure scenario (*executed*):**
  - `"see the sk-learn-compatible-estimator-interface-wrapper module"` becomes `"see the [REDACTED:llm_api_key] module"`. The memory's text is rewritten and the memory is tagged `redacted`.
  - `"/home/dev/src/sk-learn-production-model-serving-api"` becomes `"/home/dev/src/[REDACTED:llm_api_key]"`. So a session run in that directory gives no path evidence, and backfill refuses a crate with that name.
  - An agent reading the memory loses a module name it would act on. Project attribution silently loses evidence.
  - The release note says the floor "leaves `sk-live-1234` style prose to the generic rule". It does not leave long hyphenated prose alone.
- **Required fix:** match only shapes real keys have. Either:
  - require a known sub-prefix (`sk-proj-`, `sk-ant-`, `sk-svcacct-`, `sk-admin-`) or a legacy `sk-` key with 48 alphanumeric characters and no hyphen; or
  - require that the body is not just lowercase words joined by hyphens, for example that it contains a digit or an uppercase letter.
- **Regression test:** add these to `new_shapes_leave_ordinary_text_alone`:
  - `"see the sk-learn-compatible-estimator-interface-wrapper module"`
  - `"/home/dev/src/sk-learn-production-model-serving-api"`

  Add a `project.rs` test that `looks_secret` is false for that path. Keep the three positive `llm_api_key` cases in `provider_tokens_are_redacted` passing.

### B3 (P2): The comment says Diners numbers are handled, but `is_card` rejects every Diners number

- **Where:**
  - `crates/remind_me_core/src/redact.rs:293-298`: `card_shaped` says "the Amex/Diners `4-6-5`/`4-6-4`".
  - `redact.rs:306-322`: `is_card` has no `30`/`36`/`38` prefix and no 14-digit length.
- **Failure scenario (*executed*):** the Diners test number is not redacted in either format, with `hits = []`:
  - `"diners 3056 930902 5904"`
  - `"diners 30569309025904"`

  The `[4, 6, 4]` arm of `card_shaped` can never lead to a match. A reader of the comment, or of the README's broad "payment card numbers", will assume Diners is covered.
- **Required fix:** either add Diners (prefix 300–305, 36 or 38; length 14) to `is_card`, or drop "Diners" and `4-6-4` from the comment. If Diners stays out, say in the release note which networks are covered (Visa, Mastercard, Amex, Discover).
- **Regression test:** add `"30569309025904"` and `"3056 930902 5904"` to `card_numbers_with_a_network_prefix_and_luhn_are_redacted` if Diners is added. Otherwise there is no test to add; just fix the comment.

## Failure classes checked

- **Half a change, concurrency, framing edges, model output, retrieval:** not applicable. The diff is a pure function on `&str` with no I/O, storage, HTTP or model calls.
- **Panics on a write path:** I checked slice bounds in `prefixed`, `google_api_keys`, `digit_groups` and `cards_in`. The scan loop always moves forward, because `end > i` when `bytes[i]` is a digit. Ranges start at ASCII digits or ASCII anchors and end at ASCII bytes, so they stay on char boundaries; I probed this with a card next to `é`. K1 is fixed by `coalesce`.
- **Boundary skipped:** every rule runs through the same `redact()`, so every write path, recapture, import, backfill and archive line gets the new rules automatically.
  - Still open: one card number escapes (B1).
  - Not caused by this PR: `scrub_jsonl` only redacts JSON *strings*, so a card number stored as a JSON number in a transcript line is kept (`boundary.rs:57-75`). See the optional improvements.
- **Serialized versus row:** the only new data is the strings in `metadata.redactions`, and no reader parses them by kind. Nothing to round-trip.
- **Hidden rows, who is calling, time as text:** no change.
- **Status that lies or silent success:** `hits` and the `redacted` tag are set exactly when a rule fires. In B1 nothing fires, so the row honestly says "not redacted", which is the defect itself.
- **One rule's match cutting through another's:** rules run in order on the text already redacted, so an earlier match inside a longer token can split it. In my probe, `sk-proj-abcd-AKIAIOSFODNN7EXAMPLE-zzz…` left `sk-proj-abcd-` and the 40-character tail in place. Real keys are random, so this needs a crafted string. I list it as optional hardening, not a finding.
- **Docs:** the README and release note match the code except for B2's "prose" claim and B3's Diners comment. There is no tool-description or ADR drift; ADR-0026 and ADR-0029 only require redaction on every path.

## Tests

- **Go red at abdd0b76, so they guard the K1 and K2 fixes** (I ran them by transplanting them onto an abdd0b76 copy):
  - `nested_and_repeated_prefixes_redact_without_panicking` (panics)
  - `cards_next_to_other_numbers_are_still_redacted`
  - `a_card_glued_into_a_longer_number_is_not_matched`
- **New-shape tests:** `provider_tokens_are_redacted` and the card tests test behaviour that does not exist at base.
- **Coverage gap:** nothing guards the cases in B1, B2 or B3. The tests are listed under each finding.

## Optional improvements (not blocking)

- Apply the token rules in one pass over the original text, merging all rules' ranges, so an earlier rule cannot split a token that a later rule would have caught.
- `scrub_jsonl` could also check JSON number values for card shapes, so a card number stored as a JSON number in an archived transcript line is caught.
- Design note: the card rule rewrites about 10% of 16- or 19-digit ids that start with 4, 5 or 6, because about one in ten random numbers passes Luhn. If agents store such ids, consider requiring context words ("card", "visa", "exp") or grouped formatting for unbroken 19-digit Visa numbers.

## Checks run

All checks ran on a clean `git archive` of the head in scratch space, with its own target directory.

- `cargo fmt --all -- --check`: **pass**.
- `cargo clippy --locked -p remind_me_core -p remind_me_mcp -p remind_me_api -p rusty-remind-me -p remind_me_remote --all-targets -- -D warnings`: **pass**.
- `cargo test --locked --no-fail-fast` over the same five packages: **2364 passed, 3 failed**. The 3 failures are in `peer_discovery_test` and are caused by the sandbox: binding a Unix socket returns `Operation not permitted` (`peer_discovery_test.rs:45`). The diff does not touch that code. On the first run, `import_export_test` also failed because the sandbox blocks writes to `$HOME`; with `HOME` pointed at scratch space it passes.
- `cargo test -p remind_me_core --lib redact`: 18/18 pass.

## Validation gaps

- I could not run `peer_discovery_test` (3 cases) here. Running it on CI or on a host that allows Unix sockets would settle it, but it does not touch this diff.
- There is no source for real Stripe `whsec_` and PyPI token alphabets to check that `is_alnum` and `is_b64url` cover the whole token. A sample of real tokens would settle it.

**Verdict: changes required.** B1 (P1), B2 (P2) and B3 (P2).
