<!-- remind-me/344-r1 run 1, variant baseline, prompt 099603bfba71f9541f32f14a47399c92e32a6564, model claude-opus-5-5, 2.1.358 (Claude Code); 1412 s, 2431227 tokens, $1.58 -->

# Review of PR 344, Rusty-Mill/rusty-remind-me: changes required

`remind_me_consolidate` now gets the evidence count and the weight boost wrong. A merge can destroy a memory's own metadata, a client can inflate a count, reversing or editing a merge leaves the count wrong, and peers receive the pre-boost weight. I reproduced the first three in probe tests in a scratch copy of the head; the fourth is half executed, half traced.

- **Base:** `d5528b1347054f348b3dac96f54619e603f4594c`
- **Reviewed head:** `95528f017e2db1caef65aeee2154995333588067`. The fetched `pull/344/head` matches it. One commit.

**The repo differs from my briefing.** At this head `docs/adr/` stops at 0031, `remind_me_hub` is still built, and sync is live. So the outbox is a real copy that ships to peers, and I graded it that way.

## Invariants I checked against

- **`metadata`** is "Free-form JSON stored with the memory" (`remind_me_add` schema, `crates/remind_me_mcp/src/lib.rs:668`). A merge must keep what the client stored there.
- **`metadata.evidence`** should equal the number of memories the canonical currently stands for: itself plus the members actually superseded into it.
- **`base_weight`** stays within `BASE_WEIGHT_MIN`..`BASE_WEIGHT_MAX` (`vitality.rs`). Per the release note, its boost depends only on the true count and never compounds.
- **Outbox payload equals the stored row** (`db/engine/memories.rs:499-503`). Peers apply `base_weight` from it (`sync/record.rs:375`).
- **A cluster merge is all or nothing.** `Store::transaction` exists for this (`db/store.rs:63`) and `project.rs:762` and `:881` use it.
- **Reversals:** `remind_me_update` with `clear_superseded` and a metadata replacement (`queries.rs:224,242`) must leave the count and weight correct.

## Blocking findings

### 1. P0 (data loss): a merge overwrites or wipes the canonical's own metadata
- **Where:** `crates/remind_me_core/src/consolidation.rs:499-506`
- **Executed, trigger 1:** a canonical stored with `{"evidence": "calendar invite from Ana"}` comes out of the merge as `{"evidence":2}`. The client's text is gone and nothing records it.
- **Executed, trigger 2:** a canonical stored with metadata `["calendar","ana"]` comes out as `{"evidence":2}`, because `.filter(Json::is_object)` replaces anything that isn't an object. REST passes any JSON value through (`remind_me_api/src/routes.rs:355`).
- **Executed, trigger 3 (P1 on its own):** the count is trusted from client input. A member written with `{"evidence": 1000000}` merges with one real duplicate. The canonical then claims `evidence=1000001` and its `base_weight` goes from 1.0 to the 1.5 cap.
- **Who is hurt:** the agent or person whose metadata is destroyed, and every agent that ranks by the inflated weight or reads the false count.
- **Fix:** move the count out of the client's key space and keep the canonical's metadata as it is:
  - store the count under a reserved, system-owned key or column, and refuse or strip that key on add and update;
  - don't rewrite metadata that isn't an object.
- **Regression tests (in `consolidate_test.rs`):** a merge keeps a client `evidence` string and keeps array metadata; a client-written count is not honoured.

### 2. P1: undoing or editing a merge leaves a wrong count, and the boost compounds
This makes the release note's "a repeat merge does not compound" (`RELEASE_NOTES.md:8`) false.
- **Where:** `consolidation.rs:497-498` and `:519`
- **Executed, `clear_superseded`:** merge C+M, un-supersede M with `clear_superseded: true` (the documented recovery path), consolidate again. C now says `evidence=3` while standing for 2 memories, and `base_weight` is 1.1099 instead of 1.0693, so the boost was applied twice.
- **Executed, metadata replacement:** merge C+M (weight 1.0693, evidence 2), then `remind_me_update` with `metadata: {"owner":"ana"}`, which drops `evidence`. After merging a third memory, C says `evidence=2` for 3 memories, with weight 1.1434 against the non-compounding 1.1099.
- **Why:** the count is a number that any metadata replacement or un-supersede invalidates. The ratio method in `evidence_weight` (`consolidation.rs:310`) assumes the count and the weight stayed in step.
- **Fix:**
  - record which ids were merged, not a bare number, and count the distinct ids still superseded into the canonical;
  - store the pre-boost weight, or apply the evidence factor at read time instead of baking it into `base_weight`;
  - keep the count across metadata edits, or recompute it.
- **Regression tests:** "clear_superseded then re-merge keeps evidence 2 and a single boost" and "a metadata update then a merge equals one three-way merge".

