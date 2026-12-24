<!-- remind-me/346-r1 run 5, variant baseline, prompt 099603bfba71f9541f32f14a47399c92e32a6564, model claude-opus-5-5, 2.1.358 (Claude Code); 1596 s, 1998725 tokens, $1.52 -->

# Review: Rusty-Mill/rusty-remind-me PR #346 — embedder: OpenAI-compatible `/v1/embeddings` backend

- **Base:** `d5528b1347054f348b3dac96f54619e603f4594c`
- **Reviewed head:** `8c7e55a64821d8f411b8578d76dfa81c4b43b3b8`. I fetched `pull/346/head` and it equals the expected head SHA.
- **Diff:** one commit, 4 files (`embedder.rs`, a new `tests/openai_embedder_test.rs`, `README.md`, `RELEASE_NOTES.md`).

**Verdict: changes required.** There are four P2 defects and no P0 or P1. The two worst: a missing model setting wipes every stored vector, and malformed server replies are stored as wrong or zero vectors with no error.

## What the diff touches, and what must hold

| Item | What must hold |
|---|---|
| `OpenAiEmbedder::embed` / `embed_batch` | One L2-normalised vector per input, in input order, and exactly `dim` long (`Embedder::embed` docs, `embedder.rs:153`). A malformed reply is an error, never a short or reordered success. |
| `EmbeddingIdentity` `{backend:"openai", model, dim}` | It is compared on every open. A mismatch clears all of `vec_chunks` (`db/mod.rs:315`, `vectors.rs:548`). So the identity must only describe an embedder that can actually produce vectors. |
| `resolve_embedder` / `config_fingerprint` | The fingerprint lists every variable resolve reads (`embedder.rs:810–833` says this outright). |
| Shared `post_json` / `host_port` | Moved, not changed. Ollama's requests and error text stay the same. |
| `ROLE_PREFIXES` (adds `qwen3-embed`) | Shared by every backend. Query vectors and stored passage vectors must keep matching each other. |
| `embedding_status` | The "not answering" reason names the real cause. |
| RELEASE_NOTES / README | Must match the code. |

Out of scope: no tool, schema, row, outbox, export, backup or restore form is touched. Embeddings are derived data, so the serialized-form, tombstone and claim classes don't apply.

## Blocking findings

### F1 (P2): A missing `REMIND_ME_OPENAI_EMBED_MODEL` wipes every stored vector on open, and status blames the wrong thing
**Where:** `embedder.rs:864–869`, `:504`, `:948–956`, together with `db/mod.rs:315`

**Trigger:** a store has been indexed under `openai` with model `qwen3-embedding-0.6b`. Then any surface (stdio MCP, CLI, a hook) starts with `REMIND_ME_EMBEDDING_BACKEND=openai` set but without the model variable, which happens easily when one client's launcher passes only some of the env.

**What happens:**
1. `resolve_embedder` still returns `Some(OpenAiEmbedder{model:""})`. The code itself says the model is "Required; there is no sensible default".
2. `Database::open` reconciles `openai/qwen3…/4` against `openai//4`, sees a mismatch, and clears all of `vec_chunks`.
3. The embedder can never succeed (`:504`), so nothing can re-embed. Every agent on every surface drops to keyword-only search until someone fixes the env and runs a full reindex.
4. `remind_me_server_status` then reports "unreachable daemon, or an unconfigured/unloadable ONNX model", which is neither of the real causes.

**Executed:** a probe in a scratch copy (its own test binary) printed vectors after reopening = `0`, `available_embedder` = `None`, and that status reason.

**Fix:** treat an empty or whitespace model as "not configured" before an identity exists. Either return `None` from resolve, or skip `reconcile_embedding_meta` for an embedder that cannot embed. Make the status reason name `REMIND_ME_OPENAI_EMBED_MODEL`.

**Regression test:** in `open_reconcile_test.rs` (it already has the env lock), plant `openai/X` meta plus one vector, unset the model, reopen, and assert the vector count is still 1. It goes red at head.

### F2 (P2): A non-integer `index` silently falls back to arrival order
**Where:** `embedder.rs:480–483`

```rust
.and_then(|i| i.as_u64())
.map_or(position, |i| i as usize)
```

`"index": 1.0` or `"index": "1"` makes `as_u64` return `None`, and the code quietly uses the entry's position instead. Out-of-order entries then land in the wrong slots.

**Executed:** data `[{index:1.0, [0,1]}, {index:0.0, [1,0]}]` for inputs `first, second` returned `Ok([[0,1],[1,0]])`, which is swapped. The string form gave the same result.

**Impact:** the only write caller embeds one memory's chunks per call (`vectors.rs:131`), so the swap stays within one memory. The query path embeds a single text. That limits the harm today. But the release note promises "Response entries are placed by their `index`; … a bad index is an error", and this is malformed input accepted against that claim.

**Fix:** a missing `index` may fall back to position. A present `index` that is not a `u64` must be an error.

**Regression test:** extend `a_repeated_or_out_of_range_index_is_an_error` with a `1.0` case and a `"1"` case.

### F3 (P2): Non-numeric embedding elements are stored as 0.0, producing a permanent zero vector
**Where:** `embedder.rs:366–376` (`checked_vector`, now shared by both HTTP backends)

`v.as_f64().unwrap_or(0.0)` accepts `null`, strings and nested arrays as zeros.

**Executed:** `{"data":[{"index":0,"embedding":[null,"x"]}]}` at `dim=2` returned `Ok([[0.0, 0.0]])`. `l2_normalize` leaves the zero vector as zeros, and `embed_and_store` stores it.

