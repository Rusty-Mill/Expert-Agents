<!-- remind-me/343-r1 run 4, variant baseline, prompt 099603bfba71f9541f32f14a47399c92e32a6564, model claude-opus-5-5, 2.1.358 (Claude Code); 1683 s, 1297938 tokens, $1.13 -->

# Review: Rusty-Mill/rusty-remind-me PR 343

**Changes required.** Two P1 defects in the new redaction rules, both reproduced. The new `sk-`, GitLab, `github_pat_` and PyPI rules can panic the write path and take down the REST server. The card-number rule misses the most common way people paste a card.

- **Base:** `d5528b1347054f348b3dac96f54619e603f4594c`
- **Head reviewed:** `abdd0b76add2f3c5cf61cb1533f225405d53f931`. The fetched `pull/343/head` matches it.
- **Diff:** one commit touching `crates/remind_me_core/src/redact.rs`, `README.md` and `RELEASE_NOTES.md`.

## What the change touches, and what must hold
- **`redact::redact` / `guard`.** Every write path runs it through `boundary::scrub`, `scrub_field` or `scrub_jsonl`: add memory, both capture halves, the importers, project facts, backfill, proposals, and the transcript archive in the dialog store. Two rules apply (ADR-0026, ADR-0029 §40): a matching secret is never stored, and redaction must never fail a write.
- **`project::looks_secret`** (`project.rs:962`) uses the same rules to refuse a claim value or a session's `cwd`/`git_remote` (ADR-0027 §73). So a new rule that wrongly matches will refuse identifiers.
- **Stored content after redaction.** The text is rewritten for good, tagged `redacted`, and its `metadata.redactions` lists the rule kinds that fired. Export, backup and restore carry that same scrubbed text, and the PR adds no field, so the serialized forms are unaffected.

## Blocking findings

### 1. P1: Write path panics when a matched token contains a second `-sk-`, `-glpat-` or `_github_pat_` (executed)
- **Where:** `redact.rs:136` (`prefixed`) makes overlapping ranges, and `redact.rs:89` (`replace`) slices `text[at..start]` with `at > start`.
- **Trigger:** the anchor check only rejects a prefix that follows an alphanumeric. A `-` or `_` inside a match therefore starts a second match nested in the first, for every rule whose run allows `-` or `_`. That covers four of the new rules: `llm_api_key`, `gitlab_token`, `github_pat_` and `pypi_token`. The PR routes Slack through the same helper, where this panic already existed on base; the PR now spreads it to the four new rules.
- **Trace (executed in a scratch copy):**
  - `redact("sk-<40 chars>-sk-<40 chars>")` panics with "byte range starts at 87 but ends at 44".
  - `glpat-…-glpat-…` and `github_pat_…_github_pat_…` panic the same way.
  - Through the real REST stack (`authed_server`, then `POST /api/memories` with that content), the panic escapes `serve_one`.
- **Impact:**
  - `ApiServer::run` (`remind_me_api/src/lib.rs:128-139`) handles one request at a time and never catches a panic. One authenticated write stops the REST API for every client.
  - Stdio MCP catches the panic (`remind_me_mcp/src/lib.rs:3632`), but returns an error for a plain write.
  - Capture and import also call `redact` on every string in the transcript (`scrub_jsonl`) and on every chunk. Any session whose output contains such a string aborts.
  - Who is hurt: every agent and person using that server.
- **Fix:** in `prefixed`, skip an anchor that falls inside the previous match, using the same `floor` pattern as `jwts` and `generic_secrets`. Alternatively, merge overlapping ranges in `replace` so no rule can do this again.
- **Regression test:** `nested_prefixes_do_not_panic`. It feeds `sk-…-sk-…`, `glpat-…-glpat-…`, `github_pat_…_github_pat_…` and `xoxb-…-xoxp-…` and expects exactly one `[REDACTED:<kind>]` each. It panics at head.

### 2. P1: A card followed or preceded by another number is not redacted, so the release note and README claims are false (executed)
- **Where:** `redact.rs:216-249` (`card_numbers`, `digit_span_end`); the claim is at `RELEASE_NOTES.md:8` and in the README.
- **Trigger:** `digit_span_end` keeps absorbing any digit group joined by a single space or hyphen, then tests the whole span. Any extra group makes the length wrong, and the rule moves past the entire span.
- **Trace (executed):** each of these is stored unchanged:
  - `4111 1111 1111 1111 12/30` (card then expiry)
  - `4111 1111 1111 1111 123` (card then CVV)
  - `qty 2 4111 1111 1111 1111`
  - `card 4111111111111111 2030`
  - `4111-1111-1111-1111-0`
