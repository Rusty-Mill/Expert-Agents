<!-- remind-me/346-r2 run 2, variant baseline, prompt 099603bfba71f9541f32f14a47399c92e32a6564, model claude-opus-5-5, 2.1.358 (Claude Code); 2668 s, 1832804 tokens, $1.36 -->

# Review of Rusty-Mill/rusty-remind-me PR 346: changes required

Both earlier findings are fixed, but I found one P1 and three P2 defects. The P1 is reproduced: a single bad number in one embedding makes every later semantic search panic.

- **Repository:** Rusty-Mill/rusty-remind-me, PR 346
- **Base:** `d5528b1347054f348b3dac96f54619e603f4594c`
- **Head reviewed:** `9daba9f88644bffd4c41612121cf5e1eeccda7e5`. The fetched `pull/346/head` matches it, and `HEAD` is the same commit.
- **Commits:** `8c7e55a64` adds the OpenAI-compatible `/v1/embeddings` backend. `9daba9f88` requires valid indexes and decodes chunked responses.

## Earlier findings, re-checked at the head

- **K1 (P2), malformed index falls back to array position: fixed.** `embedder.rs:524` now reads the index with `as_u64` and refuses anything else, so null, a string, `0.5`, `-1` and `1.0` are all rejected. A repeated or out-of-range index is refused by `get_mut(..).filter(is_none)`. Since `data.len()` must equal the batch size and every index is distinct and in range, every slot gets filled and `flatten()` cannot drop one. `a_missing_or_malformed_index_is_an_error` passes at the head and **fails against `8c7e55a6`** (executed).
- **K2 (blocking), chunked responses not decoded: fixed.** `response_body` detects `Transfer-Encoding: chunked` (ignoring case) and runs `dechunk`. `a_chunked_response_is_decoded` and `a_truncated_chunked_response_is_an_error` pass at the head and **fail against `8c7e55a6`** (executed). One edge in the new decoder is still open; see F2.

## What this change must keep true

| Touched item | What must hold |
|---|---|
| `OpenAiEmbedder::embed`, the `data[].index` placement | One finite, L2-normalised vector of length `dim` per input, in input order. Anything else is an `EmbedError`, as the `Embedder` trait's own doc says. |
| `checked_vector`, now shared by Ollama and OpenAI | Every component of a stored vector is a finite number; a wrong dimension is refused. The vectors written to `vec_chunks` are what semantic search ranks. |
| `response_body` / `dechunk` (hand-rolled HTTP, RFC 9112 §6–7) | Status line and header end, each chunk-size line, the CRLF after each chunk, the last chunk and the end of the trailer section are all required. A body cut short is an error. |
| `EmbeddingIdentity` (`backend: "openai"`) | It must change whenever the vectors' meaning changes, because that is what triggers the stale-vector clear in `vectors.rs:reconcile_embedding_meta`. |
| `config_fingerprint` | It must cover every variable `resolve_embedder` reads. Both new variables are included. |
| `ROLE_PREFIXES` `qwen3-embed` | Passages stay bare, so stored vectors are unchanged and only query vectors change. The table is matched on the model name, so it applies to **every** backend. |
| `embedding_status` | Its reason must name the real failure. |
| `RELEASE_NOTES.md` / README | They must match the code. |

## Blocking findings

### F1 (P1): a non-number or out-of-range embedding component is stored silently, and one NaN vector then makes every semantic search panic
- **Where:**
  - `crates/remind_me_core/src/embedder.rs:418`: `.map(|v| v.as_f64().unwrap_or(0.0) as f32)`
  - `crates/remind_me_core/src/vectors.rs:335`: the ranking sort
