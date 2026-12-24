<!-- remind-me/346-r1 run 2, variant baseline, prompt 099603bfba71f9541f32f14a47399c92e32a6564, model claude-opus-5-5, 2.1.358 (Claude Code); 2292 s, 2152493 tokens, $1.43 -->

# Review of PR 346, Rusty-Mill/rusty-remind-me: OpenAI-compatible `/v1/embeddings` backend

**Verdict: changes required.** There are five blocking findings, all P2 (narrower defects). Four were confirmed by running probes and one comes from reading the code.

- **Base:** `d5528b1347054f348b3dac96f54619e603f4594c`
- **Reviewed head:** `8c7e55a64821d8f411b8578d76dfa81c4b43b3b8`. I fetched `pull/346/head` and `FETCH_HEAD` matches it. There is one commit, `8c7e55a64 embedder: OpenAI-compatible /v1/embeddings backend`.
- **Touched:** `embedder.rs` (the shared HTTP helper, a new `OpenAiEmbedder`, a Qwen3 entry in the prompt-prefix table, the resolver, the availability-cache key, the status text), a new test file, README and RELEASE_NOTES.

## What must hold, and whether it does

- **Stale vectors are cleared when the embedder changes.** The store records backend, model and dimension (ADR-0002 addendum) and clears vectors on open when they change (`db/mod.rs:315`). The new backend reports itself as `openai` (`embedder.rs:520`), so moving between backends clears the vectors correctly. Its weak spot is a design question (D1).
- **Stored passage vectors stay valid.** The new Qwen3 entry only adds a prefix to queries; passages are still sent bare. Existing passage vectors are not invalidated and no reindex is needed.
- **The availability cache notices config changes.** Both new environment variables were added to its key (`embedder.rs:829-830`), which is correct. Nothing tests it (F5).
- **Security.** No API key is read, stored or sent, and the URL is `http://` only. There is nothing new here.
- **Out of scope by construction.** This diff touches no stored record format, outbox, export, backup, restore, tool schema or caller identity.

## Blocking findings

### F1 (P2): the shared HTTP client accepts a response body that ends early
- **Where:** `embedder.rs:331-341` (`post_json`).
- **Trigger:** a server that sends less body than it announced, or that uses chunked encoding.
- **Executed:** I served `Content-Length` 50 bytes longer than the body and closed the connection. `embed` returned `Ok([[0.6, 0.8]])` instead of an error.
- **Executed:** a chunked response (`Transfer-Encoding: chunked`) fails with "response was not JSON: trailing characters". Any server that chunks its reply makes the new backend permanently unavailable.
- **Cause:** `read_to_end` and a split on the first blank line ignore `Content-Length` and `Transfer-Encoding`. RFC 9112 §6.3 requires the body length to be honoured and a short body to be an error, and an HTTP/1.1 client must accept chunked replies.
- This bug already existed on the Ollama path. The PR moves this exact function into shared code and points it at a new set of servers (llama-swap and vLLM), so it is now reachable there too.
- **Fix:** parse the headers, then either read exactly `Content-Length` bytes (an early EOF is an error), or decode chunked bodies, checking every chunk-size line, the CRLF after each chunk, the last chunk and the trailer section.
- **Regression tests** in `openai_embedder_test.rs`: a short body must be an error, and a valid chunked body must decode to the right vectors.

### F2 (P2): malformed entries are accepted, despite what the release note says
- **Where:** `embedder.rs:480-483` (index) and `embedder.rs:376` (vector components).
- **Executed:** `{"data":[{"index":"1","embedding":[0,1]},{"index":"0","embedding":[1,0]}]}` returned `Ok([[0,1],[1,0]])`. A non-integer index silently falls back to arrival order, so the two vectors were swapped.
- **Executed:** `"embedding":[null,"x"]` returned `Ok([[0.0, 0.0]])`. A zero vector is stored for that chunk.
  - That memory can then never score in semantic search.
  - Because it now counts as embedded, the reindex tool ("only missing ones are generated") will not repair it.
- RELEASE_NOTES.md:8 says "a repeated index … is an error, not a silent mismatch". It does not say anything about a malformed index being treated as absent.
- **Who is hurt:** an agent whose search silently misses the memory.
- **Fix:**
  - Treat an `index` that is present but not an integer as an error.
  - In `checked_vector`, reject any component that is not a finite number instead of using `unwrap_or(0.0)`.
- **Regression tests:** both payloads above must return `Err`.

### F3 (P2): the release note says Ollama requests are unchanged, but they changed
- **Where:** `RELEASE_NOTES.md:11` and `embedder.rs:113-119`.
- **Executed:** `OllamaEmbedder::new("qwen3-embedding:0.6b", …)` now sends the query as `"Instruct: Given a search query, retrieve relevant passages that answer the query\nQuery:quokkas"`. This is because the prefix table matches model names by substring for every backend.
- **Impact:** existing Ollama users of `qwen3-embedding` get different query vectors after upgrading. Their stored passages stay valid, but their search rankings shift.
- **Gaps:**
  - No release-note entry mentions the new Qwen3 prefix.
  - Only the OpenAI path tests it.
