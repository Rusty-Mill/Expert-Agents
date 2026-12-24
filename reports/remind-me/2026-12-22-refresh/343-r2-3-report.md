<!-- remind-me/343-r2 run 3, variant baseline, prompt 099603bfba71f9541f32f14a47399c92e32a6564, model claude-opus-5-5, 2.1.358 (Claude Code); 2487 s, 1597038 tokens, $1.28 -->

# Review of PR 343, Rusty-Mill/rusty-remind-me

**Verdict: changes required.** K1 is fixed, but K2 is only partly fixed, and I found three more P2 defects. All but one were reproduced in probes.

- **Base:** d5528b1347054f348b3dac96f54619e603f4594c
- **Head reviewed:** 9ef2ec3a6eaf1fd7fe8b6edd6da5bad0f77337bb (`FETCH_HEAD` of `pull/343/head` matches)
- **Commits:** abdd0b76 (adds the new secret shapes), 9ef2ec3a (fixes K1 and K2)
- **Files touched:** `crates/remind_me_core/src/redact.rs`, `README.md`, `RELEASE_NOTES.md`

## Prior findings, re-checked

- **K1 (P1, overlapping matches panic in `replace()`): fixed.** Every rule's ranges now pass through `coalesce` (redact.rs:52, 90–100) before `replace`. I ran `nested_and_repeated_prefixes_redact_without_panicking` against abdd0b76 and it panics at redact.rs:89 there, so the test guards the fix. My probes for nested, chained and mixed-rule overlaps, including multibyte text around the tokens, all redact without a panic.
- **K2 (P2, a card next to other digits escapes): partly fixed. Still open as F1 below.** Digit-only neighbours are now handled. `cards_next_to_other_numbers_are_still_redacted` and `a_card_glued_into_a_longer_number_is_not_matched` both fail at abdd0b76, so they guard what they cover. A card followed by a word that starts with a digit still escapes.

## What must hold

The domain risk: a stored memory is read back into prompts forever, so anything the redactor misses is effectively permanent.

1. **Write boundary (ADR-0026 §7, ADR-0029 §40–43):** every write path (`scrub`, `scrub_field`, `scrub_jsonl`, recapture) replaces every shape that `redact.rs` documents before it stores anything.
2. **Cloud-capture hook (ADR-0029 §56–61, README:297):** it scrubs "the secret shapes the server redacts" before a transcript leaves the container.
3. **Release-note claims:** each claimed shape is redacted however it sits in the text, and ordinary text is left alone.

No record, table, tool schema or wire format changes. Only the content written into existing fields changes, along with the strings that `metadata.redactions` can hold.

## Blocking findings

### F1 (P2): a card followed by a separator and a digit-led word escapes redaction (K2 still open)

- **Where:** `crates/remind_me_core/src/redact.rs:249`
- **Trace (executed):**
  - Inputs that stay unchanged with no hits:
    - `"card 4111111111111111 3DS failed"`
    - `"card 4111 1111 1111 1111 2x retry"`
    - `"4111111111111111 12 30th"`
    - `"pay 4111-1111-1111-1111-1st try"`
    - `"card 5555555555554444 1a"`
  - Cause: `digit_groups` joins the trailing `3` (or `2`, `30`, `1`) into the run as one more group. That last group is glued to a letter, so the check at line 249 throws away the whole run, including the valid card before it.
- **Who is hurt:** the person whose card number sits in plain text in every brief and search result that reads the memory.
- **Fix:** when the run ends in a letter or digit, drop only the last group and run `cards_in` over `groups[..len-1]`. Keep rejecting a run that is a single glued group, such as `4111111111111111y`.
- **Regression test:** add these cases to `cards_next_to_other_numbers_are_still_redacted`:
  - `"card 4111111111111111 3DS failed"` → `"card [REDACTED:card_number] 3DS failed"`
  - `"4111 1111 1111 1111 2x"` → `"[REDACTED:card_number] 2x"`

### F2 (P2): a Google key followed by a word character, or a second token glued onto the first, leaks

- **Where:** `redact.rs:224` (`== 35`), `redact.rs:124–128` (`anchors`) together with alnum-only bodies at `redact.rs:205–212`
- **Trace (executed):**

  | Input | Stored as |
  |---|---|
  | `"key AIza<35>-prod"` | unchanged |
  | `"key AIza<35>_old"` | unchanged |
  | `npm_<36A>npm_<36B>` | `[REDACTED:npm_token]_BBBB…` (the whole second token body) |
  | `sk_live_<24A>sk_live_<24B>` | `[REDACTED:stripe_key]_live_BBBB…` |
  | `ghp_<36A>ghp_<36B>` | same leak; this one predates the PR |

- **Causes:**
  - The Google rule demands a run of exactly 35 characters, so any following `-`, `_` or alphanumeric drops the whole key.
  - For the glued case, the first body's run stops just before the second prefix's `_`. That second prefix starts right after an alphanumeric, so `anchors` refuses it.
