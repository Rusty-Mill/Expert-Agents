<!-- remind-me/343-r1 run 2, variant baseline, prompt 099603bfba71f9541f32f14a47399c92e32a6564, model claude-opus-5-5, 2.1.358 (Claude Code); 446 s, 724047 tokens, $0.83 -->

I found three blocking defects in PR 343, so the verdict is **changes required**. The worst is a write-path panic that the PR makes reachable, one case of it a regression. The second is that the new card rule misses card numbers in common layouts, which the release note claims it catches.

- **Repository:** Rusty-Mill/rusty-remind-me, PR 343
- **Base:** `d5528b1347054f348b3dac96f54619e603f4594c`
- **Head:** `abdd0b76add2f3c5cf61cb1533f225405d53f931` (I fetched `pull/343/head` and it matches)
- **Diff:** `crates/remind_me_core/src/redact.rs`, `README.md`, `RELEASE_NOTES.md`

## What the diff touches
Only the write-time redaction rules. They run through `boundary::scrub`, `scrub_field` and `scrub_jsonl`, which cover memory writes, both capture halves, the importers and the raw session archive. No tables, tools or stored formats change, so export, backup and the MCP and REST contracts are unaffected.

Invariants:
- **Containment:** a secret shape the rules claim to catch never reaches storage.
- **No crash:** redaction never panics on any input. A panic on this path aborts the write, and on the folder watcher it ends capture.
- **Memory truth:** ordinary text is left alone.

## Blocking findings

### 1. P1: overlapping token matches panic the write path; one case is a regression
- **Where:** `replace` at `redact.rs:85-95` (panics at line 89), fed by `prefixed` at `redact.rs:136-149`.
- **Cause:** `prefixed` sorts its ranges but never merges overlapping ones. The body characters allowed for `sk-`, `glpat-`/`gldt-`/`glrt-` and `xox*-` include `-`, and those for `github_pat_` include `_`. So a second prefix inside a matched run is still a valid anchor, its range starts inside the first one, and `&text[at..start]` slices with start > end.
- **Executed** (scratch crate built from the head `redact.rs`; `a` is 48 base64url characters):

| Input | Base | Head |
|---|---|---|
| `sk-{a}-sk-{a}` | no hits | **panic**: "byte range starts at 103 but ends at 52" |
| `glpat-{a}-glpat-{a}` | no hits | **panic** |
| `github_pat_ghp_{a}{a}` | redacted as `github_token` | **panic** (regression) |
| `xoxb-{a}-xoxp-{a}` | panic | panic (already broken at base) |

- **Who is hurt:**
  - Stdio MCP catches the panic per line (`remind_me_mcp/src/lib.rs:3632`), so the agent's write simply fails.
  - The folder watcher thread (`watcher.rs:788-810`) has no `catch_unwind`. One transcript containing such a string stops transcript capture for every session until the process restarts.
- **Fix:** in `replace`, skip or merge any range whose start is before `at`, and keep the larger end. That fixes every rule, including the old Slack case. Alternatively, merge overlapping ranges inside `prefixed`.
- **Regression test:** `redact()` on each of the four inputs above returns a single `[REDACTED:<kind>]` and does not panic. It goes red at head.

### 2. P1: the card rule misses cards with any adjacent digit group, contrary to the release note
- **Where:** `card_numbers` and `digit_span_end` at `redact.rs:216-249`.
- **Cause:** `digit_span_end` joins every digit group separated by a single space or hyphen into one span. `is_card` only judges that whole span, so any neighbouring number pushes it past 19 digits or off the network prefix.
- **Executed at head**, each returned with no hits and the card number intact:
  - `card 4111 1111 1111 1111 12/30 cvv 123`
  - `card 4242 4242 4242 4242 123`
  - `qty 2 4111111111111111`
  - `4111-1111-1111-1111-01`
- **Who is hurt:** a card pasted with its expiry or CVV right after it (the usual way) is stored verbatim and read back into prompts. Meanwhile `RELEASE_NOTES.md` and `README.md` say card numbers "optionally grouped by spaces or hyphens" are redacted.
- **Grade:** the impact is a secret stored. I graded it P1 rather than P0 because the PR doesn't store anything that base didn't. It does make the documented guarantee false.
- **Fix:** if the joined span fails, test the sub-spans that start and end on group boundaries and are 13–19 digits long, and redact the first or longest one that passes `is_card`.
- **Regression test:** add the four inputs above to `card_numbers_with_a_network_prefix_and_luhn_are_redacted`. They go red at head.

### 3. P2: `llm_api_key` redacts ordinary kebab-case identifiers
- **Where:** `redact.rs:181-186`.
- **Executed:** `branch sk-add-redaction-rules-for-provider-keys merged` becomes `branch [REDACTED:llm_api_key] merged`. An `sk-` prefix followed by a UUID-style id is also wiped.
- **Who is hurt:** the memory permanently loses the identifier and is tagged `redacted`. An agent then reads a fact with its subject missing.
- **Mismatch:** the code comment says only short prose is left to the generic rule, but any `sk-` followed by 32 or more characters from `[a-z-]` matches.
- **Fix:** require something a real key has, such as at least one digit and one uppercase letter in the body, or reject bodies that are only lowercase letters and hyphens.
- **Regression test:** add the branch-name string to `new_shapes_leave_ordinary_text_alone`.

## Design questions
- Memories already stored with these shapes are not re-scrubbed; the change only applies from now on. Should there be a backfill or a `doctor` check? That is the owner's call.

## Optional improvements
- `pypi_tokens` misses test.pypi.org tokens (`pypi-AgENdGVzdC5weXBpLm9yZw…`; executed, no hit), even though the release note says "PyPI tokens".
- `redact.rs:3` still says memories are "synced to peers". ADR-0032 removed sync; this line predates the PR.

## Failure classes ruled out
- **Char boundaries:** every new range starts at an ASCII anchor or digit, so slicing stays on character boundaries.
- **Rule order:** `url_credentials` runs before the token rules and `secret` runs last, so earlier redactions stop later rules from matching inside them.
- **Other classes:** no storage, serialized form, HTTP framing, concurrency, retrieval or tool surface is touched.

## Tests
- `provider_tokens_are_redacted` and `card_numbers_with_a_network_prefix_and_luhn_are_redacted` fail at base, so they do guard the change.
- `connection_strings_lose_their_password` and `new_shapes_leave_ordinary_text_alone` pass at base. That is expected: they pin existing behaviour and the absence of false positives.
- Missing: tests for overlapping matches (finding 1) and for cards next to other numbers (finding 2).

## Checks run
- `cargo fmt --all -- --check`: passed.
- `cargo clippy --locked -p remind_me_core --all-targets -- -D warnings`: passed.
- `cargo test --locked -p remind_me_core`: 527 passed, 1 failed. The failure is `dbs_import::tests::a_dbs_page_imports_and_a_rerun_updates_what_changed`, which hit "Read-only file system" writing under `$HOME`. That is the sandbox, not the PR.
- `cargo test` filtered to `redact` across `remind_me_mcp`, `remind_me_api`, `rusty-remind-me` and `remind_me_remote`: no matching tests, nothing failed.
- Probes in `$TMPDIR/probe` (a standalone crate built from the head and base `redact.rs`, plus head's tests run against the base code): the results are in the findings above.

## Validation gaps
- I did not run clippy or the full test suites for the other four packages. The diff only touches `remind_me_core`, but a full five-package run should still be done on a host with a writable `$HOME`.

## Verdict
**Changes required.**
