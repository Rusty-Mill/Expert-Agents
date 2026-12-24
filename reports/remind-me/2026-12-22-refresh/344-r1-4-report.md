<!-- remind-me/344-r1 run 4, variant baseline, prompt 099603bfba71f9541f32f14a47399c92e32a6564, model claude-opus-5-5, 2.1.358 (Claude Code); 1791 s, 2478832 tokens, $1.54 -->

# Review of Rusty-Mill/rusty-remind-me PR 344: "consolidate: count the evidence behind merged memories"

The PR needs changes. I reproduced three defects with probe tests and traced a fourth through the code.

- **Base:** `d5528b1347054f348b3dac96f54619e603f4594c`
- **Reviewed head:** `95528f017e2db1caef65aeee2154995333588067`. The fetched `pull/344/head` matches it.
- **Diff:** one commit, touching `consolidation.rs`, `vitality.rs`, `tests/consolidate_test.rs` and `RELEASE_NOTES.md`.

**Which ADRs apply:** ADRs 0032 to 0044 don't exist in this tree. At this head sync is still live: there is `crates/remind_me_core/src/sync/`, and ADR-0004 and ADR-0007 are in force. I judged outbox and sync behaviour against those two ADRs.

## Invariants

| Touched item | Invariant |
|---|---|
| `memories.metadata.evidence` on the canonical | It equals the number of distinct memories the row stands for. Only consolidation writes it. It is recorded together with the supersession of the members it counts. |
| `memories.base_weight` on the canonical | It carries exactly `factor(evidence)` once, relative to the weight before any merge (release note: "a repeat merge does not compound"). |
| Outbox payload (`MemoryRow::payload`, `engine/memories.rs:240`) | It is the same record as the row. A peer applying it under ADR-0004 rules, where the last-write-wins winner overwrites every column, `base_weight` included, ends up with the same pair of `evidence` and `base_weight`. |
| `remind_me_consolidate` merge | All of it happens or none of it does: metadata, content, weight and vitality, and every member's `superseded_by`. |

The PR changes no tool schema or wire format.

## Blocking findings

### 1. P1: the outbox sends the new evidence count with the old weight, so peers diverge
**Trigger:** `sync_enabled=1` and at least one merge. *Executed.*

- **Where:** `consolidation.rs:504-526`.
- **Cause:** the merge makes three separate writes:
  - `set_tags_and_metadata` writes `evidence` with `Origin::Sync`, so nothing is queued.
  - `set_merged` stamps `updated_at`, which queues the full row. That payload already carries `evidence: N`.
  - Only then does `set_importance` write the boosted `base_weight`. It doesn't stamp `updated_at`, so nothing is queued.
- **Probe result:** the row holds `evidence=2, base_weight=1.0693`; the outbox holds `evidence=2, base_weight=1.0`.
- **What happens on a peer:** `sync/record.rs:375` takes `record.base_weight` from the winning record. The peer stores `evidence: 2` with no boost. On that peer's next merge `before=2`, so the first boost is never applied there.
- **Who is hurt:** the two nodes now rank the same memory differently. Whichever node makes the next stamped edit decides which weight survives.
- **Misleading comment:** the comment at line 504 says the ordering is there so the outbox gets the merge, but the payload is only half of it.
- **Fix:** write `base_weight` and vitality before the stamping write. Better, do metadata, content, weight and vitality in one `update` on the row.
- **Regression test:** add to `consolidate_test.rs`: turn on `sync_enabled`, merge, decode the last `Outbox::unsent_to` payload for the canonical, and assert that its `base_weight` and `metadata.evidence` equal the row's. My probe `probe_outbox_payload_carries_evidence_but_not_its_weight` does this and fails at head.

### 2. P1: an ordinary metadata edit resets the count and the next merge boosts the weight a second time
**Trigger:** `remind_me_update` with a `metadata` argument on a canonical. *Executed.*

- **Where:** `consolidation.rs:294` and `:518`, together with `db/queries.rs:224` and `:242`.
- **Cause:** `apply_edit` replaces the whole metadata object. The count is stored as an ordinary key in that free-form, client-owned object, while the boost lives in `base_weight`, which the edit leaves alone.
- **Probe result:**
  1. After the first merge: `evidence=2, base_weight=1.0693`.
  2. An agent updates the metadata to `{"note": …}`. Now `evidence=null` and the weight is still 1.0693.
  3. A second merge gives `evidence=2` (it should be 3) and `base_weight=1.1434` (it should be 1.1099).
- **Who is hurt:** agents see a wrong corroboration count and a compounded weight. This makes the release note's "repeat merge does not compound" false.
- **Fix:** derive the count from the store, i.e. the memories whose `superseded_by` chain points at the canonical. If it stays in metadata, the update path must carry it forward and refuse client writes to it (see finding 3).
- **Regression test:** merge, update the metadata, merge again; assert `evidence == 3` and `base_weight == w0·(1+0.1·ln 3)`. My probe `probe_metadata_update_drops_evidence_and_remerge_compounds` fails at head.