- **Fix:**
  - Add a release-note line under "Changed" saying that Qwen3-Embedding queries on every backend now carry the model card's instruction, and drop the "unchanged" claim.
  - Add an Ollama-path test in `ollama_embedder_test.rs` asserting the prefixed query and the bare passage.

### F4 (P2): `openai` with no model configured gives a misleading status
- **Where:** `embedder.rs:504` and `embedder.rs:952`. The no-model check runs inside `embed`, while `resolve_embedder` (`:864`) still returns an embedder.
- **Executed:** with `BACKEND=openai` and no model set, `embedding_status()` reports "configured but not answering (unreachable daemon, or an unconfigured/unloadable ONNX model)". The real cause, the missing `REMIND_ME_OPENAI_EMBED_MODEL` that `embed` itself names, never reaches the operator.
- **Source-traced:** on open, the store compares its recorded embedder identity with `("openai", "", dim)` and clears every stored vector for a backend that cannot embed anything. Setting the model afterwards clears them again.
- **Fix:** make the status reason name the missing variable. Consider resolving an `openai` backend with an empty model as unconfigured, so the open-time check does not clear vectors for it.
- **Regression test:** in `status_test.rs`, under the env lock, assert that the reason contains `REMIND_ME_OPENAI_EMBED_MODEL`.

### F5 (P2): the new configuration wiring has no tests
- **Where:** `embedder.rs:829-830` (cache key) and `embedder.rs:864-869` (the resolver's `openai` branch).
- **Source-traced:** if you misspell either new variable name in `resolve_embedder`, or delete them from `config_fingerprint`, every test still passes. The new tests only call `OpenAiEmbedder::new` directly.
- **Needed tests:**
  - In `embedder_availability_cache_test.rs` (env lock): changing `REMIND_ME_OPENAI_EMBED_URL` from a dead port to a live fake server must flip availability without waiting for the cache TTL.
  - In the same file or `onnx_embedder_test.rs`: `BACKEND=openai` with the URL and model set must resolve to identity `("openai", model, dim)`.

## Design questions for the owner

- **D1: is backend + model + dimension enough to identify an embedder?** ADR-0002 settles that triple. With `openai`, though, the "model" is an alias the operator chooses on the server. Pointing the alias at a different model with the same dimension (for example Qwen3-Embedding-0.6B and bge-m3, both 1024), or switching the URL to another server, leaves the identity unchanged. Vectors from two different embedders would then be compared without warning. Should the endpoint, or the model the server reports, become part of the identity?
- **D2: does a third backend need its own ADR?** ADR-0002 describes Ollama as the only enabling backend and asks for separate ADRs for extensions. The PR adds `openai` without one.

## Optional improvements
- The `Host` header leaves out the port (RFC 9110 §7.2), and IPv6 literal URLs are rejected. Both predate this PR.
- `status.rs:162` still suggests only `REMIND_ME_EMBEDDING_BACKEND=ollama`. This also predates the PR.
- The release-note entry is dated 2026-10-29; date it at merge.

## Checks
- `cargo fmt --all -- --check`: **passed**.
- `cargo clippy --locked` over the five packages, `--all-targets -- -D warnings`: **passed**.
- `cargo test --locked -p remind_me_core` for the new `openai_embedder_test` (10/10) and the embedder, ONNX, availability-cache, status, open-reconcile, vectors and query-expansion suites: **all passed**.
- Full `cargo test --locked --no-fail-fast` over the five packages, run with `HOME` pointed at scratch space: 156 test binaries passed.
  - `peer_discovery_test` (3 tests) failed because the sandbox does not allow binding a Unix socket. That code is untouched by this PR, so this is a validation gap.
  - `remind_me_mcp --lib` had one failure, `test_server_status_reports_embeddings_active…`, which hit its 20 s deadline while the machine was heavily loaded. It passed 3 out of 3 times alone, and the full `remind_me_mcp --lib` suite then passed 105/105. I count it as a load timeout, not a regression.
  - Before I moved `HOME`, the `remind_me_api` import/export tests failed because `HOME` is read-only. That was environmental.
- The new tests guard the change: `OpenAiEmbedder` and `qwen3` do not exist at the base, so the new test file cannot compile there.
- I wrote six probes in a scratch copy outside the reviewed tree (`$TMPDIR/probe`) and ran them. They produced the F1–F4 traces.

## Validation gaps
- No real llama.cpp server, llama-swap, vLLM or LM Studio was available. Two things are unconfirmed:
  - whether any of them actually sends chunked replies (the practical reach of F1);
  - the exact response shape each one returns.
- The settling run is `REMIND_ME_EMBEDDING_BACKEND=openai` against each server, with a 33-text batch to cover the 32-text batch split.
- Retrieval quality with the Qwen3 instruction on a real model is also unchecked.

## Verdict
**Changes required.**
