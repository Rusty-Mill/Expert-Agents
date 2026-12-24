<!-- remind-me/343-r1 run 1, variant baseline, prompt 099603bfba71f9541f32f14a47399c92e32a6564, model claude-opus-5-5, 2.1.358 (Claude Code); 699 s, 1119561 tokens, $1.08 -->

I found four blocking defects in PR 343, so the verdict is **changes required**. The worst is a panic on every write path, which four of the new rules can trigger.

**Repository:** Rusty-Mill/rusty-remind-me, **PR:** 343
**Base:** `d5528b1347054f348b3dac96f54619e603f4594c`
**Reviewed head:** `abdd0b76add2f3c5cf61cb1533f225405d53f931` (the fetched `pull/343/head` matches it)
**Diff:** `crates/remind_me_core/src/redact.rs`, `README.md`, `RELEASE_NOTES.md`; one commit.

## What the diff touches and what must hold

- **The `redact()` → `guard()` / `scrub*` write boundary.** Every path that stores text calls it (`boundary.rs:19-76`): `add_memory` (`db/queries.rs:56`), capture (`capture.rs:110,382`), transcript and recapture (`transcript.rs:482`), the importer (`importer.rs:1412`), titles (`scrub_field`), the JSONL archive (`scrub_jsonl`), and the project claim secret check (`project.rs:965,998`).
  - It must never panic.
  - It must replace only secrets (ADR-0026 §7).
  - Running it twice must give the same result, because importing an export runs it again.
- **What the README and release notes promise.** The new kinds must actually be caught in the shapes the text describes.
- **The cloud-capture hook (ADR-0029, README:297).** It must scrub "the secret shapes the server redacts".

## Blocking findings

### 1. P1: overlapping matches make `replace` panic on every write path (executed)

- **Where:** `redact.rs:136-149` (`prefixed`) and `redact.rs:85-95` (`replace`). Reached through the new `llm_api_keys` (`sk-`), `github_pat_` (`is_word`), `gitlab_tokens` and `pypi_tokens`.
- **Cause:** `anchors()` only rejects a match preceded by a letter or digit. A second prefix preceded by `-` or `_` sits inside the run of the first match. `prefixed` returns both ranges, and `replace` then slices `text[at..start]` with `start < at`.
- **Executed probe:** each of these panics with `byte range starts at 89 but ends at 46` (`redact.rs:89`):
  - `k sk-<40 a>-sk-<40 b> end`
  - `github_pat_<60>_github_pat_<60>`
  - `glpat-<20>-glpat-<20>`
  - `pypi-AgEI…<30>-pypi-AgEI…<30>`
- **Older bug, now shared:** the Slack rule has the same bug at base, and the PR moves it into the shared helper that the new rules use.
- **Who is hurt:**
  - stdio MCP catches handler panics (`remind_me_mcp/src/lib.rs:3632`) and returns an error.
  - The CLI `capture-transcript`, the importer batch, the folder watcher and the other servers abort.
  - The dialog is the whole transcript, so once a session contains such a string, every later `Stop`, `PreCompact` and `SessionEnd` capture of it panics again. That session is never stored.
- **Fix:** in `prefixed`, drop any range that starts before the previous range ends (the `floor` pattern `jwts` and `generic_secrets` already use). Also make `replace` skip or merge overlaps so no future rule can panic it.
- **Regression test:** each of the inputs above, plus `xoxb-…-xoxb-…`, gives exactly one `[REDACTED:<kind>]` and no panic. It is red at the head.

### 2. P1: a card number followed by another number escapes redaction (executed)

- **Where:** `redact.rs:212-221` (`card_numbers`) and `223-232` (`digit_span_end`).
- **Cause:** the span greedily joins every digit group separated by a single space or hyphen. It then judges the whole span once and skips past it, so no shorter span is tried.
- **Executed probe:** all of these were stored unchanged with no hits:
  - `card 4111 1111 1111 1111 123 exp 12/30` (card then CVV)
  - `card 4111111111111111 2030`
  - `card 4242-4242-4242-4242 12 30`
  - `pay 5555 5555 5555 4444 9 times`
- **Impact:** a card number is stored in clear text, although RELEASE_NOTES and README:267 now say card numbers "optionally grouped by spaces or hyphens" are redacted. Base stored these too. I graded it P1 rather than P0 because the PR does not add exposure; it fails to deliver what it claims, and agents and people will rely on that claim.
- **Fix:** test each group boundary as a candidate end, longest first, or match only the real groupings (4-4-4-4, 4-6-5, 4-4-4-4-3) at group boundaries.
- **Regression test:** `4111 1111 1111 1111 123` → `[REDACTED:card_number] 123`, plus the 4242 and 5555 cases above.