- **Impact:** "number, expiry, CVV" is the usual pasted form. Base stored all card numbers too, so this is not a regression. But the PR's notes tell operators and agents that cards are now redacted, and they will act on that. I grade it P1 rather than P0 for that reason.
- **Test gap:** the PR's test wraps every case as `"card {card}, exp 12/30"` (`redact.rs:527`). The comma ends the span, which hides the bug.
- **Fix:** inside a span, test every run of whole groups (each group start to each group end, longest first) and redact the one that passes `is_card`.
- **Regression test:** add the five inputs above to `card_numbers_with_a_network_prefix_and_luhn_are_redacted`, expecting only the card replaced, for example `[REDACTED:card_number] 12/30`.

## Design questions (for the owner)
- **Card rule versus long numeric ids.** Any standalone 13-, 16- or 19-digit number starting with 4 is redacted whenever its Luhn check passes, about 1 in 10. The same goes for 16-digit numbers in the 51–55 and 2221–2720 ranges. Order and other ids of these shapes will sometimes be rewritten in stored content for good. Through `looks_secret`, the same rule also refuses claim objects and session anchors. Is losing these ids acceptable?
- **`sk-` matching ordinary hyphenated words.** `sk-` followed by 32 or more letters, digits, `-` or `_` matches a kebab-case slug such as `docs/sk-…` too. That rewrites prose and could refuse a branch or path used as a claim value.

## Optional improvements
- TestPyPI tokens (`pypi-AgENdGVzdC5weXBpLm9yZw…`) and other GitLab prefixes (`glcbt-`, `glptt-`, `gloas-`) are not covered. The release note could name what is covered, or the rules could add them.
- The module doc still says the store is "synced to peers" (`redact.rs:3`). This predates the PR; ADR-0032 removed sync.

## Failure classes checked
- **Half a change, ordering, concurrency:** not applicable. The change is a pure function with no transactions or shared state.
- **Serialized versus row:** no new field. The scrubbed text and `metadata.redactions` flow through export, backup and restore as before.
- **Boundary skipped:** all write paths share `boundary::scrub*`, and grep found no second rule list. Recapture and archive go through `scrub_jsonl`.
- **Silent success:** finding 2 is a quiet miss. Finding 1 is a crash, not a silent success.
- **Hidden rows, time as text, framing, model output, retrieval, who is calling:** the diff touches none of these. The millisecond-timestamp case is tested and holds.
- **Rule order:** a long `API_KEY=sk-…` is caught by `llm_api_key` first, and `generic_secrets` then skips the `[REDACTED:` marker. The existing `sk-live-12345678` case is under the 32-character floor and still goes to `secret`.

## Tests against base
Each new test except one goes red without the change:
- `provider_tokens_are_redacted` and `card_numbers_with_a_network_prefix_and_luhn_are_redacted`: **fail at base**, as they should.
- `new_shapes_leave_ordinary_text_alone`: passes at base. That's acceptable for a false-positive guard.
- `connection_strings_lose_their_password`: passes at base, as the PR says it should (it pins existing behaviour).

## Checks run
All builds and tests ran in clean `git archive` copies under `$TMPDIR`, with an external target directory. The reviewed tree was not modified.
- `cargo fmt --all -- --check`: **passed**.
- `cargo clippy --locked -p remind_me_core -p remind_me_mcp -p remind_me_api -p rusty-remind-me -p remind_me_remote --all-targets -- -D warnings`: **passed**. Cargo printed non-fatal manifest warnings about a `{{plugin-name}}` template.
- `cargo test --locked --no-fail-fast` over the same five packages, with `HOME` pointed at a writable scratch directory: **2360 passed, 3 failed**.
  - All 10 `redact::tests` pass.
  - The 3 failures are in `peer_discovery_test`, with `PermissionDenied` at `peer_discovery_test.rs:45`. The sandbox blocks that operation, and the test has nothing to do with redaction.
  - With the real read-only `HOME`, 111 tests failed with `ReadOnlyFilesystem`. That is also the sandbox.
- **Probes (executed):** the redact unit probes and the REST `POST /api/memories` probe described in findings 1 and 2.

**Validation gaps:**
- `peer_discovery_test` could not run in the sandbox. Re-run it on an unsandboxed host.
- `remind_me_remote` was not exercised end to end under the panic. It is covered only by the suite run, which has no nested-prefix case.

## Verdict
**Changes required.**
