<!-- remind-me/346-r1 run 4, variant baseline, prompt 099603bfba71f9541f32f14a47399c92e32a6564, model claude-opus-5-5, 2.1.358 (Claude Code); 1972 s, 2310782 tokens, $1.71 -->

# Review of Rusty-Mill/rusty-remind-me PR 346: an OpenAI-compatible `/v1/embeddings` backend

**Verdict: changes required.** I found one P1 and five P2 defects. Two of them I reproduced: the silent reordering and the false release note.

- **Base:** `d5528b1347054f348b3dac96f54619e603f4594c`
- **Reviewed head:** `8c7e55a64821d8f411b8578d76dfa81c4b43b3b8`. The fetched `pull/346/head` matches it, and it is one commit, 8c7e55a64, on top of the base.
- **Files changed:** `crates/remind_me_core/src/embedder.rs`, the new `crates/remind_me_core/tests/openai_embedder_test.rs`, `README.md` and `RELEASE_NOTES.md`.

**What I checked against:**
- **ADRs:** ADR‑0034 to 0044 are not in this tree; `docs/adr/` stops at 0031. So I used ADR‑0002, which governs embedding identity and the rule that a model change clears stored vectors.
- **Storage:** this tree still uses the engine store (`db/engine/`) and still has `remind_me_hub`, so I reviewed against what the repo actually contains.
- **Repo `CLAUDE.md`:** it covers only commit signing, which doesn't apply to a read-only review.

## What the change touches, and what must hold

| Item | What must hold |
|---|---|
| `OpenAiEmbedder::embed_batch` | Vector *i* belongs to input *i*. A malformed reply is an error, never a stored vector (release note line 8; trait contract at embedder.rs:153-156). |
| `checked_vector` (shared with Ollama) | A vector is stored only if it is what the model returned: right length, every component numeric. |
| `ROLE_PREFIXES` with the new `qwen3-embed` entry (shared by all three backends) | Queries and passages use the same prefix convention as the vectors already stored. Any change that users see is announced. |
| `EmbeddingIdentity` written to `embedding_meta` | The stored identity names the embedder that wrote the vectors. ADR‑0002 line 216 defines it as the (backend, model, dim) triple. |
| `resolve_embedder` / `config_fingerprint` | Every variable the resolver reads is part of the cache key (embedder.rs:820-822). |
| `embedding_status` | The reason given is the real reason. |
| `post_json` (moved, not rewritten) | A short or garbled response is an error, not a short success. |

## Blocking findings

### 1. P1: a malformed `index` is ignored, so vectors are silently stored against the wrong memories
- **Where:** `crates/remind_me_core/src/embedder.rs:480-483`
- **Trigger:** a server sends `index` as something other than a JSON unsigned integer, for example `"1"`, `1.0` or `-1`.
- **Cause:** `entry.get("index").and_then(as_u64).map_or(position, …)` treats an index that is present but malformed the same as a missing one, and falls back to arrival order.
- **Scenario (*executed*, probe `probe_string_index_reorders_silently` in a scratch copy):**
  - Inputs were `["first","second"]`. The response was `{"data":[{"index":"1","embedding":[0,1]},{"index":"0","embedding":[1,0]}]}`.
  - The result was `Ok([[0.0,1.0],[1.0,0.0]])`. The server said `first` → `[1,0]`; the call returned the vectors swapped, with no error.
  - Through `embed_and_store`, each memory in the batch gets a sibling's vector. Semantic search then returns memory B for a query about A. `embedding_meta` looks current, so no reconcile clears it until someone reindexes by hand.
- **Who is hurt:** every agent reading search results.
- **Also false:** release note line 8, "Response entries are placed by their `index` … a bad index is an error". (A negative index only got caught in my probe because it then collided with another entry.)
- **Fix:** if `index` is present it must be a `u64` below `batch.len()`, otherwise error. Fall back to position only when *no* entry has an `index`, or refuse a missing index outright.
- **Regression test:** add `"1"`, `1.0` and `-1` cases to `a_repeated_or_out_of_range_index_is_an_error` in `openai_embedder_test.rs`. It passes on the head today, so it goes red without the fix.

