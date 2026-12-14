# Open questions — expert-agents
Claude Code: append here instead of stopping when a question isn't blocking.
Format: `- [ ] Q<n> (<date>, blocking? y/n): <question> — interim choice: <what you did>`
Resolved items are checked and point to the D#/QA entry that answers them.

- [x] Q1 (2026-11-03, n): Conflict. sync/README.md defers a sync script "until there is more than one target repo" (D30), but the `expert.toml`/`developer.toml` files now name five targets (Rusty-Mill/rusty_mill, Rusty-Mill/rusty-remind-me, baileyrd/PythRust, baileyrd/agent_cloud, baileyrd/MediBoard). README.md's expert table also omits bbp-swf and mediboard. Also mem_c7d5ca62ef0e40218e2578d7a43b43d5 (2026-10-31) says prompts and the guard are not yet synced to rusty_mill. Build the script now, and what is synced today? — interim choice: none; sync stays manual per sync/README.md.
  - Answered 2026-12-13: build the script; D33 supersedes D30 (card #1293). Sync stays manual until then.
- [x] Q2 (2026-11-03, n): The generic catalog (D32, 58 prompts, delivered 2026-11-01 as expert-catalog.zip) is not in this repo, and the domain-layer format is undesigned. Does it land here, and where? — interim choice: none.
  - Answered 2026-12-13: lands at `experts/general/catalog/` (D34). Landing the files is a follow-up, not done.
- [x] Q3 (2026-11-03, n): Tester is the next role (D17), with no tester expert yet. Which domain goes first? — interim choice: none.
  - Answered 2026-12-13: pythrust first (D35).
- [x] Q4 (2026-11-03, y for that branch only): Branch `claude/project-thread-6wc511` leaks held-out bench keys and should be dropped (mem_da979abcda1d40ce97d974dfaf134513); it still exists at harvest. Deleting a branch needs Nano. — interim choice: never base work on it.
  - Moot 2026-12-13: `claude/project-thread-6wc511` no longer exists on baileyrd/Expert-Agents or baileyrd/agent_cloud (board comment, verified 2026-11-16); nothing to delete, no decision.
- [x] Q5 (2026-11-03, n): A rusty_mux developer trial on a fresh issue was waiting on Nano's go (mem_d4fc39aeb7d246c880092b40a13abafb). Does the bench standing go (D24) cover developer trials that write code? — interim choice: treat it as not covered.
  - Answered 2026-12-13: not covered; D24 is for bench jobs. See QA.md § Q5. Follow-up is Q6.
- [ ] Q6 (2026-12-13, n): How do developer trials that write code launch on baileyAi, and does Nano give a go for the rusty_mux trial? A baileyAi permission classifier reportedly blocks Remote Control sessions from launching detached developer agents. — interim choice: developer trials stay on hold.
