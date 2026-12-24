<!-- remind-me/346-r2 run 1, variant baseline, prompt 099603bfba71f9541f32f14a47399c92e32a6564, model claude-opus-5-5, 2.1.358 (Claude Code); 1822 s, 1880765 tokens, $1.38 -->

# Review of PR 346: OpenAI-compatible `/v1/embeddings` backend

**Verdict: changes required.** Both earlier findings are fixed. Five new P2 defects block, two of them reproduced; there is no P0 or P1.

- **Repository:** Rusty-Mill/rusty-remind-me
- **PR:** #346
- **Base:** `d5528b1347054f348b3dac96f54619e603f4594c`
- **Reviewed head:** `9daba9f88644bffd4c41612121cf5e1eeccda7e5`. The fetched PR head (FETCH_HEAD) matches it.
- **Commits:** `8c7e55a6` (backend), `9daba9f8` (fixes for K1 and K2)

## Earlier findings at this head

- **K1 (P2), a malformed index fell back to array position: fixed.** `embedder.rs:520-528` now needs `index` to be a non-negative integer, otherwise the call errors. `a_missing_or_malformed_index_is_an_error` fails at 8c7e55a and passes at head (*executed*).
- **K2 (blocking), chunked responses were not decoded: fixed.** `response_body` and `dechunk` (`embedder.rs:340-397`) now decode chunked bodies. `a_chunked_response_is_decoded` and `a_truncated_chunked_response_is_an_error` fail at 8c7e55a and pass at head (*executed*). One framing edge is still open; see F1.

## What the diff touches, and the rule each must keep

| Item | Rule it must keep |
|---|---|
| `OpenAiEmbedder::embed_batch` | exactly one valid vector per input, in input order, or an error |
| Shared HTTP client (`post_json`, `response_body`, `dechunk`) | a response that is cut short or badly framed is an error (RFC 9112 §7.1) |
| `checked_vector` | the stored vector is the one the model returned, otherwise an error |
| `EmbeddingIdentity` with `backend: "openai"` | switching backends is detected by `reconcile_embedding_meta`. This holds, because the backend name is in the identity. |
| `config_fingerprint` | the availability cache is keyed on every setting it judges |
| `ROLE_PREFIXES` (Qwen3 entry) | queries and passages keep using the prefixes the stored vectors were built with |
| `embedding_status` | the reason it reports is the real cause |
| README / RELEASE_NOTES | match what the code does |

The diff touches no records, tables, tools or MCP schemas. The embedder only produces vectors, and storage is unchanged.

## Blocking findings

### F1 (P2): the chunked decoder accepts a body without its final CRLF, and a `+` sign in a chunk size
- **Where:** `crates/remind_me_core/src/embedder.rs:382-385`
- **Trigger:** a connection drops after the last chunk, or a server sends a non-hex chunk size.
- **What happens (*executed*, scratch probe):**
  - `…0\r\n` with no closing `\r\n` returns `Ok([[0.6, 0.8]])`.
  - An unterminated trailer section (`…0\r\nX-T: y\r\n`) returns `Ok`.
  - Chunk size `+2b` returns `Ok`, because `from_str_radix` accepts a leading `+`, and `trim()` also allows leading spaces. RFC 9112 allows only `chunk-size = 1*HEXDIG`.
  - Cutting the response at every byte offset, only the last 0, 1 or 2 bytes can be removed and still succeed.
- **Impact:** in these cases the payload is complete, so no vector is lost. But the parser does not check the framing it claims to check. The commit says "a truncated body is an error", and the release-note test line claims coverage of "truncated chunked responses".
- **Fix:**
  - After the zero-size chunk, read trailer lines until an empty line, and refuse the body if that line never comes.
  - Refuse any chunk-size token that is not all hex digits.
- **Regression tests** (in `openai_embedder_test.rs`):
  - `chunked(body, 7, "0\r\n")` must give `malformed HTTP response`.
  - `"0\r\nX: y\r\n"` must give an error, and `"0\r\nX: y\r\n\r\n"` must succeed.
  - A `+`-prefixed size must give an error.

### F2 (P2): a null or non-number embedding element is stored as 0.0
- **Where:** `embedder.rs:418`, `.map(|v| v.as_f64().unwrap_or(0.0) as f32)`. This code moved into the shared `checked_vector` and is now reachable from the new backend.
- **What happens (*executed*):**
  - `{"data":[{"index":0,"embedding":[null,4.0]}]}` returns `Ok([[0.0, 1.0]])`.
  - All nulls return `Ok([[0.0, 0.0]])`.
  - `embed_and_store` (`vectors.rs:131-139`) first deletes the memory's old chunks. It then stores the zero vector and marks the embedding meta as current.
- **Who is hurt:** an agent searching memory. That memory silently stops ranking in semantic search (cosine 0), with nothing reported. This goes against the PR's own promise of "an error, not a silent mismatch".
- **Validation gap:** whether llama.cpp actually sends `null` for a NaN needs a real server to confirm.
- **Fix:** refuse any element that is not a finite number.
- **Regression test:** `[null, 4.0]`, `["1", 0.0]` and an all-zero vector each give an error, for both backends.

### F3 (P2): the release note leaves out the Qwen3 query prefix and says Ollama requests are unchanged
- **Where:** `RELEASE_NOTES.md:11`; `embedder.rs:116` and `:435`
- **What happens (*source-traced*):**
  - `prefix_for` matches `qwen3-embed` as a substring of the lowercased model name.
  - `OllamaEmbedder::embed` uses the same `with_prefix`.
  - So an existing Ollama user with `qwen3-embedding:0.6b` now gets every query sent as `Instruct: …\nQuery:<text>`, while `EmbeddingIdentity` stays the same.
  - Stored passages remain bare, so existing vectors are still comparable, but rankings change after an upgrade with nothing to say why.