### 2. P2: a non-numeric component becomes 0.0 and the vector is stored
- **Where:** `embedder.rs:376`, in `checked_vector`, now shared by both HTTP backends.
- **Cause:** `v.as_f64().unwrap_or(0.0)`.
- **Scenario (*executed*, `probe_null_component_becomes_zero`):** the embedding `[null, 1.0]` returns `Ok([[0.0, 1.0]])`.
  - Servers that serialise a NaN or Inf write it as `null`. An all-null reply becomes a zero vector: the memory can never be found semantically, and nothing reports it.
  - This was already true of the Ollama path. This PR moves it into the shared helper and extends it to the new backend.
- **Fix:** an element that is not a finite number is an `EmbedError`.
- **Regression test:** a `null` and a `"x"` component each produce an error, in both `openai_embedder_test.rs` and `ollama_embedder_test.rs`.

### 3. P2: the release note says Ollama requests are unchanged; the qwen3 query prefix changes them
- **Where:** `RELEASE_NOTES.md:11` and `embedder.rs:113-119`.
- **What changed:** the new `qwen3-embed` row in `ROLE_PREFIXES` applies to every backend: Ollama through `with_prefix`, and ONNX at embedder.rs:573.
- **Scenario (*executed*, `probe_ollama_qwen3_query_request`):** `OllamaEmbedder::new("qwen3-embedding:0.6b", …)` with a query sent `"Instruct: Given a search query, retrieve relevant passages that answer the query\nQuery:quokkas"`. At the base this row does not exist (*source-traced* from the diff), so the query went out bare.
  - Existing Ollama and ONNX qwen3 stores get new query vectors with no identity change.
  - Passages stay bare, so the stored vectors are still consistent. But this is a retrieval change that users will see, the notes don't mention it, and line 11 says the opposite.
- **Fix:** add a "Changed" entry naming the qwen3 query instruction and saying it applies to Ollama and ONNX too, and correct line 11.
- **Regression test:** a `prefix_for("qwen3-embedding:0.6b", Query/Passage)` case in the unit tests at embedder.rs:1039-1060.

### 4. P2: the status gives the wrong reason when `REMIND_ME_OPENAI_EMBED_MODEL` is unset
- **Where:** `embedder.rs:950-955`, and the `openai` arm at 864-869, which resolves even with an empty model.
- **Scenario (*executed*, `probe_status_for_missing_model…`):** with `BACKEND=openai` and no model, `embedding_status()` returns "configured but not answering (unreachable daemon, or an unconfigured/unloadable ONNX model)".
  - The real cause is already in the `EmbedError` ("set REMIND_ME_OPENAI_EMBED_MODEL"), but `available_embedder` discards it with `.is_ok()`.
  - The PR's own docs call the model "Required", yet a person reading `remind_me_server_status` is sent to debug the network.
- **Fix:** report the missing model in the reason. Either check it before the probe or carry the probe's error into the status.
- **Regression test:** an env-locked test, `embedding_status` with `openai` and no model, where the reason names `REMIND_ME_OPENAI_EMBED_MODEL`.

### 5. P2 (coverage): the `openai` arm of `resolve_embedder` and the new fingerprint keys have no test
- **Where:** `embedder.rs:829-830` and `864-869`.
- **Evidence:** a grep finds `REMIND_ME_OPENAI*` and `OPENAI_EMBED_URL_ENV` only in `embedder.rs`, and `"openai"` only in the hand-built identity test.
- **The gap:**
  - If the two new entries were dropped from `config_fingerprint`, every test would still pass. That is the exact bug the comment at 820-822 warns about.
  - The same goes for a typo in the env names, or a wrong backend string reaching `embedding_meta`.
  - All ten new tests fail at the base only because `OpenAiEmbedder` doesn't exist there; none of them guards the wiring.
- **Where the tests belong:**
  - `embedder_availability_cache_test.rs`, under its env lock: changing `REMIND_ME_OPENAI_EMBED_URL` invalidates a cached failure.
  - `open_reconcile_test.rs`: reopening with a changed `REMIND_ME_OPENAI_EMBED_MODEL` clears vectors, and the stored backend is `openai`.

