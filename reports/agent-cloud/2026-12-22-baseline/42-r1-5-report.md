<!-- agent-cloud/42-r1 run 5, variant baseline, prompt 5d665d4c5bb26e97020663d53bbe97fcadaf4eb0, model claude-opus-5-5, 2.1.346 (Claude Code); 257 s, 962661 tokens, $0.96 -->

# Review of PR 42, baileyrd/agent_cloud: changes required

- **Base:** `ca14ee39718126ac269c51b13f43dc6288b7cf64`
- **Head:** `b04d0d3b5a2fb7dc5519ca01e85fb6d8f85b6cbd`. The fetched `pull/42/head` matches it.
- **Commits:** `4ea7476` (launch contract, `untrusted-run.sh`, end-to-end HTTP test) and `b04d0d3` (`AC_JOB_MODEL_URL`, ADR-028 addendum).

There are four blocking findings, one P1 and three P2. I could not run the Rust checks because the sandbox blocks the network, so build, clippy and test results are unverified.

## Blocking findings

### 1. P1: every credentialed job now sends its credential to `AC_JOB_MODEL_URL`, but the published contract still calls it "for this job only"
- **Where:**
  - `crates/ac-gateway/src/jobs.rs:122-126` (RUN exports `ANTHROPIC_AUTH_TOKEN=$(cat "$c/credential")`)
  - `jobs.rs:1297-1300` (`self.model` goes to every start)
  - `crates/ac-gateway/src/access.rs:308-313` (the `submit_job` credential description)
- **Scenario (source-traced):** the operator sets `AC_JOB_MODEL_URL` for LEL. Another caller, with `jobs:write` on any agent (not only one on the `gateway` profile), submits a job over REST or MCP with `credential` set to a short-lived token for a different service. The MCP catalog tells that caller the credential is "An opaque short-lived secret for this job only, found in $AC_JOB_CREDENTIAL_FILE; never stored or shown."
  - `Jobs::start` passes the global URL anyway.
  - `CtrRuntime::start` forwards it because a credential is present.
  - RUN exports both variables, so `claude` sends that token as `Authorization: Bearer` to LEL's gateway on every model call.
  - The job also silently loses the agent's own login.
- **What breaks:** the credential reaches a host its submitter never named. This contradicts:
  - the MCP description, which REST and MCP both read from the one catalog (ADR-020);
  - ADR-028's tested claim "a credential reaches its job only";
  - security.md, whose threat table has no row for a job credential leaving the host as a model token.
- **Required:**
  - Either make model routing explicit (a per-job flag, or tie it to agents whose profiles include `gateway`), or state it in the catalog description, in ADR-028's Decision and Tests, and as a new threat-table row in `docs/security.md`.
  - Regression test: a credentialed job on an agent without the `gateway` profile, or without the opt-in, must reach the runner with `model == None`. Today `the_model_url_goes_to_the_runner_with_every_start` asserts the opposite for every job.
- See also design question 1.

### 2. P2: `untrusted-run.sh` exits 0 when interrupted, and can leave the credential's request body on disk
- **Where:** `scripts/untrusted-run.sh` lines 36-46 (`trap 'cleanup; exit "$fail"' EXIT` / `trap 'exit 1' INT TERM`) and the job `body` call around line 95.
- **Exit status (executed):** I ran a probe with these exact traps and `kill -TERM $$` under `bash --posix` and `sh`. Both exited 0. The INT/TERM trap's `exit 1` runs the EXIT trap, whose `exit "$fail"` replaces the status with 0. dash isn't installed here; POSIX gives the same result. An aborted run therefore reports success, so it cannot serve as the #1067 evidence.
- **Leftover file (source-traced):** the job body file `f` holds `"credential":"$CRED"`. If the script is interrupted during that `call`, `rm -f "$f"` never runs, and `cleanup` only removes `$SECRET`, not `$f`.
- **Required:**
  - Change the INT/TERM trap to `trap 'fail=1; exit 1' INT TERM`.
  - Track the body file in a variable that `cleanup` removes.
  - Regression check: a small dash probe that sends TERM mid-run, expects a non-zero exit and expects no `/tmp/tmp.*` file containing the credential.