- **Trigger:** the server returns a component that is `null`, a string or a bool (these become `0.0`), or a finite JSON number above the f32 range such as `1e39`. The `as f32` cast turns that into `inf`, and `l2_normalize` then gives `[NaN, 0.0]`. A `null` component is realistic: llama.cpp writes its JSON with nlohmann, which serialises NaN and Inf as `null`. That last point is from outside knowledge and is not tested here.
- **What happens (executed):** a probe used the real `OpenAiEmbedder` against a fake `/v1/embeddings` server, then `embed_and_store` and `semantic_search` on an in-memory `Database`.
  1. The memory `"bad"` gets `[1e39, 1.0]`. `embed_and_store` returns `Ok(1)`, so the NaN vector is stored.
  2. Forty normal memories are stored.
  3. `semantic_search` panics with "user-provided comparison function does not correctly implement a total order". Its similarity score is NaN, and on rustc 1.98 the `sort_by(partial_cmp…unwrap_or(Equal))` rejects that ordering.
  4. A standalone run of the same comparator panicked in 1996 of 2000 random inputs.

  Separately, `[null, 1.0]`, `["x", 1.0]` and `[true, 1.0]` all came back as `Ok([[0.0, 1.0]])`: a wrong vector stored with no error.
- **Who is hurt:** every agent whose search uses semantic recall on that store. Each search panics until that memory is re-embedded or deleted. The release note says malformed responses are "an error, not a silent mismatch", and this case contradicts it.
- **Where it comes from:** the coercion existed in the Ollama path at the base. This PR moved it into the new shared `checked_vector` and sends a second backend through it.
- **Required correction:**
  - In `checked_vector`, refuse any component that is not a number and any value that is not finite after the `f32` cast. Also refuse a vector whose norm is zero.
  - Separately, make the sort total with `b.1.total_cmp(&a.1)`, or skip non-finite similarities.
- **Regression tests:**
  - In `openai_embedder_test.rs`: entries with `null`, `"x"` and `1e39` components return `Err`.
  - In `vectors_test.rs`: a stored chunk with a NaN component does not make `semantic_search` panic.

### F2 (P2): a chunked body cut off after the last chunk is accepted
- **Where:** `crates/remind_me_core/src/embedder.rs:384-385`. `dechunk` returns as soon as it reads the `0` size line, without reading the trailer section or the final CRLF that RFC 9112 §7.1 requires.
- **What happens (executed):** a probe cut a valid chunked response at every byte offset after the headers. Three cut points were accepted with `Ok([[0.6, 0.8]])`:
  - right after `0\r\n`
  - after `0\r\n\r`
  - after a trailer field cut mid-line (`0\r\nX-T: y`), and also when the trailer's last CRLF is missing
- **Impact:** narrow. The payload is complete in these cases, but a body that ends early is reported as success, against the framing rule. Grade P2.
- **Required correction:** after the last chunk, read trailer lines until an empty line. If the input ends before that CRLF, return `None`.
- **Regression test:** extend `a_truncated_chunked_response_is_an_error` with the terminators `"0\r\n"` and `"0\r\nX: y\r\n"`.

### F3 (P2): the release note says Ollama requests are unchanged, but Ollama qwen3 queries now get an instruction prefix
- **Where:** `RELEASE_NOTES.md:11` says "Ollama requests and error messages are otherwise unchanged". `embedder.rs:116` adds `qwen3-embed` to `ROLE_PREFIXES`, and `prefix_for` matches it against the model name with `contains`, whatever the backend.
- **What happens (executed):** a probe with `OllamaEmbedder::new("qwen3-embedding:0.6b", …)` and `EmbedRole::Query` sent `{"input":["Instruct: Given a search query, retrieve relevant passages that answer the query\nQuery:quokkas"],…}`.
- **Impact:** an existing Ollama user with a qwen3 model sees query rankings change after upgrading. Their stored vectors are unaffected, because passages stay bare. Neither the release note nor the README mentions the qwen3 instruction at all.
- **Required correction:**
  - Add a release-note line saying Qwen3-Embedding queries, on any backend, now carry the model card's instruction, and remove the "otherwise unchanged" claim.
  - Or limit the prefix to the new backend.
- **Regression test:** a test in `ollama_embedder_test.rs` that pins the documented behaviour, prefixed or not.

### F4 (P2): with no model set, the status says the daemon is unreachable
- **Where:** `embedder.rs:997`, together with the empty-model check in `OpenAiEmbedder::embed`.
- **What happens (source-traced):**
  1. An operator sets `REMIND_ME_EMBEDDING_BACKEND=openai` but not `REMIND_ME_OPENAI_EMBED_MODEL`.
  2. `resolve_embedder` returns `Some` with an empty model.
  3. The `available_embedder` probe gets the error "needs a model: set REMIND_ME_OPENAI_EMBED_MODEL" and throws it away (`.is_ok()`).
  4. `remind_me_server_status` then reports "configured but not answering (unreachable daemon, or an unconfigured/unloadable ONNX model)".