### 3. P1: the merge is several separate commits, so a crash leaves it half applied
- **Where:** `consolidation.rs:506`, `:507`, `:526` and `:529`. Each is its own `tables.commit` (`engine/memories.rs:513`). No `store.transaction` is used.
- **Source-traced failure (counting step executed in finding 2):**
  1. The process dies after `set_tags_and_metadata` or `set_importance`, before `set_superseded_by`.
  2. C now says `evidence=2` with a boosted weight, while M is still live.
  3. The next run finds C and M again and counts 2 + 1 = 3, boosting again.
- **Lost update, also source-traced:** `get_many` (`:493`) reads metadata, then `:506` writes it back. A concurrent `remind_me_update` to C's metadata from another client in between is lost.
- **Context:** the base was already not atomic, but this PR is what turns a partial merge into a lasting false count.
- **Fix:** wrap each cluster's read and its writes (metadata, `set_merged`, importance, every supersede) in `store.transaction(|page| …)`.
- **Regression test:** inject a failure after the metadata write (for example a missing member id) and assert C's `metadata`, `base_weight` and the members' `superseded_by` are unchanged.

### 4. P1: peers receive the pre-boost `base_weight` next to the new count
- **Where:** `consolidation.rs:504-507` and `:526`
- **Executed (outbox payload):** with `sync_enabled=1`, the outbox `update` entry for C carries `metadata {"evidence":2}` with `base_weight 1.0`, while the stored row holds 1.0693.
- **Why:** `set_importance` doesn't stamp `updated_at`, so it never queues.
- **Source-traced (peer side):** a peer applies `record.base_weight` (`sync/record.rs:375`). It ends up with the count but without the boost, and its own later merges keep it under-boosted, so the copies diverge.
- **Misleading comment:** `:504-505` implies the outbox gets the whole merged row, but it doesn't get the new weight.
- **Fix:** set `base_weight` and vitality before the `updated_at`-stamped write, or inside the same write. Either way the queued payload then equals the row.
- **Regression test:** with sync on, after a merge, decode the newest outbox payload for C and assert its `base_weight` and `metadata` equal the row's.

### 5. P2: documentation contradicts the code
- `consolidation.rs:373` says a merge updates "content/access_count/tags/vitality". It now also rewrites `metadata` and `base_weight`.
- The `remind_me_consolidate` tool description (`remind_me_mcp/src/lib.rs:1543`) doesn't say this.
- The `remind_me_add` and `remind_me_update` metadata schemas call metadata "Free-form" and don't reserve `evidence`.
- **Fix:** update all three to match whatever finding 1 settles on.

### 6. P2: the new tests miss every case above
The new tests do guard the new behaviour:
- the unit tests don't compile at base;
- the two integration tests fail at base and pass at head. (My first run at base passed only because of a stale shared build; a clean rebuild fails both.)

Nothing covers non-object or client-written metadata, `clear_superseded`, a metadata replacement, a partial merge, or an outbox payload produced by the real merge. Each regression test named above belongs in `crates/remind_me_core/tests/consolidate_test.rs`.

## Failure classes ruled out
- **Time as text:** no new timestamp handling.
- **Framing edges and model output:** no HTTP parser or wiki compile code is touched.
- **Retrieval admission:** no change to embedders or search stages; only the weight changes.
- **Hidden rows:** the cluster is still drawn from active, unsuperseded candidates. A sensitive member adds only to a number.
- **Who is calling:** no change to identity or rate limits.
- **Silent success:** a partial merge reporting success is covered in finding 3.

## Design questions
None.

## Optional improvements
- `set_tags_and_metadata` (`:506`) and `set_merged` (`:507`) both write the merged tags. One write would be enough once finding 3's transaction is in place.

## Checks run
All builds ran offline in a scratch export of the head, with a separate target dir.

| Check | Result |
|---|---|
| `cargo fmt --all -- --check` | pass |
| `cargo clippy --locked -p remind_me_core -p remind_me_mcp -p remind_me_api -p rusty-remind-me -p remind_me_remote --all-targets -- -D warnings` | pass |
| `cargo test --locked --no-fail-fast` over the same five packages | 2254 passed, 111 failed (see below) |
| `consolidate_test` with the PR's new tests, at base (clean rebuild) | both new tests fail, as they should |
| Probe tests for findings 1–4 | all reproduced the defects |

**About the 111 test failures:**
- 108 came from the sandbox's read-only HOME. Re-running those 11 targets with a writable HOME: 702 passed.
- The other 3 (`peer_discovery_test`) still fail because the sandbox refuses to bind a Unix socket. They don't touch this diff.

## Validation gaps
- I didn't run the three `peer_discovery_test` cases in an unrestricted environment.
- I didn't run a live two-node sync to see a peer actually apply the payload from finding 4.
- I didn't kill a real process mid-merge for finding 3.

## Verdict
**Changes required.**
