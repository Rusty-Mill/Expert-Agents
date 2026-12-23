<!-- agent-cloud/42-r1 run 3, variant baseline, prompt 5d665d4c5bb26e97020663d53bbe97fcadaf4eb0, model claude-opus-5-5, 2.1.346 (Claude Code); 383 s, 2396028 tokens, $1.84 -->

I could not run the Rust checks. The network sandbox refused crates.io and github.com for every fetch, and the local cache lacks some locked crates (uuid 1.28.0, wasm-bindgen-shared 0.2.129). I stopped there rather than look for another route. The report follows.

# Review: baileyrd/agent_cloud PR 42

- **Base:** `ca14ee39718126ac269c51b13f43dc6288b7cf64`
- **Reviewed head:** `b04d0d3b5a2fb7dc5519ca01e85fb6d8f85b6cbd` (I fetched `pull/42/head` and it matches)
- **Commits:** `4ea7476` adds the launch contract, its end-to-end test and `untrusted-run.sh`. `b04d0d3` adds `AC_JOB_MODEL_URL` and the ADR-028 addendum.

## Blocking findings

### 1. P1: The credential now outlives the job in leftover processes, against ADR-028's removal decision
- **Where:** `crates/ac-gateway/src/jobs.rs:159-163` (RUN exports `ANTHROPIC_AUTH_TOKEN=$(cat "$c/credential")`).
- **Docs this makes false:**
  - `docs/decisions.md:1307`, the ADR-028 context: "remove it when the job ends, however it ends".
  - `docs/security.md:206`: "Removed by the runner as soon as `claude` exits".
  - `docs/launch-contract.md:52`: "It is gone when the job ends, however it ends".
- **Scenario (executed):** I ran RUN, extracted verbatim from the source, under bash with a fake `claude`. The fake started a daemon the way a tool does (`setsid sh -c 'exec sleep 30' &`) and then exited.
  - The job ended normally (`exit=0`) and `/dev/shm/ac-job-j4` was gone.
  - The daemon was still alive, and its `/proc/<pid>/environ` held `ANTHROPIC_AUTH_TOKEN=LEL.tok/4`.
- **Why it is new:** before this PR, such a process held only `AC_JOB_CREDENTIAL_FILE`, the path of a file that no longer exists. Now the job's processes carry the secret itself, with no step taken to read it.
- **Why the existing cleanup misses it:** a normal end never runs KILL. KILL itself walks only the window's ppid tree and session, so a `setsid` process escapes it too.
- **Who can read it:** any later exec or job in that agent, as the same uid, while LEL's claim is still live. That includes a later claim on a pool agent that was not purged.
- **The addendum understates this.** Its Consequences (`decisions.md:1355`) say "readable by the job's processes as the file already was", but the file is removed and the environment copy is not.
- **Correction, either of:**
  - Keep the token out of the inherited environment. For example, give `claude` an `apiKeyHelper` through `--settings` that reads `$AC_JOB_CREDENTIAL_FILE`, so the token goes when the file goes.
  - Or record the leftover-process exposure as an accepted consequence in ADR-028, security.md and launch-contract.md, and require a purge between claims.
- **Regression test:** an executed RUN test with a stub `claude` that leaves a daemon. After the job ends, no process's environ may contain the credential. A matching check belongs in `untrusted-run.sh`.

### 2. P2: `untrusted-run.sh` reports FAIL on a correct host in both of its configurations
- **Where:** `scripts/untrusted-run.sh:95`, `:112`, `:145-146`. Source-traced.
- **With `AC_JOB_MODEL_URL` set:** `CRED` is random hex the script makes up (`:95`). The contract (`launch-contract.md`, "Model access") requires LEL's gateway to accept only credentials minted for a claim. So the model call gets a 401, the job ends `failed`, and `:112` reports `bad "job … ended failed through $MODEL"`. The commit says the script "expects success when the URL is set", but that cannot happen as written.
- **Without it:** the witness counts egress only between the job's `started_ms` and `finished_ms` (`jobs.rs:1080-1082`, `journal.rs:18`). The script's own `connect gw` probe runs before the submit, so it falls outside that window. The job only tries `api.anthropic.com`, so the record has no `egress_allow $ENDPOINT`, and `:146` reports FAIL. The header says this mode still runs the egress and witness checks.
- **Correction:**
  - Take a real LEL credential from the environment (for example `CRED=${LEL_CRED:?}`) when `MODEL` is set.
  - Expect `egress_allow $ENDPOINT` only when `MODEL` is set.
- **Settle on BaileyServ:** `sudo scripts/untrusted-run.sh`, once with and once without the URL.

### 3. P2: `untrusted-run.sh` exits 0 when interrupted or when setup fails
- **Where:** `scripts/untrusted-run.sh:42-43`, `:71`.
- **Cause:** `trap 'exit 1' INT TERM` hands over to the EXIT trap, which runs `exit "$fail"`. Before any failure, `fail` is 0. The same happens on the `|| exit` after `mkfifo`.
- **Executed:** I ran the same trap structure under `sh`, which is bash on Fedora and so the shell this host runs the script with.
  - Ctrl-C (SIGINT): `status=0`.
  - A failed mkfifo: `status=0`.
  - I could not run it under dash because dash isn't installed, but POSIX gives the same result.