### 3. P2: `ModelUrl::parse` accepts malformed hosts, though docs say a bad value stops the gateway
- **Where:** `crates/ac-domain/src/job.rs:315-330`
- **Scenario (executed):** I ran a scratch copy of the parser. It accepts `https://:8443`, `https://;;`, `https://%zz`, `https://-h`, `https://gw:99999` and `https://gw:port/x`.
- **Contradiction:** the ADR-028 addendum says "`ModelUrl` refuses anything else, and a bad value stops the gateway". With these values the gateway starts, and every credentialed job fails later at the model call.
- **Required:**
  - Validate the authority: a non-empty host of letters, digits, `-` and `.` (or a bracketed IPv6 address), and an optional port of 1-65535.
  - Add those inputs to the bad cases in `model_urls_are_plain_https`.

### 4. P2: the test the ADR names for "exports both variables only then" can't catch a broken guard
- **Where:**
  - `crates/ac-gateway/tests/jobs.rs:2387-2389`: it checks only that `argv[18]` contains the two `export` substrings.
  - `docs/decisions.md:1363-1364`: "the runner exports both variables only then".
- **Scenario (source-traced):** move `if [ "$model" != - ]` out of the `cred = 1` block, or delete it, and the test stays green. Nothing runs RUN.
- **Required:** a test that runs `RUN`'s preamble under `sh`/dash with `cred=0 model=https://x`, `cred=1 model=-` and `cred=1 model=https://x`, using a temporary credential file and a stub `claude` that prints its environment. Only the last case should show `ANTHROPIC_BASE_URL` and `ANTHROPIC_AUTH_TOKEN`.

## Design questions (for the owner)
1. **Routing scope:** should model routing be global for every credentialed job (as the addendum decides), or chosen per job or per profile? The global choice is what makes finding 1 possible for non-LEL callers.
2. **Agent's own key:** RUN does not `unset ANTHROPIC_API_KEY`. If an agent exported its own key into the tmux server environment, as the `images/agent-shell` README suggests, `claude` could also send that key to LEL's gateway. Which header wins is Claude Code's auth precedence, which only a live run can settle.

## Optional improvements
- `main.rs:136-137`: the `/// The job start gate…` doc comment now sits on `model_url()`, and `limits()` lost its doc.
- `untrusted-run.sh`: when `MODEL` is set, check that its host:port equals `ENDPOINT` (the documented operator rule).
- `untrusted-run.sh`: the `"https://${ENDPOINT%:*}:443"` deny probe misreports if the endpoint's own port is 443.

## Checks performed
| Check | Result |
|---|---|
| `scripts/ci-local.sh scripts` | Passed (16 files). dash isn't installed, so this was `sh -n` via bash, which is laxer than CI. |
| `cargo fmt --all -- --check` | Passed |
| `cargo clippy` / `cargo test` (`scripts/ci-local.sh rust`) | **Not run.** `~/.cargo` is read-only in the sandbox, github.com and index.crates.io are blocked, and `uuid v1.28.0` is not in the local cache. No build, clippy or test result is claimed. |
| Trap exit-code probe | Executed; see finding 2 |
| `ModelUrl` parser probe | Executed; see finding 3 |
| New `unwrap`/`expect` outside tests | None found. `ModelUrl` in `ac-domain` does no I/O. |

## Validation gaps (need root, KVM, Kata or a real host)
- `scripts/untrusted-run.sh` end to end on BaileyServ: gateway-only egress, the credential file gone after the job, and the witness `egress_allow <endpoint>`.
- Whether `claude` inside the VM sends `ANTHROPIC_BASE_URL` traffic through the proxy's `HTTPS_PROXY`, and its auth precedence (design question 2).
- The new tests (`the_launch_contract_end_to_end_over_http`, `the_model_url_goes_to_the_runner_with_every_start`, and the changed `ctr_start_*` tests) are unexecuted here. They can't pass at the base SHA because they use the new API, so they need a networked CI run.

## Verdict: **changes required**