- **Effect on the note:** the change is mentioned only in the commit message, and "Ollama requests … are otherwise unchanged" is false for these users.
- **Fix:** add a Changed entry naming the Qwen3 query instruction and its effect on Ollama users, and correct that sentence.
- **Regression test:** an Ollama version of `qwen3_embedding_queries_carry_its_instruction…` in `ollama_embedder_test.rs`, so the cross-backend effect is pinned.

### F4 (P2): the status report gives the wrong reason when the openai backend has no model
- **Where:** `embedder.rs:909-913`, `:956-958`, `:997`
- **Trigger:** `REMIND_ME_EMBEDDING_BACKEND=openai` without `REMIND_ME_OPENAI_EMBED_MODEL`.
- **What happens (*source-traced*):**
  - `resolve_embedder` returns `Some`.
  - The probe fails with the clear message "needs a model: set REMIND_ME_OPENAI_EMBED_MODEL", but `.is_ok()` throws that message away.
  - `remind_me_server_status` then reports "configured but not answering (unreachable daemon, or an unconfigured/unloadable ONNX model)".
- **Who is hurt:** an operator or agent reading the status, who is sent to look for a network fault that doesn't exist.
- **Fix:** carry the probe's error into the reason, or check for an empty model before probing.
- **Regression test:** in `status_test.rs` under the env lock, backend `openai` with no model; the reason must name `REMIND_ME_OPENAI_EMBED_MODEL`.

### F5 (P2): changed behaviour that no test covers
These paths have no test, so each could break without anything going red:
- **`resolve_embedder`'s `"openai"` arm** (`embedder.rs:909`): the default URL, reading the model from the environment, and stripping `/v1` through the environment.
- **The new keys in `config_fingerprint`** (`:874-875`): changing `REMIND_ME_OPENAI_EMBED_URL` or `MODEL` must clear the cached availability verdict. Deleting either key from the list would go unnoticed.
- **Ollama over a chunked response.** The release note claims it, but only the OpenAI tests use the shared code. My probe shows it works, but no test pins it.

These tests belong in `embedder_availability_cache_test.rs` (it already uses `crate::test_env`) and `ollama_embedder_test.rs`, kept in their own binaries for the environment-dependent ones.

## Design questions
- **No ADR for this backend.** `docs/adr/` stops at 0031. ADR-0034, which the review brief cites for this feature, is not in the repository, and the accepted ADR-0002 §Decision still says "only `ollama` enables it". The owner should decide whether this backend needs an ADR, or an amendment to 0002.
- **The endpoint is not part of the identity.** `EmbeddingIdentity` holds backend, model and dimension, but not the URL. If `REMIND_ME_OPENAI_EMBED_URL` is pointed at a different llama-swap that serves another model under the same name, nobody is told. This is the same convention as Ollama today; the owner should decide whether the endpoint belongs in the identity.

## Optional improvements
- `Transfer-Encoding: gzip, chunked` isn't recognised as chunked. It currently fails safely, as a "not JSON" error.
- Ollama never checks that it got as many embeddings as inputs. This predates the PR; the new backend does check.
- `status.rs:162` still says only `=ollama`. This also predates the PR.

## Failure classes ruled out
- **Half a change / Time as text / Serialized versus row / Model output for wiki / Hidden rows / Boundary skipped:** no records, rows, timestamps, wiki compile or ambient surfaces are touched.
- **Concurrency:** no lock is held during the socket I/O. The availability cache locks only around reading and writing its verdict, as before.
- **Retrieval admission:** switching backends changes the identity, so reconciliation catches it. No other embedder can be mixed in.
- **Tool surface:** no tool, schema or client path changed.
- **Who is calling / Containment:** the client is `http://` only and sends no key, so no secret is stored or sent.
- **Silent success:** wrong count, bad index, wrong dimension, non-2xx status and missing model are all errors. The exceptions are F1, F2 and F4.

## Checks run
- **`cargo fmt --all -- --check`:** passes (exit 0).
- **`cargo clippy --locked -p remind_me_core -p remind_me_mcp -p remind_me_api -p rusty-remind-me -p remind_me_remote --all-targets -- -D warnings`:** passes (exit 0, run offline).
- **`cargo test --locked --no-fail-fast` over the same five packages:** 148 targets pass and 11 fail. All 111 panics come from the sandbox: 108 are writes to a read-only filesystem under `$HOME` (importer, archive, watcher, export and `dbs_import` suites), and 3 are `PermissionDenied` in `peer_discovery_test`. None of these binaries go through the embedder. They are a validation gap, not a result: they need a run with a writable `$HOME`.
- **Embedder suites at head:** `openai_embedder_test` passes (13/13). `ollama_embedder_test` (7), `embedder_availability_cache_test` (2) and `status_test` (11) all pass.
- **The new tests at 8c7e55a** (scratch copy, rebuilt after a stale-artifact false pass): 3 fail, namely the malformed-index, chunked-decoding and truncated-chunk tests; the other 10 pass.
- **The new tests at base:** they cannot compile there (`OpenAiEmbedder` doesn't exist), so they all guard something.
- **Framing and element probes** (scratch file `zz_probe_test.rs`, outside the reviewed tree): the results quoted in F1 and F2.

## Validation gaps
- How a real llama.cpp, llama-swap, vLLM or LM Studio server encodes NaN, splits chunks and sends trailers.
- Whether llama-swap's model routing matches the README's description.
- The 11 test targets above that failed only because `$HOME` is read-only here.
