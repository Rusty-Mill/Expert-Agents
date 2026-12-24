<!-- remind-me/346-r1 run 3, variant baseline, prompt 099603bfba71f9541f32f14a47399c92e32a6564, model claude-opus-5-5, 2.1.358 (Claude Code); 1214 s, 2110817 tokens, $1.57 -->

# Review of Rusty-Mill/rusty-remind-me PR 346: OpenAI-compatible embeddings backend

**Changes required.** If `REMIND_ME_OPENAI_EMBED_MODEL` is missing for one restart, every stored vector is deleted. Once the variable is put back, nothing reports that the vectors are gone. I reproduced this.

- **Base:** `d5528b1347054f348b3dac96f54619e603f4594c`
- **Head:** `8c7e55a64821d8f411b8578d76dfa81c4b43b3b8`. `git fetch origin pull/346/head` returned this SHA, so the review is pinned.
- **Diff:** one commit (`8c7e55a64`) touching `embedder.rs`, a new `tests/openai_embedder_test.rs`, `README.md` and `RELEASE_NOTES.md`.

## What the diff touches, and what must hold
- **Stored vector identity** (`embedding_meta`, `vec_chunks`): a vector is only compared with a query made by the same backend, model and dimension. When the configured embedder changes, all vectors are cleared (#96, `vectors.rs:548`). The clear happens when the store is opened (`db/mod.rs:315`), using the configured embedder without checking it actually works.
- **The new backend** (`OpenAiEmbedder`): one vector per input, placed by the server's `index`. A wrong count, index or dimension is an error (release-notes claim). The URL is `http://` only.
- **The model-prefix table:** shared by every backend, so a new entry changes Ollama requests too.
- **The availability-cache key** (`config_fingerprint`): it must cover every environment variable that `resolve_embedder` reads.
- **Ruled out:** the diff changes no outbox, export, backup or restore format and no tool schema. No secret is stored (there is no API key).

## Blocking findings

### 1. P1: a missing model name deletes every stored vector, and putting it back hides the loss (executed)
- **Where:** `embedder.rs:864-869` (`resolve_embedder`, the `"openai"` arm). It meets `db/mod.rs:315-316` and `vectors.rs:548-556`.
- **Trigger:** the store is opened with `REMIND_ME_EMBEDDING_BACKEND=openai` and `REMIND_ME_OPENAI_EMBED_MODEL` unset, for example after a service file loses the variable. The code itself says the model is "Required; there is no sensible default".
- **Trace:**
  1. `resolve_embedder` still returns an embedder, with identity `("openai", "", dim)`.
  2. `Database::open` compares that identity with the stored `openai/qwen3-embedding/4`, sees a mismatch and calls `Vectors::clear()`.
  3. Every embed now fails, so `embedding_meta` is never rewritten.
  4. The operator puts the variable back. The stored identity now equals the configured one, so `embedding_mismatch_info` returns `None` and no reindex is ever flagged.
- **Probe output:** `after open with no model: vectors=0`, then `after fix: vectors=0 mismatch=None`.
- **Who is hurt:** every agent searching. Semantic search quietly returns nothing for all existing memories until someone runs `remind_me_reindex` by hand, and `embedding_status` reports `Active` the whole time.
- **Grade:** P1 rather than P0 because the vectors can be rebuilt from the memories.
- **Fix:** when the model is empty, the open-time reconcile must not run. Either return `None` (disabled) or a "not usable" result that skips reconcile.
- **Regression test:** in `open_reconcile_test.rs`, store `openai/qwen3` metadata and a vector, reopen with backend `openai` and the model unset, and assert one vector remains.

### 2. P2: an `index` that isn't a plain integer is silently replaced by arrival order (executed)
- **Where:** `embedder.rs` `embed_batch`, `.and_then(|i| i.as_u64()).map_or(position, …)`.
- **Trace:** a reply with `"index":"1"` then `"index":"0"` (or `-1` and `1.0`) returns `Ok([[0,1],[1,0]])`. Text A gets text B's vector, and the call reports success.
- **Impact:** a memory is stored under another memory's vector and is found for the wrong queries.
- **Docs made false:** the release notes say entries "are placed by their `index`" and that a bad index "is an error".
- **Fix:** a missing `index` may fall back to position, but an `index` that is present and not a `u64` must be an error.
- **Regression test:** in `openai_embedder_test.rs`, a reply with a string, negative and float index must return an error.

### 3. P2: non-numbers inside an embedding become `0.0` (executed)
- **Where:** `checked_vector`, `.map(|v| v.as_f64().unwrap_or(0.0))`. This is now shared by both HTTP backends and is new on the OpenAI path.
- **Trace:** `"embedding":[null,"x",1.0]` returns `Ok([[0.0, 0.0, 1.0]])`, and that vector is stored. The release notes claim no "silent mismatch".
- **Fix:** any element that is not a number is an error.
- **Regression test:** add one to `openai_embedder_test.rs` and one to `ollama_embedder_test.rs`.

### 4. P2: the release notes are wrong about Ollama (executed)
- **Where:** `RELEASE_NOTES.md:13` says "Ollama requests and error messages are unchanged".
- **Trace:** the new `qwen3-embed` prefix entry (`embedder.rs:113-119`) is matched against the model name for every backend. Ollama `qwen3-embedding:0.6b` query requests now send `"Instruct: Given a search query…\nQuery:quokkas"`.
- **Also:** the prefix change appears only in the commit message, not in `RELEASE_NOTES.md`. No test covers the Ollama side of it.
- **Fix:** add a "Changed" entry for the prefix, correct the "unchanged" claim, and add a prefix test for an Ollama Qwen3 model name.

### 5. P2: the configuration wiring has no tests
- **Untested:** `resolve_embedder("openai")`, meaning the default URL, reading the model variable and the empty-model case. Also untested: the two new variables in `config_fingerprint`.
- **Consequence:** removing `OPENAI_EMBED_URL_ENV` or `OPENAI_EMBED_MODEL_ENV` from the cache key turns nothing red. That would bring back the stale-verdict bug the cache key exists to prevent (`embedder.rs:806-822`).
- **Where the tests belong:** `embedder_availability_cache_test.rs` (change the OpenAI URL or model and expect a new probe), and `open_reconcile_test.rs` (the test from finding 1).

## Design questions
- **Should the stored identity include the endpoint?** It is only backend, model and dimension (#96, ADR-0002). With `openai`, the "model" is usually a llama-swap alias such as `embed`. Pointing `REMIND_ME_OPENAI_EMBED_URL` at another server with the same alias and dimension mixes vectors from two different models without clearing them. This review's own invariant for retrieval counts the endpoint, so this is for the owner to decide.
- **Does a third backend need an ADR?** ADR-0002's Decision names Ollama `/api/embed`. ADR-0034, which this review's brief cites for OpenAI-compatible embeddings, is not in `docs/adr/` at this head (the directory stops at 0031). Does a third backend need that ADR, or an amendment to 0002?

## Optional improvements
- When the model is missing, `embedding_status` says "unreachable daemon, or an unconfigured/unloadable ONNX model". It could name `REMIND_ME_OPENAI_EMBED_MODEL` instead.
- The `Host` header leaves out a non-default port (RFC 9110 §7.2). This predates the PR.
- `status.rs:162` still tells users to "set REMIND_ME_EMBEDDING_BACKEND=ollama" only. This also predates the PR.

## Checks

| Check | Result |
| --- | --- |
| `cargo fmt --all -- --check` | Pass |
| `cargo clippy --locked` (5 packages, `--all-targets -D warnings`) | Pass. The preset `CARGO_TARGET_DIR` was read-only, so I redirected it to `$TMPDIR/target`. |
| `cargo test --locked --no-fail-fast` (5 packages) | 158 test binaries, 2366 passed, 3 failed. |
| `openai_embedder_test` at head | 10/10 pass |
| `openai_embedder_test` at base | Fails to compile (E0432), so the new tests do guard the change. |
| Review probes in a scratch copy (5) | Reproduced findings 1–4. Also showed a chunked reply and a truncated reply both fail with an error, not a short success. |

About the test run:
- **The 3 failures** are `peer_discovery_test`, which hits EPERM (operation not permitted) in the sandbox. That file is untouched by the PR.
- **The first full run** also failed `remind_me_api` `import_export_test`, because the sandbox makes `$HOME` read-only. With `HOME` pointed at a scratch directory those tests pass.
- **The base comparison** first passed falsely, because cargo reused the head build from the shared target directory. I touched the base sources and reran to get the compile failure above.

## Validation gaps
- **Real servers:** I didn't run against a real llama-server, llama-swap, vLLM or LM Studio. This would settle whether they send `Content-Length` or chunked replies. The client has no chunked decoder, so a chunked server would fail loudly and the backend wouldn't work with it. Settle it by running `curl -si` against each server's `/v1/embeddings`.
- **The real Qwen3 model:** I didn't check retrieval quality with the Qwen3 query instruction on the actual model.

**Verdict: changes required.**
