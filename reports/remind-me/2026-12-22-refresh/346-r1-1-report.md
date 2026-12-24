<!-- remind-me/346-r1 run 1, variant baseline, prompt 099603bfba71f9541f32f14a47399c92e32a6564, model claude-opus-5-5, 2.1.358 (Claude Code); 1439 s, 1450571 tokens, $1.25 -->

# Review of PR 346 (Rusty-Mill/rusty-remind-me): changes required

The PR adds an OpenAI-compatible embedding backend (`/v1/embeddings`). I found two P1 defects and three P2 defects, and executed probes for the first, second and fourth.

- **Base:** `d5528b1347054f348b3dac96f54619e603f4594c`
- **Head:** `8c7e55a64821d8f411b8578d76dfa81c4b43b3b8`. The fetched `pull/346/head` matches it. It is one commit, `8c7e55a64 embedder: OpenAI-compatible /v1/embeddings backend`.
- **Files:** `crates/remind_me_core/src/embedder.rs`, the new `tests/openai_embedder_test.rs`, `README.md`, `RELEASE_NOTES.md`.

## What the diff touches, and what must hold

| Item | Invariant |
|---|---|
| `EmbeddingIdentity` for `openai`, and `embedding_meta` | Every stored vector was made by the embedder queries use. A change to that embedder clears the vectors; nothing else does (ADR-0002 addendum, `vectors.rs` `reconcile_embedding_meta`, `db/mod.rs:315-317`). |
| `resolve_embedder` `openai` arm | Returns an embedder only if it could actually embed. An unusable one must not drive the open-time clear. |
| `post_json` (hand-rolled HTTP, now shared) | A truncated or wrongly framed body is an error, never a short success. |
| `checked_vector` (now shared) | Every element of the response is a number and the length equals `dim`. Bad input is an error, as the release note claims. |
| `ROLE_PREFIXES` (new Qwen3 entry) | Passage prefixes are unchanged, so stored vectors stay valid. Query changes are disclosed. |
| `config_fingerprint` | Lists every variable `resolve_embedder` reads. |

## Blocking findings

### 1. P1: the `openai` identity ignores the endpoint, so vectors from two different models get mixed silently
- **Where:** `crates/remind_me_core/src/embedder.rs:521-527`. The identity is only backend, model and dim. `OPENAI_EMBED_MODEL_ENV`'s own doc (`:47-48`) says the model is "the name the server (or llama-swap's config) routes on", which is an alias the operator chooses.
- **Trigger:**
  1. The store holds vectors written through `REMIND_ME_OPENAI_EMBED_URL=http://box-a:8080` with model alias `embed` and dim 1024.
  2. The operator repoints the URL to `box-b`, or edits llama-swap so the `embed` alias serves different weights of the same dimension.
  3. At open, `reconcile_embedding_meta` sees `{openai, embed, 1024}` on both sides, so nothing is cleared and nothing is flagged.
  4. Queries are now embedded by model B and scored by cosine against model A's vectors. `vec_score` is meaningless, and fused rankings put the wrong memories first. Every agent reading search results is affected.
- **Evidence (executed):** `OpenAiEmbedder::new("embed","http://box-a:8080",1024).identity() == …("http://box-b:8080"…)` returned `true`.
- **Fix:** put the normalised endpoint into the `openai` identity, for example `model = format!("{model}@{url}")`, or add an endpoint field. Since the backend is new, there are no legacy `embedding_meta` rows to migrate.
- **Regression test:** in `open_reconcile_test.rs`, plant `openai` meta for URL A, reopen with URL B, and assert the vectors are cleared.

### 2. P1: a missing `REMIND_ME_OPENAI_EMBED_MODEL` wipes every stored vector on the next open
- **Where:** `embedder.rs:864-868`. The model defaults to `""` and `resolve_embedder` still returns `Some`. `db/mod.rs:315-317` then reconciles against `{openai, "", dim}`.
- **Trigger:**
  1. A working `openai` store is restarted with the model variable missing, for example from a unit file or shell that lost it.
  2. On open, the stored `{openai, qwen3-embedding-0.6b, 4}` does not match the current identity, so `Vectors::clear()` runs.
  3. The embedder cannot embed anything (`embed` refuses an empty model), so nothing is ever rewritten.
  4. Putting the variable back does not bring the vectors back. Semantic search returns nothing for every memory until a full reindex. Status only says "configured but not answering (unreachable daemon, or an unconfigured/unloadable ONNX model)" (`:952`), which does not name the missing variable.
- **Evidence (executed probe):** reopening with the same config left 1 vector. Reopening with the model unset left 0 vectors. Restoring the model still left 0.
- **Fix:** an empty model should resolve to `None` (the disabled state), or at least skip the open-time reconcile. Status should name `REMIND_ME_OPENAI_EMBED_MODEL`.
- **Regression test:** in `open_reconcile_test.rs`, with backend `openai`, plant meta and a vector, reopen with the model unset, and assert 1 vector remains.

### 3. P2: the release note says Ollama requests are unchanged, but they are not; the Qwen3 query prefix is undisclosed
- **Where:**
  - The new `ROLE_PREFIXES` entry at `embedder.rs:116` is matched by lowercase substring (`prefix_for`).
  - The release note's "Ollama requests and error messages are unchanged" is at `RELEASE_NOTES.md:11`.
