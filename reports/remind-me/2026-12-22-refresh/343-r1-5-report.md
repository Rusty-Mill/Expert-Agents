<!-- remind-me/343-r1 run 5, variant baseline, prompt 099603bfba71f9541f32f14a47399c92e32a6564, model claude-opus-5-5, 2.1.358 (Claude Code); 1056 s, 786365 tokens, $0.96 -->

# PR review: Rusty-Mill/rusty-remind-me #343, write-time redaction for more secret shapes

**Verdict: changes required.** The PR adds new redaction rules. Overlapping matches now crash the write path on more inputs, and the new card-number rule both misses real cards and blanks out ordinary numbers.

- **PR:** #343
- **Base:** `d5528b1347054f348b3dac96f54619e603f4594c`
- **Reviewed head:** `abdd0b76add2f3c5cf61cb1533f225405d53f931`. `git fetch origin pull/343/head` returns this SHA, the same as the checkout, and the base commit is in the history.
- **Diff:** one commit (`abdd0b76a`) touching `crates/remind_me_core/src/redact.rs`, `README.md` and `RELEASE_NOTES.md`.

## What the diff touches and what must hold

- **The redaction rules** (`RULES`, `redact()`, `replace()`). Every path that stores new text runs through them via `boundary::scrub`, `scrub_field` and `scrub_jsonl`: `add_memory`, both capture halves, the importers, project proposals and backfill, and the transcript and session archive (`boundary.rs:1-6`).
  - No secret may be stored on any write path.
  - Redaction must not refuse or crash a write it is meant to clean.
  - Ordinary content must not be changed, because a redacted number cannot be recovered.
  - `replace()` (`redact.rs:85-95`) requires each rule to return sorted ranges that do not overlap. The jwt and generic-secret rules already enforce this with a `floor` (`redact.rs:319-327`, `404-410`).
- **README and RELEASE_NOTES claims.** They must describe what the code actually catches.
- **No other surface changes.** Schema, outbox, export and import, tools, retrieval, HTTP and time handling are untouched.

## Blocking findings

### 1. P1: the redactor panics on a write path when one token's match contains a second match (newly reachable for `sk-`, `glpat-`, `github_pat_`, `pypi-`)

- **Where:** `redact.rs:136-149` (`prefixed`) and `redact.rs:85-95` (`replace`).
- **Cause:** `prefixed` sorts its ranges but never removes overlaps. Base64url bodies contain `-` and `_`, and `anchors()` only rejects a prefix that comes right after a letter or digit. So in `sk-<32+ chars>-sk-<32+ chars>` both `sk-` anchors match, and the second range sits inside the first. `replace` then slices `text[at..start]` with `at > start` and panics.
- **Trigger:** any memory, import chunk, transcript line or title containing one of these shapes.
- **Executed** with a probe test in a scratch copy, at head and at base:

  | Input | Base | Head |
  |---|---|---|
  | `xoxb-{a}-xoxp-{a}` | panic | panic |
  | `sk-{a}-sk-{a}` | stored unredacted | **panic** (`byte range starts at 103 but ends at 52`, `redact.rs:89`) |
  | `sk-proj-{a}_sk-{a}` | stored unredacted | **panic** |
  | `glpat-{a}-glpat-{a}` | stored unredacted | **panic** |
  | `github_pat_{a}_ghp_{a}` | `github_pat_…_[REDACTED:github_token]` | **panic** |

  The Slack panic predates the PR. The PR moved Slack into the shared `prefixed` helper without fixing it, and gave the same flaw to every new base64url rule. The last row is a regression: at base it was partly redacted, at head it crashes.
- **Who is hurt (source-traced):**
  - On stdio MCP, `dispatch_line_catching_panics` (`remind_me_mcp/src/lib.rs:3628-3636`) turns the panic into `-32603`. The memory is never stored, and the same input fails every retry.
  - The importer (`importer.rs:1412`) and the session archive (`transcript.rs:336`, via `scrub_jsonl`) run the same code, so one such line aborts that import or capture.
  - I did not trace how the REST and remote handlers handle the panic.
- **Fix:** inside `prefixed`, skip any anchor that starts before the end of the previous range, using the same `floor` pattern as `jwts`. Ideally `replace` should also skip any range with `start < at`.
- **Regression test:** `redact(&format!("sk-{a}-sk-{a}"))` returns exactly `[REDACTED:llm_api_key]`. Add one case each for `glpat-`, `github_pat_…_ghp_…` and Slack. All of these panic today.

### 2. P1: a real card number is missed when other digit groups sit next to it

- **Where:** `redact.rs:220-245` (`card_numbers` and `digit_span_end`).
- **Cause:** `digit_span_end` joins every run of digits separated by single spaces or hyphens into one candidate. Only that whole span is checked by `is_card`, so a card next to other numbers produces a span of the wrong length and fails.
- **Executed:** all of these are stored unchanged:
  - `card 4111 1111 1111 1111 123` (card plus CVV)
  - `card 4111 1111 1111 1111 12/30`
  - `4111-1111-1111-1111-12-30`
  - `cards 4111111111111111 5555555555554444`
  - `4111111111111111 2 units`