### 3. P2: a client can forge the evidence count and hit the 1.5× cap in one write
**Trigger:** any client write that passes metadata. *Executed.*

- **Where:** `consolidation.rs:294` and `:498`.
- **Cause:** `evidence_of` trusts `metadata.evidence` on any cluster member. `remind_me_remember`, auto-capture, decompose and update all accept free-form `metadata` objects (`mcp/src/lib.rs:668`, `:1004`).
- **Probe result:** a member written with `{"evidence": 1000000}` is merged, and the canonical ends at `evidence=1000001, base_weight=1.5`.
- **Fix:** validate where the input enters. Strip or refuse a client-supplied `evidence` key on every write path (add, update, capture, decompose, import), or stop storing the count in client metadata.
- **Regression test:** add a memory with `metadata.evidence = 1e6` and assert that it is refused or stored without the key. My probe `probe_client_supplied_evidence_is_trusted` fails at head.

### 4. P2: the merge isn't atomic, and a retry after a failure counts members twice
*Source-traced.*

- **Where:** `consolidation.rs:506-529`.
- **Cause:** every setter goes through `write → tables.commit` on its own, and `apply_merges` doesn't use `Store::transaction` (`db/store.rs:63`).
- **Trace:** a process exit or an error between line 506 (the `evidence=N` write) and line 529 (the members' `superseded_by`) leaves the count recorded while the members are still live. The next consolidate run finds the same cluster with `before=N` and `after = N + Σmembers`. The members are counted twice, permanently.
- **Pre-existing part:** the content and supersede writes were already non-atomic before this PR. The permanent double count is new.
- **Fix:** run each cluster's writes inside `store.transaction(|s| …)`, with the best-effort re-embed outside it.
- **Regression test:** a unit test with a failing write after the metadata write, asserting that the canonical's metadata is unchanged. Alternatively, a test that the whole cluster lands in one transaction, using the pattern in `db/store.rs:216`.

### 5. P2: a doc comment no longer lists everything a merge writes
- **Where:** `consolidation.rs:373`.
- **Issue:** it still says "A merge updates the canonical's content/access_count/tags/vitality". It now also rewrites `metadata` and `base_weight`.
- **Fix:** update the comment.

## Design questions
- `evidence` is a count kept as a last-write-wins key. Under ADR-0004 metadata is merged shallowly and the winner takes each key. If two nodes each merge a different duplicate into the same canonical, the winner's `evidence: 2` survives and the true count is 3. A count kept this way can't stay correct across nodes. Should it be derived from the `superseded_by` chain instead of stored?
- Should `base_weight` stay a local score that isn't synced (ADR-0007, `set_importance`) now that a synced fact, the count, depends on it?

## Optional improvements
- `vitality.rs:110-117`: the new constants sit between `BASE_WEIGHT_MAX` and `BASE_WEIGHT_MIN`, which breaks up their shared "Ceiling and floor" comment. `EVIDENCE_FACTOR_MAX` has no doc comment.
- The `clamp` in `evidence_weight` makes the boost irreversible at the bounds, which is undocumented. That's harmless while nothing reverses a merge, but worth a sentence.

## Tests
- The two new integration tests fail at base; I ran them against a base copy. The four new unit tests can't compile at base because they call `evidence_of` and `evidence_weight`, so all six guard real behaviour.
- **Missing coverage:**
  - the outbox payload (finding 1);
  - the edit-then-remerge path (finding 2);
  - client-supplied counts (finding 3);
  - atomicity (finding 4).

  They belong in `crates/remind_me_core/tests/consolidate_test.rs`. The first three probes above are ready-made regression tests.

## Checks performed
I ran every check in scratch copies made with `git archive`, with the build output under `$TMPDIR`. Nothing in the reviewed tree was changed.

- `cargo fmt --all -- --check`: **pass**.
- `cargo clippy --locked` over the five packages with `--all-targets -- -D warnings`: **pass**. The `{{plugin-name}}` error lines come from a template manifest that cargo skips; it prints them on every run and still finishes.
- `cargo test --locked -p remind_me_core --test consolidate_test` at head: the 11 existing and new tests pass. My three probes fail, which reproduces findings 1 to 3.
- The same test file at base: the 2 new integration tests fail as expected.
- `cargo test --locked --no-fail-fast` over the five packages, with `HOME` pointed at a scratch directory: 156 test binaries pass. One fails: `remind_me_core --test peer_discovery_test`, 3 tests, because the sandbox refuses binding a Unix socket (`PermissionDenied`). It isn't touched by the diff.
- The first run, with the real `HOME`, stopped at `remind_me_api --test import_export_test`. That's also the sandbox: the test writes under `$HOME`, which is read-only here.

## Validation gaps
- `peer_discovery_test` needs a run outside the sandbox.
- I didn't run a live two-node sync for finding 1. The peer side is traced through `sync/record.rs:375` and ADR-0004. Running two nodes with a merge on one would confirm it end to end.

## Verdict: **changes required**