- **Trigger (source-traced):** an Ollama user with `REMIND_ME_OLLAMA_EMBED_MODEL=qwen3-embedding:0.6b`. Their queries now start with `Instruct: …\nQuery:`. Stored passages are unchanged, so no reindex is needed, but query vectors and rankings shift. The note says nothing about it.
- **Fix:** add a "Changed" entry for the Qwen3 query instruction on both backends, and correct line 11.
- **Test:** add an Ollama-side test in `ollama_embedder_test.rs` asserting that a `qwen3-embedding` query carries the prefix and a passage does not.

### 4. P2: non-numeric embedding elements are silently stored as 0.0, contrary to the release note's "not a silent mismatch"
- **Where:** `embedder.rs:376`, `v.as_f64().unwrap_or(0.0)`. This is now in the shared `checked_vector`, and the new backend makes it reachable.
- **Evidence (executed):**
  - `[null,null]` became `Ok([[0.0,0.0]])`. llama.cpp's nlohmann::json writes NaN or infinity as `null`, so a model producing NaN would cause this.
  - `[1.0,"x"]` became `Ok([[1.0,0.0]])`.
  - In both cases a corrupt vector is stored for the memory and it drops out of semantic search, or ranks wrongly.
- **Fix:** refuse any element that is not a finite number, with an `EmbedError` naming the entry.
- **Test:** in `openai_embedder_test.rs`, assert that a `null` element and a string element are both errors.

### 5. P2: the `resolve_embedder` `openai` arm and its fingerprint entries have no test
- **What is untested:** the default URL, reading the model from the environment, and `OPENAI_EMBED_URL_ENV`/`OPENAI_EMBED_MODEL_ENV` in `config_fingerprint` (`:823`). `config_fingerprint`'s own doc warns that leaving a variable out "reintroduce[s] quietly" the stale-cache bug. Removing either line turns nothing red.
- **Fix:** add a case to `embedder_availability_cache_test.rs`, under its env lock: change `REMIND_ME_OPENAI_EMBED_URL` from a dead port to a live fake server, and assert the next `available_embedder()` is `Some` within the failure TTL. Add a resolve test for the default URL and the model value too.

The ten new tests do guard the new code: at base the file fails to compile because `OpenAiEmbedder` does not exist (source-traced).

## Failure classes ruled out

- **Framing edges (executed):**
  - A chunked body and a body truncated before its Content-Length both give errors ("not JSON …").
  - With `Connection: close` and `read_to_end`, JSON integrity catches truncation.
  - Chunked replies from servers that use them are therefore loud failures, not short successes. See validation gaps.
- **Index handling:** an index that is missing or not an integer falls back to position. Because the count must equal the batch size, any misplacement collides and is reported as `bad index`, by the pigeonhole principle.
- **Half a change, concurrency, tool surface, containment:** the diff touches no write transaction, tool, schema, export, backup or credential path.
- **Admission and deadlines:** the per-read 60 s timeout with no overall deadline is unchanged from base.
- **Wiki compile, time as text, serialized forms, who is calling:** nothing in the diff reaches them.

## Design questions
- ADR-0002 still says only `ollama` enables `REMIND_ME_EMBEDDING_BACKEND`, and that new embedding capabilities are "its own decision and its own ADR". No ADR exists past 0031 at this head. Should this third backend, with its alias-routed identity and no API key, be recorded as an ADR? The persona's list implies a later ADR-0034 for exactly this.

## Optional improvements
- `README.md:18` still says "Ollama or an in-process ONNX bi-encoder", and `status.rs:162` still says "set …=ollama". Both predate this PR, but this backend makes them more incomplete.
- The `Host:` header leaves out the port, which RFC 9110 §7.2 expects for a non-default port. This predates the PR; the servers named don't route on Host.

## Checks and validation gaps

| Check | Result |
|---|---|
| `cargo fmt --all -- --check` | passed (exit 0) |
| `cargo clippy --locked` over the five packages, `--all-targets -D warnings` | passed |
| `cargo test --locked -p remind_me_core --test openai_embedder_test --test ollama_embedder_test --test vectors_test` | 10 + 7 + 33 passed |
| Full `cargo test --locked --no-fail-fast` over the five packages | 2258 passed, 111 failed; every failure is the sandbox (see below) |
| Probe tests in a scratch copy (`$TMPDIR/scratch`, outside the reviewed tree) | 5 run; they produced the evidence for findings 1, 2 and 4 and the framing checks |

All 111 full-suite failures are `ReadOnlyFilesystem` (108) or `PermissionDenied` (3) when tests write under `$HOME` or read system paths: import, watcher and peer-discovery tests. None are embedder, vector or status tests.

Validation gaps (not run):
- A real `llama-server --embeddings`, llama-swap, vLLM or LM Studio. Running one would settle whether any of them send chunked replies, which would fail loudly here, and confirm the real response shapes.
- The 111 sandbox-blocked tests. Running the suite with a writable `$HOME` would settle them.

## Verdict: **changes required**

Findings 1 and 2 are P1; 3 to 5 are P2.