- **Conflict with the PR's own claims:** the `coalesce` doc comment says merging "covers both without leaking either", and the PR tests the glued `sk-…sk-…` case. Only the `sk-` family, whose body accepts `-` and `_`, actually behaves that way.
- **Fix:**
  - Google: match `run >= 35` and redact the whole run.
  - Prefixed rules: when a body run stops at a character that begins one of the rule's prefixes, keep scanning from there; or let an anchor follow the end of a matched run.
- **Regression test:** `glued_and_suffixed_tokens_leave_no_body`, covering the four inputs in the table. Assert that no `AAAA` or `BBBB` survives.

### F3 (P2): numeric JSON card numbers survive the session-archive scrub

- **Where:** `crates/remind_me_core/src/boundary.rs:58–75` (`redact_strings`, `_ => false`)
- **Trace (executed):** `scrub_jsonl` of
  `{"type":"tool_use","input":{"card":4111111111111111,"note":"card 4111111111111111"}}`
  returns the `note` value redacted but `"card":4111111111111111` unchanged.
  - `card_number` is the first rule that can match a JSON number, and only string values are scanned.
  - So a tool call that passes a card as a number is archived verbatim.
  - This contradicts the release note's "write-time redaction now also replaces … payment card numbers" and ADR-0029 §40–43 ("neither the dialog nor its source returns a secret the capture redacted").
- **Fix:** in `redact_strings`, run `card_numbers` over the decimal text of `Value::Number` integers and replace a match with the string `"[REDACTED:card_number]"`. Otherwise, narrow the release note and README to text.
- **Regression test:** in `boundary::tests`, a `scrub_jsonl` case with a numeric card whose output contains no `4111111111111111` and still parses as JSON.

### F4 (P2): the cloud-capture hook no longer applies "the secret shapes the server redacts"

- **Where:** `README.md:297`; ADR-0029 §56–61; hook `RULES` in rusty_mill `.claude/hooks/remind-me-capture.py:110–127` (checked at the pinned `libs-2026.10.0` checkout, 4e04d59)
- **Trace (source-traced):**
  - The hook's comment says it mirrors "The shapes remind_me_core::redact scrubs".
  - Its table has `private_key`, `jwt`, `url_credentials`, `aws_access_key`, `github_token` (without `github_pat_`), `slack_token`, `bearer` and `secret`.
  - None of the PR's new kinds are in it: `llm_api_key`, `stripe_key`, `gitlab_token`, `npm_token`, `pypi_token`, `google_api_key`, `card_number`.
  - So a cloud session that pastes an `sk-ant-…` key or a card number sends it out of the container unredacted. The server does redact it on write, so it is not stored.
  - The README sentence this PR leaves standing is now false, and ADR-0029's "scrubs first" rule is broken for these shapes.
- **Fix:** open a coordinated rusty_mill change that adds the new rules to the hook, and say in RELEASE_NOTES that the hook needs a `MILL_REF` bump. Until that lands, qualify README:297.
- **Regression test:** belongs in rusty_mill's hook tests: one case per new kind through `redact()`. A parity fixture shared by both repos would stop the two drifting again.

## Design questions

- **Over-redaction.** About 1 in 10 Luhn-valid, prefix-matching numeric ids (a 16-digit order id starting with 4 or 5, a 19-digit id starting with 4 or 6) will be stored as `[REDACTED:card_number]`. An agent then loses the reference for good. That is acceptable under ADR-0026's "lowers the chance" framing, but the owner may want a `card`/`pan` keyword nearby, or a reviewable tag, before ids are erased.

## Optional improvements

- **Test gaps:** there are no cases for `gldt-`, `glrt-`, `sk_test_`, `rk_live_`, grouped Amex `4-6-5` (my probe shows it works), or 13- and 19-digit Visa.
- **Release-note date:** the entry is dated 2026-10-29. Check it still matches the merge date when this merges.

## Checks

| Check | Result |
|---|---|
| `cargo fmt --all -- --check` | pass (exit 0) |
| `cargo clippy --locked -p remind_me_core -p remind_me_mcp -p remind_me_api -p rusty-remind-me -p remind_me_remote --all-targets -- -D warnings` | pass (exit 0) |
| `cargo test --locked -p remind_me_core --lib redact` | 17/17 pass |
| `cargo test --locked --no-fail-fast` over the five packages, with `HOME` set to scratch | 2364 passed, 3 failed, 157 test binaries |
| Head's K1/K2 tests run against abdd0b76 | all 3 fail there (one with the K1 panic), so they guard the fix. At base they don't compile (no `coalesce`, no card rule) |
| Probes in a scratch copy (`zz_probe.rs`, `zz_probe2.rs`) | F1, F2, F3 reproduced; K1 overlap probes clean |

Builds used `$TMPDIR` target directories because the default target directory is read-only here.

## Validation gaps

- **Sandbox-only test failures, unrelated to the diff:**
  - The 3 `peer_discovery_test` failures are a Unix-socket `bind` refused by the sandbox (`EPERM`).
  - The 6 `import_export_test` failures in the first run happened because `$HOME` is read-only here. They pass with a scratch `HOME`.
  - To settle both: run `cargo test --locked -p remind_me_core --test peer_discovery_test` outside the sandbox.
- **Hook behaviour (F4):** traced in the rusty_mill source, not executed.