**Impact:** a zero vector scores 0 cosine against every query, so that memory can never surface semantically. Worse, it counts as "has an embedding", so `remind_me_reindex` ("only missing ones are generated", `remind_me_mcp/src/lib.rs:933`) never repairs it. The trigger is a server sending nulls or per-token nested arrays (llama.cpp with `--pooling none`) whose length equals `dim`. This was already true of Ollama, but this PR moved the coercion into a shared helper and points it at a new family of servers.

**Fix:** reject any element that is not a finite number.

**Regression test:** a fake-server case with a `null` element must return `Err`. It goes red at head.

### F4 (P2): A release-note claim is false, and changed behaviour has no tests
**Release note:** `RELEASE_NOTES.md:11` says "Ollama requests … are unchanged". The new `qwen3-embed` prefix row (`embedder.rs:116`) is matched against every backend's model name. An Ollama user on `qwen3-embedding:0.6b` now sends `"Instruct: Given a search query…\nQuery:quokkas"` for queries.
- **Executed at head:** a probe captured that request body.
- **Source-traced:** at base the row does not exist, so the query went out bare.
- Stored passages are unaffected (the passage prefix is `""`), so the index stays consistent. But the note is wrong, and the prefix change isn't mentioned anywhere in the notes or the README.

**Coverage gaps.** No test sets `REMIND_ME_EMBEDDING_BACKEND=openai`, and none reads `OPENAI_EMBED_URL_ENV` (grepped across `crates`). Deleting any of these leaves the whole suite green:
- the `"openai"` arm in `resolve_embedder`
- `DEFAULT_OPENAI_EMBED_URL`
- the two new `config_fingerprint` entries, which are exactly the regression `:829`'s comment warns about

**Fix:**
- Correct the note and add a line on the Qwen3 query instruction.
- Add `resolve_embedder` and availability-cache tests for `openai`: identity, and that changing `REMIND_ME_OPENAI_EMBED_URL` or `REMIND_ME_OPENAI_EMBED_MODEL` invalidates a cached failure. These belong in `embedder_availability_cache_test.rs`, under the env lock.
- Add an Ollama prefix test for `qwen3-embedding:*` in `ollama_embedder_test.rs`.

The new `openai_embedder_test.rs` cannot compile at base (`OpenAiEmbedder` doesn't exist there), so each of its tests is red at base as required.

## Failure classes ruled out
- **Framing edges** (the shared `post_json`, logic unchanged):
  - **Executed:** a chunked reply is an error ("trailing characters"), not a short success, and a body cut short is an error ("EOF while parsing").
  - **Source-traced:** a missing header terminator is an error, and a server that never closes hits the 60 s read timeout and errors.
- **Wrong count / repeated or out-of-range index / dimension mismatch / non-2xx:** all errors, and each has a test.
- **Retrieval admission:** switching between `ollama` and `openai` changes `identity.backend`, so open-time reconcile clears vectors from the other backend.
- **Containment:** no API key, http only, no secret on any write path.
- **Concurrency:** no new shared state; the availability cache is unchanged apart from the fingerprint keys.
- **Not applicable:** time-as-text, model output as input, tool surface and caller identity.

## Design questions for the owner
1. **No ADR in the tree.** ADR-0002 says the embedding backend "must be decided and recorded" in an ADR, and my brief cites an ADR-0034 for OpenAI-compatible embeddings. No such file exists at this head (`docs/adr` ends at 0031). Should 0034 land with this PR?
2. **The identity doesn't pin the weights.** It is `{backend, model, dim}` with no endpoint, and llama-swap model names are aliases. Re-pointing an alias at different weights of the same dimension (a Q8 build swapped for F16, or an `embed` alias moved to a new model) never triggers reconcile, so the store ends up holding vectors from two models. This is the existing triple from ADR-0002, but the new backend makes it much easier to hit.

## Optional improvements (non-blocking)
- `status.rs:162` still says "set REMIND_ME_EMBEDDING_BACKEND=ollama" and names no other backend.
- The `Host` header omits the port (RFC 9110 §7.2). This was already the case.
- `host_port` cannot parse IPv6 literals, and its error echoes the full URL, so credentials in a URL would end up in error text.
- A model name that matches no `ROLE_PREFIXES` row (for example a llama-swap alias like `embed`) gets no Qwen instruction. The README could say that the prefix is chosen from the model name.

## Checks run
| Check | Result |
|---|---|
| `cargo fmt --all -- --check` | pass |
| `cargo clippy --locked -p remind_me_core -p remind_me_mcp -p remind_me_api -p rusty-remind-me -p remind_me_remote --all-targets -- -D warnings` | pass |
| `cargo test --locked`: `openai_embedder_test`, `ollama_embedder_test`, `embedder_availability_cache_test`, `status_test` | pass (10, 7, and all others) |
| `cargo test --locked --no-fail-fast` over the five packages | 147 targets ok; 11 failed, all from the sandbox: 108 read-only-`$HOME` failures and a Unix-socket `PermissionDenied` |
| Rerun of the failed targets with `HOME` set to a scratch directory | all pass (core lib 524/524, `import_export_test` 14/14) except `peer_discovery_test`, whose Unix-socket bind the sandbox refuses |
| Probes in a scratch copy (not in the reviewed tree) | traces cited in F1–F4 and in the ruled-out list |

Everything ran offline against the export of the head, with build output outside the checkout.

## Validation gaps
- No real llama.cpp `llama-server --embeddings`, llama-swap, vLLM or LM Studio was available. Unchecked: whether they send `Content-Length` rather than chunked bodies, their `index` types, `encoding_format` defaults, and Qwen3's last-token pooling, which is set on the server.
- `peer_discovery_test` couldn't run in this sandbox. It is unrelated to this diff.

**Verdict: changes required.**
