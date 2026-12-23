<!-- agent-cloud/42-r1 run 4, variant baseline, prompt 5d665d4c5bb26e97020663d53bbe97fcadaf4eb0, model claude-opus-5-5, 2.1.346 (Claude Code); 316 s, 918873 tokens, $1.02 -->

I found five defects in PR 42, so the verdict is **changes required**. The worst (P1) is that a credential submitted for any job on any agent is now sent to LEL's model gateway as a bearer token.

**Pinned:** baileyrd/agent_cloud PR 42. Base `ca14ee39718126ac269c51b13f43dc6288b7cf64`. Reviewed head `b04d0d3b5a2fb7dc5519ca01e85fb6d8f85b6cbd`: I fetched `pull/42/head` and its SHA matches. It has two commits: `4ea7476` (the launch contract doc, an end-to-end HTTP test and `untrusted-run.sh`) and `b04d0d3` (`AC_JOB_MODEL_URL`).

## Blocking findings

### 1. P1: every job with a credential, on every agent, sends that credential to the model URL
- **Where:** `crates/ac-gateway/src/jobs.rs:1300` passes `self.model` to every start. `jobs.rs:432-435` uses it whenever a credential is present. `jobs.rs:158-162` exports `ANTHROPIC_BASE_URL` and `ANTHROPIC_AUTH_TOKEN`.
- **Trigger:** an operator sets `AC_JOB_MODEL_URL` for LEL. Any caller with `jobs:write` on any agent then submits a job with a credential. Nothing limits the redirect to agents that have the `gateway` profile, or to LEL's credentials.
- **What happens** (*source-traced*; the export itself is *executed*, below). `security.md` Task API documents the credential as a generic one: "mint it short-lived and scoped to the one task". Take a job on agent `a1` (base allowlist, its own Claude login) that is given a GitHub token as `credential`:
  - `claude` now sends that GitHub token as `Authorization: Bearer` to LEL's gateway. A secret goes to a third party it was never meant for.
  - LEL's endpoint is not on `a1`'s egress profiles, so the proxy refuses the calls and the job fails. Before this PR, the same job succeeded with the agent's own login.
- **Docs:** the ADR-028 addendum and `security.md:217` say "Jobs without a credential are unchanged". Neither says that jobs *with* a credential on non-gateway agents change too. The threat table (`security.md:8-26`) has no row for "a job credential is sent to the model endpoint".
- **Fix:** make the redirect conditional. Either apply it only when the agent's attached profiles include the one whose `endpoint` matches the URL's host:port, or make it a per-job opt-in (for example `"model":"gateway"`). Add the threat row either way.
- **Regression test:** in `tests/jobs.rs`, a credentialed job on an agent without the gateway profile should be handed `model == None` by the fake runner. Today it gets the URL.

### 2. P2: the token outlives the credential file, so "it is gone when the job ends" is now false
- **Where:** `jobs.rs:159-162`; `docs/launch-contract.md:52`; the addendum's Consequences ("readable … as the file already was").
- **Trigger:** a job starts any background process (`nohup`, `setsid`, a dev server) and then ends normally.
- **What happens** (*executed*): I ran RUN, extracted from the head, under bash with a fake `claude` that started `nohup sleep 7 &`. After the job ended, the credential file was gone, but `/proc/<pid>/environ` of the leftover process still held `ANTHROPIC_AUTH_TOKEN=SEKRET.tok`.
  - The normal end path does not run KILL, so the process stays.
  - The next job on the same agent (same uid) can read that environ.
  - Before this PR, the token only survived if a process copied it on purpose. Now every child inherits it without asking.
- **Fix:** either set the variables only on `claude`'s own command (`env ANTHROPIC_AUTH_TOKEN=… timeout … claude`), or document the inheritance honestly. Better still, kill the job's process tree on every end. Then correct `launch-contract.md:52` and the addendum.
- **Test:** none exists. It belongs in an executed RUN test with a fake `claude` that leaves a child behind.

