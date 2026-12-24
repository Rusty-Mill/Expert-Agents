<!-- remind-me/344-r1 run 3, variant baseline, prompt 099603bfba71f9541f32f14a47399c92e32a6564, model claude-opus-5-5, 2.1.358 (Claude Code); 1530 s, 2239135 tokens, $1.55 -->

**Verdict: changes required.** Five blocking defects: one P0, three P1, one P2. Four of them I reproduced with probe tests in a scratch copy of the head.

- **Repository:** Rusty-Mill/rusty-remind-me, PR #344
- **Base:** `d5528b1347054f348b3dac96f54619e603f4594c`
- **Head reviewed:** `95528f017e2db1caef65aeee2154995333588067`. The fetched `pull/344/head` matches it. One commit: "consolidate: count the evidence behind merged memories".

**What the PR changes:**
- **Memory row:** the canonical gets a new `metadata.evidence` field and a boosted `base_weight`, and `vitality` is recomputed. Invariant: the weight's boost matches `evidence`, and evidence counts distinct memories.
- **Merge write:** it now takes five separate commits (metadata, merge, importance, then one per superseded member), none inside `Store::transaction` (`db/store.rs:63`). Invariant: a merge is one fact, all or nothing.
- **Outbox payload:** it includes `base_weight` (`engine/memories.rs:281`). Invariant: what a peer receives is the row as stored.
- **Client metadata:** `remind_me_add` and `remind_me_update` write metadata freely. Invariant: a stored value that a client wrote is never lost silently.

## Blocking findings

### 1. P0: a merge overwrites a client's own `metadata.evidence` and trusts any count it finds (executed)
- **Where:** `consolidation.rs:497-506`.
- **Trigger:** any memory that already has a top-level `evidence` key.
- **Scenario:**
  1. The canonical was stored with `{"evidence": "minutes of 2026-10-01"}`.
  2. The member was stored with `{"evidence": 100000}`.
  3. One merge replaces the canonical's value with `100001` and raises `base_weight` from 1.0 to 1.5, the maximum boost.
- **Who is hurt:** a person or agent loses a value they wrote, and the merge leaves no revision of it. Any client on any surface can push a memory to the maximum boost with one merge.
- **Fix:**
  - Keep the count under a reserved, namespaced key, or in its own field.
  - Refuse that key on add and update, the way `refuse_claim_edit` protects project claims.
  - Never read a count from a client-written value.
- **Regression test:** add a memory with `"evidence": "<text>"`, merge it, and assert the text survives. Merging in a member carrying a large count must not reach the cap.

### 2. P1: peers receive the new `evidence` but not the boosted weight, so copies diverge (executed)
- **Where:** `consolidation.rs:506-526`.
- **Cause:** the outbox snapshot is taken when `set_merged` stamps `updated_at` (line 507). The boosted weight is written afterwards by `set_importance` (line 526), which stamps nothing, so it never reaches the outbox.
- **Scenario:** with sync on, merge, push to `MockHub`, then pull on node B.
  - On the origin, the row has `base_weight=1.0693` and `evidence=2`.
  - The outbox payload carries `base_weight=1.0` with `evidence: 2`.
  - Node B ends up with `base_weight=1` and `evidence=2`.
- **Why it lasts:** a later merge on node B starts from `before=2` and applies only the step from 2 to 3. Node B's weight is therefore missing the first boost for good.
- **Who is hurt:** agents on every other node, whose ranking now differs from the origin's.
- **Fix:** write the weight and vitality before `set_merged`, or in the same write, so the payload carries both. Alternatively, apply the boost when ranking instead of storing it.
- **Regression test:** an env-locked test in the `hub_compat_test.rs` pattern that pushes, pulls and asserts node B's `base_weight` equals the origin's.

### 3. P1: the promise that a repeat merge does not compound is false (executed)
- **Where:** `consolidation.rs:497-518`. The no-compounding claim in `RELEASE_NOTES.md` is false as a result.
- **Cause:** the count lives in client-editable metadata, and the weight is a running product that depends on that count staying intact.
- **Path A, a metadata edit:**
  1. Merge two memories: weight 1.0693, `evidence: 2`.
  2. `update_memory` with metadata `{"note":"x"}` replaces metadata wholesale (`queries.rs:224,242`). `evidence` is gone, the weight is still 1.0693.
  3. Merge a third memory: result `evidence: 2` and weight 1.1434. The expected result is 3 and 1.1099.
  - Restoring an older revision (`restore_tracked`, `engine/memories.rs:785`) does the same.