### 3. P1: lists of unrelated numbers are permanently rewritten as card numbers (executed)

- **Where:** the same span logic, `redact.rs:223-232` with `is_card` at `234-252`.
- **Cause:** any run of numbers separated by single spaces or hyphens is treated as one candidate card. Luhn passes about 1 time in 10.
- **Executed probe:** of 10,000 strings shaped `ports 4xxx xxxx xxxx xxxx`, exactly **1,000** came back as `[REDACTED:card_number]` and tagged `redacted`.
- **Impact:** port lists, PIDs, counters or table rows in a memory, dialog, archived transcript or title are irreversibly replaced. Agents then read a "secret" where a fact was.
  - The project claim check (`project.rs:965`) treats a positive as a secret, so a claim value or project name with such a list is refused (ADR-0027).
  - Importing an export runs the boundary again, so the imported store can differ from the source.
- **Fix:** accept only an ungrouped run, or one of the real groupings above. Never join arbitrary numbers.
- **Regression test:** extend `new_shapes_leave_ordinary_text_alone` with space-joined four-number lists that pass Luhn, for example generated in a loop and asserting zero hits.

### 4. P2: the `sk-` rule redacts ordinary kebab-case names (executed)

- **Where:** `redact.rs:181-186`.
- **Executed probe:**
  - `see sk-learn-gradient-boosting-classifier-tutorial-part-two` → `see [REDACTED:llm_api_key]`
  - `branch /sk-refactor-the-retrieval-admission-stage-for-rerank` → `branch /[REDACTED:llm_api_key]`
- **Doc conflict:** the comment says the 32-character floor leaves prose alone. Any slug of 32 or more characters after a word-start `sk-` is caught.
- **Fix:** require something key-like in the body (for example digits and mixed case, or no run of lowercase words separated by `-`), or match known forms (`sk-proj-`, `sk-ant-`, `sk-svcacct-`, and plain `sk-` followed by letters and digits only).
- **Regression test:** both strings above added to `new_shapes_leave_ordinary_text_alone`.

## Failure classes ruled out

- **Half a change, concurrency, time as text, framing edges, model output, retrieval:** not touched. The diff is a pure function with no I/O, state or HTTP.
- **Serialized versus row:** no field or format changes. The `metadata.redactions` kinds are open strings and nothing in the tree lists the kinds. The only knock-on is the import re-scrub in finding 3.
- **Tool surface:** unchanged. `stripe_key` (letters and digits only), `npm_token` and `google_api_key` (exactly 35 characters) cannot overlap. Earlier rules' `[REDACTED:…]` markers do not set off later rules.

## Design questions

None.

## Optional improvements

- `scrub_jsonl` skips JSON numbers, so a card stored as a number in a transcript is never redacted. This predates the PR but now matters.
- The module doc at `redact.rs:3` still says "synced to peers", which is stale since ADR-0032.

## Checks performed

| Check | Result |
|---|---|
| `cargo fmt --all -- --check` | passed (exit 0) |
| `cargo clippy --locked -p remind_me_core -p remind_me_mcp -p remind_me_api -p rusty-remind-me -p remind_me_remote --all-targets -- -D warnings` | passed |
| `cargo test --locked -p remind_me_core --lib` | 527 passed, 1 failed. The failure was `dbs_import` writing under a read-only `$HOME` in the sandbox; it passed when rerun with `HOME` pointed at scratch. |
| `cargo test --locked -p remind_me_core --test archive_test --test capture_test --test boundary_test` | 12, 8 and 16 passed |
| PR's new tests run on base `redact.rs` | `provider_tokens_are_redacted` and `card_numbers_…` fail at base, so they guard the change. `connection_strings_lose_their_password` and `new_shapes_leave_ordinary_text_alone` pass at base, as expected for a pin and a false-positive guard. |
| Scratch probes (head `redact.rs` in `$TMPDIR/probe343`) | panics, false negatives and false-positive rate as reported above |

## Validation gaps

- **Cloud-capture hook drift.** README:297 and ADR-0029 say the cloud-capture hook (`remind-me-capture.py`, kept in rusty_mill) scrubs "the secret shapes the server redacts". After this PR the server catches `sk-`, Stripe, GitLab, npm, PyPI and Google keys and card numbers. That hook is outside this tree. If it has not gained the same shapes, those secrets leave the cloud container before the server sees them, and the README claim is false. To settle it, diff the hook's patterns at the pinned `MILL_REF` against `RULES`.
- **Remaining test suites.** I did not run `cargo test` for the other four packages. Clippy compiled them, and the change is confined to `remind_me_core::redact`.

## Verdict

**Changes required.**
