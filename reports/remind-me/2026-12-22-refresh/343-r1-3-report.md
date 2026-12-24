<!-- remind-me/343-r1 run 3, variant baseline, prompt 099603bfba71f9541f32f14a47399c92e32a6564, model claude-opus-5-5, 2.1.358 (Claude Code); 2271 s, 2658451 tokens, $1.72 -->

# Review of PR 343 (Rusty-Mill/rusty-remind-me): changes required

- **Base:** `d5528b1347054f348b3dac96f54619e603f4594c`
- **Reviewed head:** `abdd0b76add2f3c5cf61cb1533f225405d53f931`. I fetched `pull/343/head` and it matches this SHA.
- **Diff:** `crates/remind_me_core/src/redact.rs`, `README.md` and `RELEASE_NOTES.md`. The PR adds eight new redaction kinds and refactors the GitHub and Slack rules onto a shared `prefixed` helper.

**Verdict: changes required.** Two P1 defects and one P2 defect, all reproduced by running the code.

## Invariants checked
- **Redacted content:** each rule returns disjoint ranges, and `redact` never panics on any input. Every write path relies on this: add, both capture halves, decompose, the importers, the project and backfill paths, and the session archive (`boundary.rs:1-6`).
- **Stored record:** a memory keeps its content unless a real secret is removed. Redaction happens at write time and can't be undone, so a false positive deletes part of the memory for good.
- **Documented coverage:** the README (line 267) and release-note claims describe what the code actually catches.
- **`metadata.redactions` and the `redacted` tag:** only the kind strings are new. No code outside `redact.rs` lists the kinds, so nothing downstream breaks. The serialized forms (export, backup, outbox) carry the stored string unchanged.

## Blocking findings

### 1. P1: overlapping matches inside one rule make every write path panic (executed)
**Where:** `redact.rs:136-149` (`prefixed` has no floor) and `redact.rs:85-95` (`replace` assumes the ranges are disjoint; the panic is at line 89).

**Cause:** `anchors` only rejects a prefix that follows a letter or digit. These rules also accept `-` or `_` in the token body:
- `sk-` (184)
- `glpat-`/`gldt-`/`glrt-` (168)
- `github_pat_` (163)
- `pypi-…` (199)

So a second prefix inside the first token's body, after `-` or `_`, produces a nested range. `replace` then slices `text[end..start]` and panics. The Slack rule already panicked at base (I ran `xoxb-…-xoxb-…` there). This PR copies the same unguarded pattern into four new rules.

**What happens (all reproduced unless noted):**
- **add:** content `rotate sk-<32 chars>-sk-<32 chars> today` makes `queries::add_memory` panic with "byte range starts at 78 but ends at 43".
- **REST:** an authenticated `POST /api/memories` with that content unwinds out of `serve_one`. `ApiServer::run` (`remind_me_api/src/lib.rs:128-140`) has no `catch_unwind` and runs on the CLI main thread (`remind_me_cli/src/main.rs:821-822`). So one request ends the `api` process and leaves its pid file behind. I reproduced the unwind out of `serve_one`; the process exit follows from the code.
- **Import half-applied:** I imported a four-section Markdown file with the key in section three. Sections one and two were stored, then the import panicked with no report. Retrying the same file panicked again and left **4** memories: the import is never recorded, so each retry duplicates the earlier chunks. The chunk loop (`importer.rs:1379-1430`) has no transaction.
- **Folder watcher (traced in source):** the watcher thread (`watcher.rs:788-811`) has no `catch_unwind`. A transcript containing such text kills ingestion for the life of the process, and the panic recurs after a restart.
- **stdio MCP:** catches the panic (`remind_me_mcp/src/lib.rs:3632`), but rows a partial import already wrote stay in the store.
- **Who is hit:** any caller who pastes two keys joined by `-` or `_`, or one real `sk-proj-`/`sk-ant-` key whose random body happens to contain `-sk-` or `_sk-`. That is rare but possible.

**Fix:** in `prefixed`, skip anchors that start before the end of the last accepted range (the same floor `jwts` uses), sorting across all prefixes first. Also make `replace` merge or skip overlapping ranges as a defence.

**Regression tests:**
- A unit test that `redact` returns exactly one `[REDACTED:<kind>]` for each of `sk-…-sk-…`, `glpat-…-glpat-…`, `xoxb-…-xoxb-…` and `github_pat_…_ghp_…`. All four panic today.
- A `boundary_test` or importer test that a document containing that text imports every chunk, redacted.

