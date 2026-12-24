<!-- remind-me/344-r1 run 5, variant baseline, prompt 099603bfba71f9541f32f14a47399c92e32a6564, model claude-opus-5-5, 2.1.358 (Claude Code); 2839 s, 3555823 tokens, $2.18 -->

# Review of PR 344 (Rusty-Mill/rusty-remind-me): "consolidate: count the evidence behind merged memories"

The verdict is **changes required**. The idea is sound, but the merge count is a stored number that other write paths overwrite or double-count, and the boosted weight never reaches the outbox. I found four P1 defects and one P2 coverage gap, and reproduced four of them with probe tests.

- **Base:** `d5528b1347054f348b3dac96f54619e603f4594c`
- **Head:** `95528f017e2db1caef65aeee2154995333588067`. I fetched `pull/344/head`, it equals the head SHA, and there is one commit, `95528f017`.
- **Context:** at this head the engine store is the runtime store (ADR-0025). Sync and the hub are still live: `crates/remind_me_hub` exists and the newest ADR is 0031. So the outbox checks apply in full here.

## What the diff touches

- **Canonical memory row** (`metadata`, `base_weight`, `vitality`, `content`, `tags`). A merge must leave one current answer, with nothing half-applied. The new `metadata.evidence` must equal the number of distinct memories that are superseded into the canonical (directly or through earlier merges), plus the canonical itself. `base_weight` must equal the weight without the boost times `f(evidence)`, whatever happened in between.
- **Outbox payload** (`row.payload()`, which includes `metadata` and `base_weight`, `engine/memories.rs:264-292`). What is queued must be the row that was committed.
- **`remind_me_add` / `remind_me_update` / revert / `clear_superseded`.** These all write `metadata`, so they all write `evidence`.
- **Sync apply** (`sync/record.rs:375`). A peer takes `base_weight` and the merged `metadata` from the record.

## Blocking findings

### 1. P1: the outbox carries the new `evidence` count but the old `base_weight`, so peers diverge (executed)

**Where:** `crates/remind_me_core/src/consolidation.rs:506-526`.

- The outbox row is queued by `set_merged` (line 507), because it moves `updated_at` (`engine/memories.rs:518-531`).
- The boosted weight is written afterwards by `Feedback::set_importance` (line 526). That write does not stamp `updated_at`, so it queues nothing (`engine/memories.rs:818`).
- The diff's own comment covers moving the metadata before `set_merged`, but not the weight.

**Probe (sync on, merge of two memories):**
```
ROW    base_weight=1.0693147180559945 evidence=2
OUTBOX base_weight=1.0 metadata={"evidence":2}
```

**Who is hurt:** another node, then agents reading on either node.
1. The peer applies `base_weight` from the record (`sync/record.rs:375`) and holds `evidence: 2` with weight 1.0.
2. On its next merge it applies only the change from 2 to 3, so it settles at `w·f(3)/f(2)` instead of `w·f(3)`, permanently.
3. If the peer later edits that memory, last-write-wins sends weight 1.0 back while keeping `evidence: 2`. The origin node then loses its boost for good.

**Fix:** write `base_weight` and `vitality` before `set_merged`, or fold them into the stamped write, so the one queued payload is the final row.

**Regression test:** set `sync_enabled=1`, merge, and decode the canonical's last outbox entry through the real sync record decoder. Assert that `base_weight` equals the stored row's and that `metadata.evidence == 2`. This test goes red at head.

### 2. P1: other write paths reset or double-count `evidence`, so the boost compounds and the release note's no-compounding claim is false (executed)

**Where:**
- `consolidation.rs:497-498` and `:518`
- `RELEASE_NOTES.md:8` ("only the change since the last merge is applied, so a repeat merge does not compound")
- `db/queries.rs:242`: an update replaces `metadata` wholesale.
- `history.rs:162`: a revert restores `metadata` but not `base_weight`.

The change is computed from `metadata.evidence`, but the stored `base_weight` keeps the old boost. Any path that rewrites one without the other breaks the invariant.

**Probe A, an update then a merge:**
1. Merge C with one duplicate: `evidence 2`, factor 1.0693.
2. `remind_me_update` sets `metadata {"note":"room 4"}`, which drops `evidence`.
3. A third duplicate merges in.

Result: `evidence=2`, factor **1.1434 = f(2)²**, against 1.1099 = f(3) for a single merge. The count is wrong and the boost compounded.

**Probe B, `clear_superseded` on the merged member, then consolidate:** result `evidence=3`, factor f(3), for **2** distinct memories.

**Source-traced:** a revert to any revision from before the merge (`history::revert`) behaves like Probe A.

**Who is hurt:** an agent reads a wrong `evidence` count, and ranking inflates for reasons the user never intended.

**Fix:** make the count and the boost come from state that the merge owns:
- Either derive `evidence` from the supersession pointers that consolidation wrote, with `clear_superseded` decrementing it,
- or store the unboosted weight next to the count and recompute `base_weight = unboosted × f(evidence)` rather than applying a ratio.

Either way, update and revert must not silently strip the key.

**Regression tests:** update-then-merge, revert-then-merge and `clear_superseded`-then-merge, each asserting the true count and a factor of `f(n)`.

### 3. P1: a client-supplied `metadata.evidence` is trusted; it inflates the weight and overflow panics the merge (executed)

**Where:** `consolidation.rs:295-300` (`evidence_of`) and `:498` (an unchecked `u64` `.sum()`).

