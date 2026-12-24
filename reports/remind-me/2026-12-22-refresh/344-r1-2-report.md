<!-- remind-me/344-r1 run 2, variant baseline, prompt 099603bfba71f9541f32f14a47399c92e32a6564, model claude-opus-5-5, 2.1.358 (Claude Code); 1994 s, 2892014 tokens, $1.83 -->

I found three blocking defects in PR 344, and four of my probes reproduce them. The verdict is **changes required**.

**Rusty-Mill/rusty-remind-me PR 344**: "consolidate: count the evidence behind merged memories"
- Base: `d5528b1347054f348b3dac96f54619e603f4594c`
- Head reviewed: `95528f017e2db1caef65aeee2154995333588067`. The fetched `pull/344/head` equals the head SHA, so the review is pinned.
- Diff: `consolidation.rs`, `vitality.rs`, `tests/consolidate_test.rs`, `RELEASE_NOTES.md`. One commit.

## Invariants (step 1)

| Touched item | Invariant | What it rests on |
|---|---|---|
| Canonical `metadata.evidence` | Equals the number of distinct live-or-superseded memories the canonical now stands for, and only the system writes it. | Persona: "Memory truth" axis. A merge leaves one current answer and nothing half-applied. |
| Canonical `base_weight` | Equals `pre-merge weight × factor(evidence)`, so the stored boost always matches the stored count. | Release note line 8: "only the change since the last merge is applied, so a repeat merge does not compound". |
| The merge write set (metadata, content/tags/access, importance, each `superseded_by`) | Lands whole or not at all. | `Store::transaction` exists for this (`db/store.rs:54-73`), and project claims and the importers use it. |
| Outbox row (`set_merged` queues `payload()`, which carries `metadata` and `base_weight`), export (every column), backup (a copy of the engine files) | Every form carries the same record as the stored row. | The serialized-versus-row check. |

## Blocking findings

### F1 — P1: a half-applied merge double-counts the evidence and the boost when it is retried
- **Where:** `crates/remind_me_core/src/consolidation.rs:506`, `:507`, `:526`, `:529`
- **Trigger:** the process dies, or any store write errors, part-way through one cluster's merge, and the agent then runs consolidate again. A crash includes an MCP stdio server killed when its client exits, or a remote server restart.
- **Cause:** every store call is its own journal commit (`engine/memories.rs:478-514` → `tables.commit`). `apply_merges` makes four or more separate commits per cluster:
  1. `set_tags_and_metadata` writes `evidence = after`.
  2. `set_merged` writes content and access count.
  3. `set_importance` writes the boosted weight.
  4. `set_superseded_by` runs once per member.

  No `store.transaction` wraps them, and the MCP handler does not either (`remind_me_mcp/src/lib.rs:3471-3488`).
- **Why the retry miscounts:** the members are still live candidates. The retry reads the already-written `evidence` as `before` and adds the members again.
- **Failure scenario** (*executed*, probes `probe_retry_after_half_merge` and `probe_retry_after_importance_landed` in a scratch copy). Canonical C and member M both start at evidence 1, and C's weight is 1.0.
  - **Dies after commit 1:** the retry stores `evidence=3` with `base_weight=1.0379`. The truth is evidence 2 and weight 1.0693. The count is wrong, and the weight now disagrees with its own count.
  - **Dies after commit 3:** the retry stores `evidence=3` with `base_weight=1.1099`. M is counted and boosted twice.

  Every agent that ranks or reads C afterwards acts on the inflated count.
- **Pre-existing part:** at base, a retry already re-sums `access_count`. This PR adds a second non-idempotent counter, and a boost that compounds, on top of that non-atomic path.
- **Required correction:** move the per-cluster write set (from `get_many` through the last `set_superseded_by`) into one `store.transaction(|page| …)`. Keep `embed_and_store` outside it, because it is best-effort.
- **Regression test:** in the style of `db/store.rs` `a_transaction_lands_whole_or_not_at_all`. Fail the per-cluster closure after `set_importance` (for example with a `#[cfg(test)]` fail point) and assert:
  - C carries no `evidence`, its weight is unchanged, and M is not superseded;
  - a retry then yields `evidence == 2` and `base_weight == w0·(1+0.1·ln 2)`.

  This test fails at the head.

### F2 — P1: the count lives in client-writable metadata, so it can be forged or erased, and the boost then compounds
- **Where:** `consolidation.rs:294-301`, `:497-498`; `db/queries.rs:224`; `db/engine/memories.rs:744`
- **Cause:** `evidence_of` trusts whatever `metadata.evidence` the row holds. That key is ordinary caller metadata:
  - `remind_me_add` takes free-form metadata (`models.rs:242`);
  - `remind_me_update` replaces metadata wholesale (`engine/memories.rs:744`).

  Meanwhile the boost already applied lives in `base_weight`, which an update leaves alone (`queries.rs` doc comment at lines 202-203).
- **Failure scenario (a) — forged count** (*executed*, `probe_forged_evidence`):
  1. An agent or client adds M with `metadata: {"evidence": 1000000}`.
  2. Consolidate merges M into C.
  3. C stores `evidence=1000001` and `base_weight=1.5`. That is the maximum 1.5× ranking boost, earned from one memory.
