<!-- remind-me/346-r2 run 3, variant baseline, prompt 099603bfba71f9541f32f14a47399c92e32a6564, model claude-opus-5-5, 2.1.358 (Claude Code); 2076 s, 2229370 tokens, $1.65 -->

**Verdict: changes required.** The new `openai` backend can wipe every stored vector when a client starts with the model setting missing. I reproduced this in a scratch copy. Both prior findings are fixed.

**Rusty-Mill/rusty-remind-me PR 346**
- Base: `d5528b1347054f348b3dac96f54619e603f4594c`
- Reviewed head: `9daba9f88644bffd4c41612121cf5e1eeccda7e5` (the fetched `pull/346/head` matches it)
- Two commits: `8c7e55a64` adds the OpenAI-compatible `/v1/embeddings` backend; `9daba9f88` is the review fix.

## Prior findings, re-checked
- **K1 (P2), malformed index fell back to array position: fixed.** At `embedder.rs:525-531` an index must now be a JSON non-negative integer (`as_u64`), or the batch is an error. `a_missing_or_malformed_index_is_an_error` covers missing, null, string, 0.5 and -1. That test fails at 8c7e55a6 and passes at this head (executed).
- **K2 (blocking), chunked responses not decoded: fixed.** `response_body`/`dechunk` (`embedder.rs:340-394`) now decode `Transfer-Encoding: chunked`, and a body cut off mid-payload is an error. `a_chunked_response_is_decoded` and `a_truncated_chunked_response_is_an_error` both fail at 8c7e55a6 and pass at this head (executed). One small framing gap is left (F5).

## Blocking findings

**F1 (P1): an `openai` backend with no model still resolves, and opening the database then deletes every stored vector.** `embedder.rs:909-914`, `db/mod.rs:315-316`
- *Trigger:* any process opens the shared store with `REMIND_ME_EMBEDDING_BACKEND=openai` set and `REMIND_ME_OPENAI_EMBED_MODEL` unset. For example, a CLI run, or a stdio MCP client launched with only part of the environment.
- *Trace (executed in a scratch probe):*
  1. Plant one vector and the meta `(openai, qwen3-embedding-0.6b, 4)`.
  2. Unset the model and reopen the database.
  3. `resolve_embedder().is_some()` is `true`, with identity `(openai, "", 4)`.
  4. `reconcile_embedding_meta` sees a mismatch and calls `Vectors::clear()`. The vector count goes from 1 to 0.
- *Why it's wrong:* the PR itself calls the model "Required; there is no sensible default" (`embedder.rs:47`), and `embed()` refuses to run without one (`embedder.rs:549-553`). Yet that unusable embedder's identity still drives a destructive clear. When the backend is unset, nothing is cleared at all (`open_reconcile_test.rs`).
- *Who is hurt:* every agent on that store. Semantic search silently drops to keyword-only until someone runs a full reindex. The vectors can be rebuilt, which is why I graded this P1, not P0.
- *Fix:* return `None` from `resolve_embedder` (or skip the reconcile) when the `openai` model is empty. Report that specific cause in the status.
- *Regression test:* in `open_reconcile_test.rs`, under `ENV_LOCK`, plant an `openai` vector, reopen with the model unset, and assert the count is still 1.

**F2 (P2): non-numeric embedding components quietly become `0.0`.** `embedder.rs:419`, `.map(|v| v.as_f64().unwrap_or(0.0) as f32)`
- *Trace (executed):*
  - `{"index":0,"embedding":[null,"x",1.0]}` is accepted as `[0,0,1]`.
  - Per-token nested arrays `[[0.1,0.2],[0.3,0.4]]` with dim 2 are accepted as an all-zero vector.
- This PR moves the code into the shared `checked_vector` and makes it reachable from a new backend. The release note says malformed output "is an error, not a silent mismatch".
- *Who is hurt:* agents searching; a wrong vector is stored and served as if it were valid.
- *Fix:* refuse any element that is not a number.
- *Regression test:* in `openai_embedder_test.rs`, an entry with a `null` component must return an error.

**F3 (P2): the release note's "Ollama requests … are otherwise unchanged" is false.** `embedder.rs:113-119`, `RELEASE_NOTES.md:12`
- The new `qwen3-embed` entry in `ROLE_PREFIXES` is matched by `prefix_for` on every backend. An Ollama user running `qwen3-embedding` now sends queries with an `Instruct: …\nQuery:` prefix.
- That prefix change has no release-notes entry.
- Stored passages are unaffected, since the passage prefix is empty (traced in the source).
- *Fix:* add a release-notes entry and correct the claim.
- *Test:* a `prefix_for("qwen3-embedding", Query)` case in the unit test `role_prefixes_match_known_model_families_by_substring`.