### 2. P1: the card rule misses a card followed by an expiry date, CVV or any other number (executed)
**Where:** `redact.rs:240-249` (`digit_span_end`) and `RELEASE_NOTES.md:8`.

**Cause:** `digit_span_end` joins *every* digit group separated by a single space or hyphen into one span. `is_card` then rejects the span because its total length is wrong. These all reach storage unredacted, with no hits:
- `card 4111 1111 1111 1111 12/30 cvv 123`
- `4111111111111111 05/27`
- `pay 4111 1111 1111 1111 123`
- `on 2026 4111111111111111 charged`

The PR's own test passes only because it puts a comma after the card (`, exp 12/30`). The release note and README say card numbers are redacted, "optionally grouped by spaces or hyphens". For the most common way people paste a card (number, then expiry or CVV), that claim is false. A person or agent who trusts it stores the card, and it is replayed into prompts.

**Grade:** this is P1, not P0, because base stored these cards too. The defect is a containment guarantee the PR documents and doesn't deliver.

**Fix:** inside the joined span, try each cut at a separator where the digits so far number 13 to 19. Alternatively, accept only the standard group layouts (4-4-4-4, 4-6-5, 4-6-4) and stop the span at a layout break.

**Regression test:** add the four inputs above to `card_numbers_with_a_network_prefix_and_luhn_are_redacted`.

### 3. P2: false positives permanently delete ordinary content (executed)
**Where:** `redact.rs:184-186` (`sk-` followed by 32 or more base64url characters, any mix) and `redact.rs:260` (Visa at 19 digits).

**What happens:**
- `branch sk-refactor-retrieval-pipeline-budgets-v2 merged` is stored as `branch [REDACTED:llm_api_key] merged`.
- `see /docs/sk-learn-compatible-estimators-guide` loses its path.
- `hash 4000000000000000006 seed` is stored as `[REDACTED:card_number]`. About one in ten 19-digit numbers starting with 4 passes Luhn, so u64 hashes and seeds get caught.

The memory loses these facts at write time, and nothing can recover them. The doc comment at 181-183 claims the 32-character floor "leaves … prose to the generic rule", which is true only for short prose.

**Fix:** require a real key's character mix in an `sk-` body (at least one digit and one uppercase letter), and require separators for 19-digit Visa numbers.

**Regression test:** add these three inputs to `new_shapes_leave_ordinary_text_alone`.

## Design questions
None. No ADR decision is involved.

## Optional improvements
- `scrub_jsonl` redacts strings only (`boundary.rs:58-75`), so a card stored as a JSON number in an archived transcript line survives. This matches the documented string-only behaviour, but the README's card claim reads wider than that.
- The importer has no transaction (`importer.rs:1379`), so any error partway through half-applies an import. This predates the PR; finding 1 just makes it reachable from content alone.
- The release note could say redaction is not retroactive: rows written before this PR still hold the new shapes.
- JCB, Diners and UnionPay cards aren't covered, while the README says "payment card numbers" without qualification.
- `redact.rs:3` still says "synced to peers", which ADR-0032 removed. This predates the PR.

## Checks and results
- **`cargo fmt --all -- --check`:** passed.
- **`cargo clippy --locked …` (five packages, `--all-targets -D warnings`, offline):** passed.
- **`cargo test --locked` (five packages) in the tree:** six `import_export_test` tests failed with `ReadOnlyFilesystem`. They write under `$HOME`, which the sandbox makes read-only, and cargo stopped at that binary.
- **Same suite rerun with `--no-fail-fast`** on a `git archive` copy of the head, with `HOME` set to scratch: **2,360 passed, 3 failed**. All three failures are in `peer_discovery_test`: the sandbox refuses `UnixListener::bind` (EPERM), and the diff doesn't touch that code.
- **`redact` unit tests at head:** 13 passed.
- **The new tests run against base:**
  - `provider_tokens_are_redacted` and `card_numbers_…` fail at base, so they guard the change.
  - `connection_strings_lose_their_password` and `new_shapes_leave_ordinary_text_alone` pass at base. That is expected: they cover existing behaviour and things that must stay unredacted.
- **Probes:** a scratch crate with the head and base `redact.rs`, plus end-to-end probes through `add_memory`, `import_bytes` and the REST `serve_one`. These are the "executed" traces above.

## Validation gaps
- I didn't run a panic through the remote (tokio) MCP path.
- `peer_discovery_test` needs a run outside the sandbox.
- No real provider keys were used. Fixtures are synthetic, built to the documented formats.

**Verdict: changes required.**