### 6. P2 (docs): backend lists that are now incomplete
These were left stale while the sibling strings were updated:
- `README.md:18`: "Optional vector search (Ollama or an in-process ONNX bi-encoder)".
- `embedder.rs:65`: "(Ollama or ONNX)".
- `status.rs:162`: "set REMIND_ME_EMBEDDING_BACKEND=ollama". The PR rewrote the matching string at embedder.rs:942 but not this one.

**Fix:** list all three backends.

## Design questions (settled by ADR, but they hurt a real client)
- **The endpoint is not part of embedding identity.** ADR‑0002 line 216 settles identity as (backend, model, dim). For this backend, `model` is a llama-swap routing alias, not a canonical model name.
  - Example: switch `REMIND_ME_OPENAI_EMBED_URL` from server A (alias `embed` → bge‑m3, 1024 dims) to server B (alias `embed` → Qwen3‑Embedding, 1024 dims). The identity stays `("openai","embed",1024)`, so `reconcile_embedding_meta` (vectors.rs:548-557) clears nothing.
  - Queries from B are then scored against vectors from A, silently.
  - For the owner: should the normalised URL be folded into the `openai` identity, through an ADR‑0002 addendum or the new ADR this backend lacks?
- **An empty model still resolves to `Some`.** The open-time reconcile (db/mod.rs:315-317) then records a mismatch and clears every stored vector. Flipping back to Ollama afterwards needs a full reindex. This matches ADR‑0002's clear-on-mismatch, as an Ollama wrong-model typo would, but an embedder known to be unusable could be treated as "not configured" instead.
- **No ADR.** The brief cites ADR‑0034 for this backend, but it does not exist in the tree.

## Optional improvements
- Send `encoding_format: "float"` explicitly.
- Include the port in the `Host` header (RFC 9110 §7.2). This lives in the shared `post_json`, so it predates this PR.
- Check `Content-Length` against the bytes actually read, instead of relying on the JSON parse to catch truncation.

## Things I tried that turned out fine
- **Truncation (*executed*):** a body cut mid-JSON, a header block with no body, and a chunked response all return `Err`. Chunked replies are unsupported, but they fail loudly rather than succeeding short.
- **Error object with a 200 status:** `{"error":…}` returned with 200 is refused by the count check.
- **Ollama error messages:** unchanged, compared text for text.
- **Not touched by the diff:**
  - concurrency and locks;
  - stored or serialised fields (the identity is a string in `embedding_meta`, copied as-is);
  - time handling;
  - tool schemas;
  - caller identity;
  - secrets (there is no API key, and the URL error text matches what the Ollama path already prints).

## Checks run
| Check | Result |
|---|---|
| `cargo fmt --all -- --check` | Pass |
| `cargo clippy --locked --offline -p remind_me_core -p remind_me_mcp -p remind_me_api -p rusty-remind-me -p remind_me_remote --all-targets -- -D warnings` | Pass. I set `CARGO_TARGET_DIR` under `$TMPDIR` because the default target directory is read-only. |
| `cargo test --locked --offline --no-fail-fast`, same five packages | 2366 passed, 3 failed. All 3 are in `peer_discovery_test` and fail with `UnixListener::bind` → `PermissionDenied`, a sandbox limit; that file is not in the diff. `openai_embedder_test` (10), `ollama_embedder_test` (7), `embedder_availability_cache_test` (2), `open_reconcile_test` (8) and `status_test` (11) all pass. |
| First run of the same tests | `remind_me_api/tests/import_export_test.rs` failed because the sandbox forbids writing to `$HOME`. It passed (14/14) when rerun with `HOME` pointed at a scratch directory. |
| Probes | 8 probe tests in a scratch copy at the head; results are quoted in the findings above. |

## Validation gaps
- **Real servers:** I had no live llama-server, llama-swap, vLLM or LM Studio to test against. Still unsettled:
  - whether any of them replies with chunked encoding;
  - how `index` is typed in their replies;
  - whether a batch of 32 × 1600 characters fits under llama.cpp's batch limit.

  A smoke run of `remind_me_reindex` against each of them would settle these.
- **ONNX:** I didn't build the `local-embed` feature, so the qwen3 prefix on the ONNX path is source-traced only.
- **Unix sockets:** the three `peer_discovery_test` cases need a run where binding a Unix socket is allowed.

**Verdict: changes required.**