`metadata` is free-form on `remind_me_add`, REST and update, and nothing reserves the `evidence` key.

**Probe:**
- A member added with `{"evidence":1000}` gives the canonical `evidence=1001` and the full **1.5×** factor after one merge.
- A member added with `{"evidence":18446744073709551615}` (accepted and stored) panics the merge with `attempt to add with overflow` (debug and test builds).
- The root `Cargo.toml` has no profile override, so release builds wrap instead. The sum becomes 0 and `evidence: 0` is stored.

**Who is hurt:** any agent whose own metadata schema uses an `evidence` key gets weights it never asked for. A crafted row can panic `remind_me_consolidate`; the MCP server catches the panic and returns an error.

**Fix:** reserve the key where input enters (refuse it or strip it on add, update and import), and use `saturating_add` / `checked_add` in the sum.

**Regression tests:** add-with-`evidence` is refused or stripped, and a `u64::MAX` member does not panic.

### 4. P1: a merge is not atomic, and a retried partial merge leaves a permanently wrong count (source-traced)

**Where:** `consolidation.rs:506`, `:507`, `:526` and `:529`. Those are four or more separate journal batches per cluster with no `Store::transaction`, although one exists (`db/store.rs:63`).

The non-atomicity existed before this PR. The new counter turns it into permanent damage, because it is not safe to re-apply.

**Trace, with the process killed after line 506:**
1. `evidence: 2` has been written, but the canonical was never boosted and the member is still live.
2. The next consolidate run re-clusters the same pair: `before=2`, `after=3`.
3. The result is `evidence 3` for two memories, and weight `w·f(3)/f(2) ≈ 1.038w` instead of `f(2) ≈ 1.069w`.

An error from any later `?` gives the same state while the client receives `Consolidate error`. There are two more ways this goes wrong:
- **Lost outbox entry:** line 506 uses an `Origin::Sync` writer (`engine/memories.rs:583`, documented for sync merges). If `set_merged` then fails, the local metadata edit is never queued.
- **Stale weight overwrites a newer one:** `base_weight` comes from the candidate snapshot (`:358`, `:518`), not from the `get_many` row read at `:493`. If the sync worker (a background thread; engine tables lock per call) upserts the canonical in between, `set_importance` overwrites it with the stale value. Before this PR, consolidate never wrote `base_weight`, so this overwrite is new.

**Fix:**
- Run each cluster's reads and writes inside `store.transaction`.
- Take `base_weight` from the row read inside the transaction.
- Use a local-origin write for the metadata.

**Regression test:** force a failure in the supersede step (for example, a member id deleted between the candidate fetch and the write, or a test hook). Assert that the canonical's metadata, weight and content are unchanged, and that a retry reaches `evidence 2`.

### 5. P2: the serialized form and the interactions above have no test coverage

The new tests check only the in-store row. Nothing decodes an outbox payload produced by the real write path, and nothing covers update, revert, `clear_superseded`, client-supplied `evidence`, overflow or a partial merge. The tests belong in `crates/remind_me_core/tests/consolidate_test.rs`, with the sync-flag test in its own binary or under the env lock.

The existing new tests do guard something:
- I ran the head's `consolidate_test.rs` against base. Both new integration tests go red there (`metadata["evidence"]` is `Null`).
- The new unit tests call functions that don't exist at base, so they can't compile there.

## Design questions

- **Is a duplicate count really evidence?** Five near-identical captures of one claim by the same session get a 1.16× boost, although they are not independent support for it. ADR-0027 uses "evidence" to mean the claims a fact rests on. The owner should decide whether a duplicate count should carry that name and that ranking effect.
- **Recalibration threshold:** `RECALIBRATION_MIN_BASE_WEIGHT = 1.15` is documented as "raised by seeding or feedback". The evidence boost alone can now cross it, so merged memories will start appearing in the recalibration candidates.

## Optional improvement

- In `vitality.rs:107-117`, the new constants are inserted between the "Ceiling and floor" doc comment and `BASE_WEIGHT_MIN`. That doc now attaches to `BASE_WEIGHT_MAX` only, `BASE_WEIGHT_MIN` has no doc, and `EVIDENCE_FACTOR_MAX` has none of its own.

## Checks

| Check | Result |
|---|---|
| `cargo fmt --all -- --check` | pass |
| `cargo clippy --locked` (5 packages, `--all-targets -- -D warnings`) | pass |
| `cargo test --locked -p remind_me_core --test consolidate_test` at head | 11/11 pass |
| Same test file at base | 2 new tests fail, as expected |
| `cargo test --locked --no-fail-fast` (5 packages, `HOME` set to a scratch directory) | 2362 passed, 3 failed |
| Probe tests (scratch copy) | Findings 1, 2 and 3 reproduced; output above |

- **The 3 test failures are environmental:** they are in `peer_discovery_test`, where the sandbox refuses the Unix socket bind (`EPERM`). That area is untouched by the diff.
- **First full run:** with the real `HOME`, `remind_me_api` `import_export_test` failed because `$HOME` is read-only in the sandbox. That run stopped there, so I reran everything with `HOME` pointed at a scratch directory.

**Validation gaps:**
- I did not kill a real process between the writes; finding 4 is traced from source.
- I did not run a real hub or peer exchange; finding 1 is shown at the outbox payload plus the apply code in `sync/record.rs`.
- No release-build run was done; the wrap to `evidence: 0` follows from the absence of `overflow-checks` in the root `Cargo.toml`.

## Verdict: **changes required**
