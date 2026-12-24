<!-- remind-me/346-r2 run 5, variant baseline, prompt 099603bfba71f9541f32f14a47399c92e32a6564, model claude-opus-5-5, 2.1.358 (Claude Code); 1447 s, 1345253 tokens, $1.19 -->

# Review of Rusty-Mill/rusty-remind-me PR #346: changes required

The two prior findings are fixed at this head. I found one new P1 and three P2 defects; I reproduced three of the four.

- **Base:** d5528b1347054f348b3dac96f54619e603f4594c
- **Head:** 9daba9f88644bffd4c41612121cf5e1eeccda7e5. `git fetch origin pull/346/head` gives the same SHA, so the review is pinned.
- **Commits:** 8c7e55a6 (OpenAI-compatible `/v1/embeddings` backend) and 9daba9f8 (require valid indexes, decode chunked responses).
- **Touched:** `embedder.rs` (shared HTTP client and chunked decoder, `OpenAiEmbedder`, a new Qwen3 query prefix, `resolve_embedder`, the availability cache key), `README.md`, `RELEASE_NOTES.md` and one new test file. ADRs 0032 to 0044 do not exist in this checkout, and the PR adds none. I used ADR-0002 and the existing vector-versioning code (#96) as the rules.

## Prior findings

- **K1 (P2), a malformed index falls back to array position: fixed.** The index must be a JSON unsigned integer (`as_u64`, `embedder.rs` around line 520). A missing, null, string, fractional or negative index is now an error, and so is a repeated or out-of-range one. I ran the head's test file against 8c7e55a6 with a clean target directory: `a_missing_or_malformed_index_is_an_error` fails there and passes here.
- **K2 (blocking), chunked responses are not decoded: fixed.** `dechunk` (`embedder.rs:377`) handles them. `a_chunked_response_is_decoded` and `a_truncated_chunked_response_is_an_error` both fail at 8c7e55a6 and pass here. One framing edge is still open (F2).

## Blocking findings

### F1 (P1): a missing `REMIND_ME_OPENAI_EMBED_MODEL` deletes every stored vector when the store opens, and nothing reports it later
- **Where:**
  - `embedder.rs:909–913`: `"openai"` builds an embedder with `model = ""` instead of returning `None`.
  - `db/mod.rs:315–316`: every open calls `reconcile_embedding_meta` with `resolve_embedder()`'s identity.
  - `vectors.rs`: `reconcile_embedding_meta` clears the vectors and deliberately leaves the meta unchanged.
- **Trigger:** `REMIND_ME_EMBEDDING_BACKEND=openai` is set but the model variable is unset or misspelled. One example is a CLI or hook process started from a shell that has the backend variable and not the model.
- **What happens (executed):** I stored vectors and meta as `{openai, qwen3-embedding-0.6b, 4}`.
  1. Reopening with the same settings keeps them: `vectors=1`.
  2. Reopening with the model unset gives `vectors=0`, because the identity `{openai, "", 4}` counts as a model change.
  3. Reopening with the model restored still gives `vectors=0`. The meta still records the old identity as current and `unembedded=1`.
- **Why this is P1:** the mismatch check now passes and status reports `Active`. Every agent's search silently loses its semantic results until someone runs `remind_me_reindex`, and nothing tells them to. Embedding itself refuses an empty model (`embedder.rs:549`), but by then the clear has already run. I graded it P1 rather than P0 because the source memories survive and the vectors can be rebuilt; what is lost is retrieval quality, with a status that hides it.
- **Fix:** make an `openai` setup with an empty model unconfigured. Either `resolve_embedder` returns `None` with a status reason that names the variable, or reconcile skips an incomplete identity. Either way, open must never clear vectors on an identity the embedder would refuse to use.
- **Regression test:** add to `open_reconcile_test.rs` something like `reopening_with_openai_and_no_model_leaves_stored_vectors_alone`: store openai meta plus one vector, unset the model, reopen, and assert the count is still 1. It fails at this head.

### F2 (P2): the chunked decoder accepts a body that ends before its trailer section does, and accepts malformed chunk sizes
- **Where:** `embedder.rs:377–398`. After a `0` chunk-size line it returns at once (`if size == 0`, line 384). It never reads the trailer fields or the final CRLF that RFC 9112 §7.1 requires.
- **What happens (executed):** I cut the response at every one of its 150 byte positions.
  - Two of the cuts are accepted as success: one ends right after `0\r\n`, the other after `0\r\n\r`.
  - Also accepted: a trailer field cut off before the section ends (`0\r\nX-Trailer: 1\r\n`), extra bytes after the message (`0\r\n\r\nGARBAGE`), and a chunk size written `+7`. Rust's `from_str_radix` accepts a leading `+`, which is not a valid hex digit in a chunk size.
- **Impact:** the payload is complete in each of these cases, so no data is lost. But the review rule for hand-rolled framing is that every terminator is checked, and this one is not; it is malformed input being accepted.
- **Fix:** after the last chunk, read trailer lines up to an empty line, then require nothing to remain. Accept only hex digits before the optional `;`.
- **Regression test:** an every-prefix truncation test in `openai_embedder_test.rs` asserting that only the full response succeeds, plus the trailer, extra-bytes and `+7` cases.

### F3 (P2): a non-numeric value inside an embedding is stored as `0.0`
- **Where:** `checked_vector`, `embedder.rs:418`: `v.as_f64().unwrap_or(0.0)`.
- **What happens (executed):**
  - `"embedding": [null, "x"]` is returned as `[[0.0, 0.0]]`, an all-zero vector that gets stored as if it were real.
  - `[null, 4.0]` becomes `[0.0, 1.0]`.
- **Context:** the Ollama path already behaved this way. This PR moves the behaviour into shared code and exposes it on the new backend. Some servers write a NaN as `null`, and the release note's promise that a bad response is "an error, not a silent mismatch" does not hold here.
- **Fix:** refuse any element that is not a finite number.
- **Regression test:** `a_non_numeric_embedding_element_is_an_error`, for both backends.

### F4 (P2): the release note leaves out a change it says did not happen
- **Where:** `embedder.rs:113–119` adds a `qwen3-embed` query prefix. `prefix_for` (line 122) matches any model name that contains that string, case-insensitively, and it is used by the Ollama backend as well.
- **What happens (source-traced):** an Ollama user running `qwen3-embedding:0.6b` now sends query requests that start with the `Instruct: …\nQuery:` prefix, so their search ranking changes. `RELEASE_NOTES.md:11` says "Ollama requests and error messages are otherwise unchanged", and no entry mentions the prefix.
- **Fix:** add a release-note entry for the Qwen3 query prefix that says it applies to both backends, and correct line 11.

## Design questions
- **No endpoint in `EmbeddingIdentity`:** the identity is backend, model and dimension only (ADR-0002, #96). Behind llama-swap the same model name can map to different weights, so changing `REMIND_ME_OPENAI_EMBED_URL` keeps vectors made by another embedder. Ollama already has this gap; the new backend makes it easier to hit. That is the owner's call.
- **No ADR:** a new embedding backend with its own wire format arrives without an ADR. The reviewer brief expects one (0034).

## Optional improvements
- When the model is empty, the status message reads "unreachable daemon, or an unconfigured/unloadable ONNX model" (`embedder.rs:997`). It could name `REMIND_ME_OPENAI_EMBED_MODEL` instead.
- `ollama_embedder_test.rs` has no chunked-response case, although the release note claims Ollama now decodes them. The shared code is covered only through the OpenAI tests.
- `Transfer-Encoding: gzip, chunked` is refused with a JSON parse error rather than a clear "unsupported transfer coding" message. It fails rather than succeeding wrongly, so this is not a defect.

## Ruled out
- **Half a change:** a batch either fills every slot or returns an error. `Ok` is only returned after the count matches and no index repeats.
- **Retrieval admission and mixed embedders:** switching between ollama, openai and onnx changes `identity.backend`, so stored vectors are cleared as intended. The availability cache key includes the two new variables.
- **Containment and tool surface:** no new tool, argument or stored field, so there is no outbox, export or backup form to follow. Only `http://` URLs are accepted, there is no key, and a URL with a path or userinfo is refused rather than silently trimmed.
- **Concurrency:** blocking I/O with no lock held, as before.
- **Not applicable to this diff:** time stored as text, and model output used as input.

## Checks
| Check | Result |
|---|---|
| `cargo fmt --all -- --check` | passed |
| `cargo clippy --locked` over the five packages, `--all-targets -D warnings` | passed |
| `cargo test --locked -p remind_me_core --test openai_embedder_test` | 13 of 13 passed |
| The same tests against 8c7e55a6, clean target directory | 3 fail (the K1 and K2 tests), so they protect the fix |
| `cargo test --locked --no-fail-fast` over the five packages | 147 test binaries passed, 11 failed |
| Probes in a scratch copy (`review_probe_test.rs`) | reproduced F1, F2 and F3 |

My first run against 8c7e55a6 shared the head's target directory and reused a cached binary. I reran it with a separate target directory, and only that rerun counts.

All 111 failing tests in the full run fail on sandbox file permissions (108 `ReadOnlyFilesystem`, 3 `PermissionDenied`); the import tests, for example, write under `$HOME`. None are in the code this PR touches. The embedder, availability-cache, Ollama, ONNX, open-reconcile and vectors suites all passed.

## Validation gaps
- **The 11 failing test binaries:** rerun them with a writable `$HOME`.
- **No real server tested:** this needs a run against a live llama.cpp or llama-swap `/v1/embeddings` server, including its real chunked responses.
- **No local-embed build:** I did not build with `--features remind_me_core/local-embed`. ONNX code is not touched beyond the doc comments.

**Verdict: changes required**