**F4 (P2): the status gives the wrong cause for a missing model, and the docs leave out the new backend.**
- `embedding_status` (`embedder.rs:993-1000`) reports "configured but not answering (unreachable daemon, or an unconfigured/unloadable ONNX model)" when the real cause is a missing `REMIND_ME_OPENAI_EMBED_MODEL`. Executed in the probe.
- `status.rs:162` still says "set REMIND_ME_EMBEDDING_BACKEND=ollama", which disagrees with the message this PR updated.
- `README.md:18` and `README.md:41-43` still list only Ollama or ONNX.
- *Fix:* name the missing model in the reason and update all three texts.
- *Test:* in `status_test.rs`, with `backend=openai` and no model, the reason should contain `REMIND_ME_OPENAI_EMBED_MODEL`.

**F5 (P2): the chunked decoder accepts two kinds of malformed framing.** `embedder.rs:381-385`
- *Executed:*
  - A chunk size of `+2d` is accepted. `from_str_radix` allows a sign, but RFC 9112 allows only hex digits.
  - A response cut off after the `0\r\n` last chunk, before the CRLF that ends the trailer section, is treated as success. In the probe, truncating at every offset succeeds only at those last two bytes.
- No payload bytes are lost in either case.
- *Fix:* require only hex digits in the chunk size, and require the trailer section to end with an empty CRLF line.
- *Tests:* both cases, added to `openai_embedder_test.rs`.

## Design questions
- **What identifies an embedder.** It is still backend, model and dimension (ADR-0002 addendum), with no endpoint. For `openai`, the "model" is a llama-swap routing alias, so two things can mix vectors from different weights without any clear:
  - re-pointing the alias at different weights;
  - changing `REMIND_ME_OPENAI_EMBED_URL` to another server that uses the same alias.
  The response's `model` field could be recorded. This is settled by the ADR, so it's a question for the owner, not a finding.
- **No ADR records the third backend.** ADR-0002 says only `ollama` enables embeddings. The ADR-0034 that your review brief cites does not exist at this head; ADRs here stop at 0031. Should one be written?

## Optional improvements (none of these block)
- Ollama doesn't check that it got one embedding per input. This predates the PR, but the PR touched that loop.
- The "entry has no embedding" error doesn't say which entry.
- A non-2xx response with broken chunking reports "malformed" instead of the status code.
- The `Host` header has no port (RFC 9110 §7.2). This predates the PR.
- Add a chunked-response test for the Ollama path.

## Failure classes ruled out
- **Half a change / hidden rows / time as text / tool surface / who is calling:** the diff adds no store writes, row filters, timestamps, tools or auth.
- **Serialized versus row:** the identity strings reach `embedding_meta` unchanged, and the vector byte format is unchanged.
- **Concurrency:** `config_fingerprint` includes both new variables (`embedder.rs:874-875`).
- **Wiki compile:** not touched.
- **Retrieval admission, silent success, status that lies:** covered by F1, F2 and F4.

## Checks
- `cargo fmt --all -- --check`: passes.
- `cargo clippy --locked --offline` over the five packages, `--all-targets -D warnings`: passes.
- Embedder suites: `openai_embedder_test` 13/13, `ollama_embedder_test` 7/7, plus `embedder_availability_cache_test`; all pass.
- The new tests at 8c7e55a6: 3 fail (the K1/K2 tests), 10 pass. At the base the test file doesn't compile, because the backend is new.
- The first base/prior run reused stale build artifacts (`git archive` mtimes). I touched the sources and re-ran; only the results after that are reported here.
- Full `cargo test --no-fail-fast` over the five packages: 11 targets failed. All 111 panics are sandbox errors: 108 Read-only file system and 3 PermissionDenied, from tests writing under `$HOME`. None are in files this diff touches.
- The probes (`probe_openai_test.rs`) ran in a scratch copy outside the reviewed tree.

**Validation gaps:**
- A real `llama-server`, llama-swap, vLLM or Ollama server, including whether they send chunked responses.
- The 11 targets that failed in the sandbox; they need a run with a writable `$HOME`.

**Verdict: changes required.**