### 3. P2: `untrusted-run.sh` exits 0 when it is interrupted or aborts early
- **Where:** `scripts/untrusted-run.sh:42-43` and `:71`.
- **Trigger:** an INT or TERM, or a failed `mkfifo` (`|| exit`). Both run the EXIT trap, whose `exit "$fail"` replaces the status with `fail`, which is 0 if no FAIL line has printed yet.
- **What happens** (*executed* with the same trap pattern under `sh`, which is bash here because dash is not installed): `false || exit` returned 0, and `kill -TERM $$` returned 0. An aborted host check reads as a pass.
- **Fix:** use `trap 'fail=1; exit' INT TERM`, and `bad "fifo"; exit` at line 71.

### 4. P2: `untrusted-run.sh` fails in the "no model URL" mode its own header says works
- **Where:** `scripts/untrusted-run.sh:145-146` against the header at lines 7-9 ("without it … the egress and witness checks still run").
- **What happens** (*source-traced*):
  - The in-VM probes of the endpoint run before the job is submitted, so they fall outside the witness window.
  - Without `AC_JOB_MODEL_URL`, `claude` only tries `api.anthropic.com`.
  - So the witness has no `egress_allow $ENDPOINT` line, and the script reports `FAIL witness has no egress_allow`.
- **Fix:** run the `egress_allow` check only when `MODEL` is set, or have the job prompt reach the endpoint.

### 5. P2: `untrusted-run.sh` leaves the agent behind when the create fails or times out
- **Where:** `scripts/untrusted-run.sh:66`. `created=1` is set only on a 201.
- **What happens** (*source-traced*):
  - The launch contract (`launch-contract.md:809-817`) says a failed create (500) leaves the agent `creating` and that you should always destroy and purge.
  - The script skips cleanup on a 500, and also when `curl -m 60` gives up on a slow create that later finishes. The agent and its workspace stay on the host.
- **Fix:** set `created=1` before the POST, since a purge of an unknown id is harmless.

## Design questions
- `AC_JOB_MODEL_URL` is one setting for the whole host. Should model routing be a property of an agent's egress profile instead, so the "operator rule" (URL host:port equals the profile endpoint) holds by construction rather than by documentation? Nothing checks that rule today, not even `untrusted-run.sh`.

## Optional improvements
- `ModelUrl::parse` (`crates/ac-domain/src/job.rs:319`) accepts hosts such as `https://:443` and `https://[`, and never checks the port. A parsed host and port would also make the "matches the endpoint" check possible.
- `deploy/gateway.env` has no commented `#AC_JOB_MODEL_URL=` line, and the START doc comment (`jobs.rs:~112`) doesn't list the new argv word.
- The `ctr` test checks RUN's text with `contains`. An executed bash probe like mine would actually test the "only with a credential" rule.
- `call()`'s `sed` rewrites every line of a multi-line body, not only the last.

## Checks performed
- **Pinning:** `git fetch origin pull/42/head` equals the head SHA.
- **`cargo fmt --check`:** passed.
- **`cargo clippy` and `cargo test` (`scripts/ci-local.sh rust`):** not run. `~/.cargo` is read-only, so I copied the cache to `$TMPDIR`. The locked `uuid 1.28.0` isn't in that cache, and fetching it from `static.crates.io` was denied by the sandbox. I can't call clippy or the tests passing, so `the_model_url_goes_to_the_runner_with_every_start` and the changed `ctr` tests were not run, at the head or at the base.
  - These new tests can't run at the base anyway, because `JobRunner::start`'s signature changed.
  - `the_launch_contract_end_to_end_over_http` uses no model URL and would probably pass at the base. It pins the contract rather than guarding a change.
- **`scripts/ci-local.sh scripts`:** 16 files pass, but this host has no dash, so `sh -n` ran as bash, which is laxer than CI.
- **New Rust code:** no `unwrap` or `expect` outside tests, and no I/O in `ac-domain`.
- **Executed probes:** RUN with a fake `claude` for credential/model combinations `1`/URL, `1`/`-` and `0`/URL. The variables are exported only for `1` with a URL, and they are redacted in the result. Plus the leftover-process environ probe and the trap exit-status probes above.

## Validation gaps
These need the real host and I could not settle them here:
- `sudo scripts/untrusted-run.sh` on BaileyServ, with and without `AC_JOB_MODEL_URL`.
- Whether Claude Code in the VM prefers `ANTHROPIC_AUTH_TOKEN` over an existing login in the workspace, and sends its requests to `ANTHROPIC_BASE_URL` through the egress proxy.
- `dash -n` and runs under dash, since dash isn't installed here.

**Verdict: changes required.**