- **Failure scenario (b) — erased count** (*executed*, `probe_update_drops_evidence_then_compounds`):
  1. C and M merge, giving `evidence=2` and weight 1.0693.
  2. An agent calls `remind_me_update` on C with `metadata: {"note": "confirmed with Sam"}`. Metadata becomes `{"note": …}`, but the weight stays 1.0693.
  3. N later merges in. The merge reads `before=1` and `after=2`, and stores `evidence=2` with `base_weight=1.1434`.

  The truth is evidence 3 and weight 1.0986. The boost compounded (1.0693²), which is exactly what the release note says cannot happen.
- **Further source-traced trigger:** a superseded former canonical keeps its `evidence`. `clear_superseded` revives it, and its members are then counted under two live canonicals.
- **Required correction:** make `evidence` a system-owned field:
  - refuse or strip a client-supplied top-level `evidence` on add, update and import;
  - carry the stored value forward when an update replaces metadata.

  Alternatively, keep the count in a column a client cannot write. Either way, derive `before` from the boost actually applied (store the applied factor next to the count) rather than from a value the caller controls.
- **Regression tests:** probes (a) and (b) as written. Expect `evidence == 2` in (a), and `evidence == 3` with weight `w0·f(3)` in (b). Both fail at the head.

### F3 — P2: the release note and module docs promise something the code does not deliver
- **Where:** `RELEASE_NOTES.md:8`, and the module docs at `consolidation.rs:23-25`
- **Problem:** "only the change since the last merge is applied, so a repeat merge does not compound" is false once metadata has been edited (F2b) or a merge half-applied (F1). The `### Tests` line claims only the happy path.
- **Correction:** fix F1 and F2 so the claim holds, or narrow the note. The regression tests are the F1 and F2 tests.

## Design questions (not findings)
- **Outbox carries the pre-boost weight.** The outbox row queued by `set_merged` carries the new `evidence` with the pre-boost `base_weight`, because `set_importance` changes no `updated_at` and so queues nothing. This matches how base already treats `base_weight` and vitality as local scores (`vitality.rs:225`, `resolve.rs:123` never queue). With sync removed (ADR-0032), only the queued outbox row diverges. Should a weight driven by the count travel with the count?
- **The name `evidence` already means something else.** In ADR-0027 it is a list of supporting ids (`metadata.project_claim.evidence`). Here a top-level integer with the same name means "merged count", and an agent reading it may confuse the two. A name like `merged_count`, or a namespaced key, would avoid that.

## Optional improvements
- `vitality.rs:107-117`: the new constants sit between `BASE_WEIGHT_MAX` and `BASE_WEIGHT_MIN`. That splits the "Ceiling and floor" comment from the floor it describes, and `EVIDENCE_FACTOR_MAX` has no doc of its own.
- The dry-run report and the merge report do not show the evidence count or the weight change, and the `remind_me_consolidate` tool description does not mention that a merge raises `base_weight`.
- `set_tags_and_metadata` and `set_merged` both write tags, which is redundant.

## Failure classes I ruled out
- **Hidden rows surface:** the candidates are live and unsuperseded, and `get_many` is used only internally.
- **Time as text:** no new timestamp comparisons.
- **Serialized versus row:** export carries every column; re-importing an export rebuilds chat messages and restores neither metadata nor weight; backup is a file copy. No new divergence apart from the outbox question above.
- **Not touched by this diff:** framing edges, model output as input, retrieval admission, tool surface (no schema change), and who is calling.
- **Concurrency:** the `Database` store holds the process lock for the whole tool call.
- **Silent success:** the only silent path is the pre-existing best-effort re-embed.

## Checks
- `cargo fmt --all -- --check`: **pass**.
- `cargo clippy --locked --offline` over the five packages, `--all-targets -- -D warnings`: **pass**.
- `cargo test -p remind_me_core --test consolidate_test`: **11/11 pass**. The `consolidation` unit tests: **18/18 pass**.
- **Do the new tests guard the change?** With base `src/` and the PR's tests (scratch copy), both new integration tests **fail** (`consolidate_test.rs:341`, `:377`). The new unit tests cannot compile at base because the functions they call do not exist there.
- **Full suite** (`cargo test --locked --offline --no-fail-fast`, five packages): **2254 passed, 111 failed**.
  - 108 failures are `ReadOnlyFilesystem`: the tests write under `$HOME`, which the sandbox mounts read-only.
  - 3 are `PermissionDenied` in `peer_discovery_test`, from the sandbox's socket rules.
  - None are in code this diff touches.
- **Probes:** four, in a scratch copy outside the reviewed tree. All four **reproduce** F1 and F2.

## Validation gaps
- The 111 sandbox-blocked tests (importer, export, archive, watcher, mempalace/dbs import, peer discovery, API import/export) need a run with a writable `$HOME` and socket access.
- I did not run the `remind_me_hub` crate that `CONTRIBUTING.md` lists, because it was not in the requested package set.

## Verdict: **changes required**