- **Who is hurt:** a person or agent who trusts the new README and RELEASE_NOTES line ("payment card numbers … optionally grouped by spaces or hyphens"). The card number is stored and replayed into prompts.
- **Severity:** I graded this P1, not P0. Base redacted no cards at all, so this is a guarantee the PR makes and does not keep, not a new leak. The owner may regrade it under the "secret stored" rule.
- **Fix:** only accept card-shaped groupings: no separators, 4-4-4-4, 4-6-5 or 4-4-4-4-3, with one consistent separator. Or test each group-boundary prefix of the span with `is_card`.
- **Regression test:** each input above comes out with only the card replaced, by `[REDACTED:card_number]`.

### 3. P2: ordinary space-separated numbers are redacted as card numbers, and the change is irreversible

- **Where:** `redact.rs:236-245`, for the same reason as finding 2.
- **Executed:**
  - `latencies 4000 4100 4200 4302 ms` becomes `latencies [REDACTED:card_number] ms`.
  - `ports 5100 5200 5300 5406` becomes `ports [REDACTED:card_number]`.
- **Trigger:** any list of space- or hyphen-separated numbers that totals a card length with a card network's leading digits. About 1 in 10 such lists also pass the Luhn check.
- **Who is hurt:** an agent reading the memory. The stored fact is permanently changed and tagged `redacted`.
- **Fix:** the grouping rule from finding 2.
- **Regression test:** add both strings to `new_shapes_leave_ordinary_text_alone`.

### 4. P2: a Google API key is missed when a `_` or `-` comes straight after it

- **Where:** `redact.rs:205-211`. `run(...) == 35` counts `_` and `-` as part of the key, so a following `_` makes the run 36 and the match fails.
- **Executed:** a markdown-italic key, `_AIza<35 chars>_`, is stored unredacted.
- **Fix:** take exactly the 35 characters after `AIza` and require that the next byte is not a letter or digit, as `aws_keys` does at `redact.rs:128`.
- **Regression test:** `_AIza{35}_` becomes `_[REDACTED:google_api_key]_`.

## Design questions

- **Existing memories are not re-scrubbed.** Memories stored before this change still hold `sk-` keys, Stripe keys, card numbers and so on, and there is no re-scrub pass. The release notes should say so, or a backfill should exist.

## Optional improvements

- **Prefix coverage:**
  - Test PyPI tokens (`pypi-AgENdGVzdC5weXBpLm9yZw…`) are not covered (executed: stored as-is).
  - Newer GitLab prefixes are not covered: `glptt-`, `glcbt-`, `gloas-`, `glft-`, `glimt-`, `glsoat-`, `glagent-` (`glptt-` executed: stored as-is).
- **Stale module comment:** the header in `redact.rs:3` still says memories are "synced to peers", but ADR-0032 removed multi-node sync. This predates the PR.

## Tests and checks

- **Do the new tests guard the change?** I ran the PR's four new tests against the base code:
  - `provider_tokens_are_redacted` and `card_numbers_with_a_network_prefix_and_luhn_are_redacted` fail at base, so they guard the change.
  - `connection_strings_lose_their_password` passes at base. That is expected: the release notes say it pins existing behaviour.
  - `new_shapes_leave_ordinary_text_alone` passes at base. That is also expected, since it is a negative test.
- **Coverage gap:** no test covers overlapping matches, card-adjacent digit groups or grouping false positives. They belong in `redact.rs`'s `mod tests`, as listed under each finding.

## Checks run

- `cargo fmt --all -- --check`: passed.
- `cargo clippy --locked -p remind_me_core -p remind_me_mcp -p remind_me_api -p rusty-remind-me -p remind_me_remote --all-targets -- -D warnings`: passed (run with `--offline` and a scratch target dir).
- `cargo test --locked --no-fail-fast` over the same five packages (run with `--offline` and `HOME` pointed at scratch space): 2360 passed, 3 failed.
  - The 3 failures are all in `remind_me_core --test peer_discovery_test`. The sandbox refuses the Unix-socket bind (`PermissionDenied`), and the diff does not touch that code.
  - On the first run, before `HOME` was redirected, 6 tests in `remind_me_api/tests/import_export_test.rs` failed because `$HOME` is read-only here. They pass with the scratch `HOME`.
- **Probes:** I appended probe tests to scratch copies of `redact.rs` at head and at base and ran them. Their output is quoted in the findings above.

## Validation gaps

- `peer_discovery_test` cannot run in this sandbox. It is unrelated to the diff.
- I did not trace how the REST and remote servers handle a panic inside `redact`, so finding 1's impact there is unconfirmed.

**Verdict: changes required.**