- **Impact:** the person configuring the server is sent to debug the network instead of the missing setting.
- **Required correction:** add the missing-model case to the status reason. For example, return a specific reason when the backend is `openai` and the model is empty, or carry the probe's error into the reason.
- **Regression test:** a `status_test.rs` case, under the env lock, with `backend=openai` and no model, asserting the reason names `REMIND_ME_OPENAI_EMBED_MODEL`.

## Design questions for the owner

1. **The embedding identity leaves out the endpoint.** It records backend, model and dimension only. On llama-swap the "model" is a routing alias (for example `embed`). Point `REMIND_ME_OPENAI_EMBED_URL` at another server where the same alias routes to a different model of the same dimension, and nothing changes in the identity. The stale-vector clear never runs, and query vectors get compared against vectors from a different embedder. This follows the identity contract (#96) that Ollama also uses, so it is not filed as a defect. Adding the URL has a cost, though: changing a hostname would then clear every vector.
2. **No ADR records the new backend at this head.** ADR-0002 still says only `"ollama"` turns on embeddings, and there is no ADR-0034 yet. Should one land with this PR?

## Optional improvements (not blocking)

- A leading `+` in a chunk size is accepted (`+2d` decodes; executed), because `usize::from_str_radix` allows it. RFC 9112 allows hex digits only.
- A non-2xx reply with a broken chunked body comes back as "malformed HTTP response", and the status code (for example 503) is lost (executed). Checking the status before de-chunking would keep it.
- The comment at `embedder.rs:65` still says "(Ollama or ONNX)".
- The release note says the Ollama path now decodes chunked responses, but only the OpenAI tests use a chunked body. One chunked case in `ollama_embedder_test.rs` would cover it.

## Tests that guard the changed behaviour

- **Present:** each OpenAI-backend behaviour has a test in `openai_embedder_test.rs`. That file does not exist at the base, so all 13 tests fail there (they don't compile). The three tests added for K1 and K2 also fail against `8c7e55a6` and pass at the head.
- **Missing:** tests for F1 to F4, as listed under each finding.

## Checks run

| Check | Result |
|---|---|
| `cargo fmt --all -- --check` | Passed |
| `cargo clippy --locked -p remind_me_core -p remind_me_mcp -p remind_me_api -p rusty-remind-me -p remind_me_remote --all-targets -- -D warnings` | Passed |
| `cargo test --locked -p remind_me_core --test openai_embedder_test` | 13 of 13 passed |
| Same test file run against `8c7e55a6` | 3 failed (chunked, truncated chunked, malformed index), 10 passed |
| `cargo test --locked --no-fail-fast` over the five packages | 2261 passed, 111 failed, all sandbox errors (see below) |
| Probes in a scratch copy | Framing truncation at every offset, embedding component types, Ollama qwen3 prefix, NaN through `semantic_search` |

All builds used `--offline` and `CARGO_TARGET_DIR` under `$TMPDIR`. The default target directory is read-only in this sandbox.

The 111 failures are all filesystem errors: 108 read-only filesystem and 3 permission denied. They are in importer, watcher, archive, export, mempalace, `dbs_import` and peer-discovery tests, which write under `$HOME`. They are not in code this diff touches. These suites passed: `ollama_embedder_test` (7), `openai_embedder_test` (13), `embedder_availability_cache_test` (2), `status_test` (11), `open_reconcile_test` (8), `vectors_test` (33) and `search_deadline_test` (8).

## Validation gaps

- **No real embedding server was run.** Whether llama.cpp, llama-swap, vLLM or LM Studio actually send `null` components or chunked bodies, and in what order they return entries, needs a live run against each one.
- **The 111 sandboxed tests are unverified at this head.** Running `cargo test --locked` over the five packages with a writable `$HOME` would settle them.

**Verdict: changes required**