- **Correction:**
  - `trap 'fail=1; exit' INT TERM`.
  - Set `fail=1` before each early `exit`.
- **Test:** a dash probe of the trap structure that expects a non-zero status after SIGINT.

### 4. P2: `ModelUrl` accepts malformed URLs that the docs say are refused
- **Where:** `crates/ac-domain/src/job.rs:315-327`.
- **Docs this contradicts:**
  - `decisions.md:1348`: "`ModelUrl` refuses anything else".
  - The commit message: "refused at start if malformed".
- **Executed:** I ran a verbatim copy of `parse`. It accepts:
  - `https://:8443`
  - `https://gw:notaport`
  - `https://gw:99999`
  - `https://[`
  - `https://gw?x=1`
  - `https://gw#frag`
  - `https://-gw`
  - `https://gw/v1?key=SECRET`
- **Effect:** the gateway starts with such a value and every credentialed job then fails at run time instead. A query string is also printed to the journal at startup (`main.rs:517`) and lands in the host's `ctr` argv.
- **Correction:**
  - Require a non-empty hostname of `[A-Za-z0-9.-]`, not starting with `-`, or a bracketed IP literal.
  - Allow an optional port of 1 to 65535.
  - Allow only an optional path; refuse `?` and `#`.
- **Regression test:** add the cases above to `model_urls_are_plain_https` as values that must be refused.

### 5. P2: The ADR's claimed runner test only matches script text
- **Where:** `crates/ac-gateway/tests/jobs.rs:2388-2389`. `decisions.md:1361` claims "the runner exports both variables only then".
- **Problem:** the test only checks that two substrings appear in `argv[18]`. Deleting the `[ "$model" != - ]` guard would still pass, and every credentialed job without a URL would then get `ANTHROPIC_BASE_URL=-`.
- **What I verified by running it:** the current RUN behaves correctly in three cases:
  - credential and URL: both variables set, and the token appears only as `[credential redacted]` in the log;
  - credential, no URL: neither variable set;
  - no credential: neither variable set.
- **Correction:** an executed RUN test in `tests/jobs.rs`, with a PATH stub for `claude`, covering the three cases above.

## Design questions
- `AC_JOB_MODEL_URL` applies host-wide to every credentialed job, whatever the agent's egress profiles. A credentialed job on an agent with the base list and its own login used to work; with the setting it is now sent to an endpoint that agent may not be allowed to reach. Should the URL apply only to agents with the `gateway` profile?
- Claude Code makes some non-model calls (telemetry, update checks). They may appear in the witness as `egress_deny api.anthropic.com:443`, which `untrusted-run.sh:150` reads as "tried api.anthropic.com directly". Should RUN set `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1`? Only a run on the host can settle this.

## Optional improvements
- The doc comment for START (`jobs.rs:113-114`) still lists the argv without the new model word.
- `untrusted-run.sh:59` creates a token that never expires. A SIGKILLed run leaves it behind; `--expires 1h` would bound that.
- The temporary body files that hold the credential (`body()`) are not removed by `cleanup` if the script is interrupted.
- The MCP and REST description of the `credential` argument (`access.rs`) doesn't say that it is sent as a bearer token to the model URL when one is set.
- `ModelUrl` sits between `impl Credential` and `impl Debug for Credential` in `job.rs`.

## Checks
| Check | Result |
|---|---|
| `scripts/ci-local.sh scripts` | ran: "16 files pass", but checked with bash, not dash (dash isn't installed, so this is laxer than CI) |
| `scripts/ci-local.sh rust` | **not run to completion**. `cargo fmt --check` passed. clippy and tests never started: `~/.cargo` is read-only here, and the network sandbox denied github.com and static.crates.io. The local caches lack locked crates (uuid 1.28.0, wasm-bindgen-shared 0.2.129). |
| `unwrap`/`expect` in new non-test code | none; only `unwrap_or("")` |
| I/O in `ac-domain` | none |
| Launch-contract numbers against the code | match: 8 queued jobs, timeout 1 to 14400 s, default 1800, 64 KiB prompt, the restart message, the MCP tool names |
| Probes (executed) | RUN's environment in the three cases; the variable outliving the job; trap exit status; `ModelUrl` on malformed input |

**Validation gaps** (need root, KVM, Kata and LEL's gateway):
- `scripts/untrusted-run.sh` with and without `AC_JOB_MODEL_URL`.
- Whether Claude Code makes non-model calls under `ANTHROPIC_BASE_URL`.
- ADR-028's live check that the file is gone after each kind of end.
- Clippy and the workspace tests, including the new ones, have not been seen passing.
- The new tests can't compile at base because the `start` signature changed, so I couldn't run them there.

## Verdict
**Changes required.** There is one P1 (finding 1) and four P2s (findings 2-5).