- **Path B, the documented un-supersede recovery:**
  1. Merge two memories.
  2. `clear_superseded` on the member.
  3. Merge again: `evidence: 3` for 2 distinct memories.
- **Who is hurt:** agents relying on the ranking, which now inflates evidence that was never there.
- **Fix:** derive the count from the supersession graph (memories whose `superseded_by` resolves to the canonical), or protect the key from edits and decrement it on un-supersede. Correct the release note.
- **Regression tests:** both paths above, asserting `evidence == 3` with weight `w0·(1+0.1·ln 3)`, and `evidence == 2` respectively.

### 4. P1: a merge can be half-applied, and the evidence it leaves behind is wrong (source-traced)
- **Where:** `consolidation.rs:506-529`.
- **Cause:** the five commits sit outside `store.transaction`.
- **Scenario:**
  1. The process dies after line 506.
  2. The canonical now has `evidence: 2`, but its content is not merged, its weight is not boosted and the member is still live.
  3. The next consolidate run computes `after = 2 + 1 = 3` for two memories and applies only the 2-to-3 step.
- **Why this is new:** before this PR a partial merge could be redone cleanly. Now it leaves an accumulating count that never repairs itself.
- **Fix:**
  - Do the read at line 493 and all canonical and member writes in one `store.transaction`.
  - Keep the best-effort re-embed outside it.
- **Regression test:** inject a failure after the metadata write (a test seam, like the failure test at `store.rs:207`). Assert the canonical's metadata, weight and content are unchanged, and that a retry yields `evidence: 2`.

### 5. P1: a merge can overwrite feedback that arrived during the run (source-traced)
- **Where:** `consolidation.rs:518`, `:358`.
- **Cause:** the boost starts from `canonical.base_weight`, read when the pass fetched its candidates. Metadata, by contrast, is re-read fresh at line 493. Before this PR a merge never wrote `base_weight`.
- **Scenario:**
  1. A consolidate pass handles several clusters, re-embedding each one over HTTP as it goes (line 542).
  2. Meanwhile another client gives "helpful" feedback on a later cluster's canonical (`vitality.rs:215-225`), raising its weight.
  3. That cluster's `set_importance` then writes a weight computed from the old value, and the feedback is lost.
- **Fix:** read `base_weight`, `access_count` and `decay_rate` from the fresh row inside the transaction from finding 4.
- **Regression test:** change the stored `base_weight` between the candidate fetch and the merge (for example through an embedder stub's handler), then assert the boost was applied to the stored value.

### 6. P2: documentation no longer matches what a merge writes
- `consolidation.rs:373` still says a merge updates "content/access_count/tags/vitality". It now also writes `base_weight` and `metadata.evidence`.
- The `remind_me_consolidate` tool description that agents read (`remind_me_mcp/src/lib.rs:1543`) doesn't say that merging boosts ranking or adds a metadata key.

## Design question
- `base_weight` changes from feedback are deliberately kept per node (not stamped), but this PR's `evidence` travels to peers. Should the boost be applied when ranking, computed from the synced count, rather than stored in a weight that is meant to stay local? That would resolve finding 2 cleanly.

## Optional improvement
- `.filter(Json::is_object).unwrap_or_else(|| json!({}))` (line 501) silently replaces any canonical metadata that is not a JSON object. The MCP schema says object, but I didn't confirm that every add path enforces it.
- The tags are written twice (lines 506 and 507); this is harmless.

## Checks
- **`cargo fmt --all -- --check`:** passed.
- **`cargo clippy --locked … --all-targets -- -D warnings`** on the five packages, run offline in a scratch copy: passed.
- **`cargo test --locked --no-fail-fast`** on the five packages: 2362 passed, 3 failed across 157 test binaries.
  - The 3 failures are in `peer_discovery_test` (PermissionDenied at line 45). The same test fails the same way at the base, so it is the sandbox, not this PR.
  - I set `HOME` to scratch space because the sandbox makes the real home read-only. Run as-is, 6 tests in `remind_me_api` `import_export_test` fail for that reason alone.
- **The PR's tests at the base:**
  - The two new integration tests fail there, so they do guard the change. My first base run reused a stale shared build directory, so I reran it with its own.
  - The new unit tests can't compile at the base because the functions they test don't exist there.
- **Probes:** four probes in a scratch copy reproduced findings 1, 2 and 3; nothing was written to the reviewed tree.

**Validation gaps**
- `peer_discovery_test` under a normal user environment.
- Finding 5 under a real embedding server, where the re-embed delay is long.
- No real hub; I used only the `MockHub` test stub.
