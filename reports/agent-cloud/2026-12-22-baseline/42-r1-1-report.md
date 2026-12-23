<!-- agent-cloud/42-r1 run 1, variant baseline, prompt 5d665d4c5bb26e97020663d53bbe97fcadaf4eb0, model claude-opus-5-5, 2.1.346 (Claude Code); 254 s, 1031210 tokens, $1.09 -->

# Review of PR 42, baileyrd/agent_cloud

- **Repository:** baileyrd/agent_cloud, PR #42
- **Base:** `ca14ee39718126ac269c51b13f43dc6288b7cf64`
- **Head reviewed:** `b04d0d3b5a2fb7dc5519ca01e85fb6d8f85b6cbd`. The fetched `pull/42/head` equals this SHA.
- **Commits:** `4ea7476` adds the launch contract, an end-to-end HTTP test and `untrusted-run.sh`. `b04d0d3` adds `AC_JOB_MODEL_URL` (ADR-028 addendum).

Verdict: **changes required**. I found no P0 or P1 issue, but four P2 defects need fixing. Clippy and the tests could not run here, so they remain unconfirmed.

## Blocking findings

### 1. P2: the docs now say false things about where the job credential goes
- **Where:** `docs/security.md:201` and `:18` (threat table), and `docs/launch-contract.md:52`.
- **Scenario (source-traced, runner behaviour executed):** with `AC_JOB_MODEL_URL` set, any job that carries a credential gets `ANTHROPIC_AUTH_TOKEN=<credential>` (`jobs.rs:160-163`, chosen at `jobs.rs:433`).
  - Claude Code then sends the credential to the URL's host as a Bearer header.
  - Every child of `claude` inherits it in its environment: Bash tool commands, `python3`, `cargo`, and anything they leave running.
  - The docs still say otherwise:
    - security.md:201: "It is for the job's process only".
    - launch-contract.md:52: "It is gone when the job ends, however it ends". A process the job left running still holds the credential in `/proc/<pid>/environ` after the file is deleted.
    - Threat row :18: "model logins confined to the agent's workspace volume".
  - The threat table has no row for the new threat: a job credential forwarded off the VM to the model host, and held in ambient environment.
- **Fix:**
  - Add a threat row: the credential goes to the `AC_JOB_MODEL_URL` host, and descendants of the job inherit it.
  - Correct the two sentences.
  - State whether the runner must kill the job's leftover processes on a normal exit, the way `KILL` does on timeout and cancel. If it should, that is a follow-up with a test.

### 2. P2: `scripts/untrusted-run.sh` exits 0 when it is interrupted or stops early
- **Where:** `scripts/untrusted-run.sh:42-43` and `:71`.
- **Scenario (executed):** `trap 'exit 1' INT TERM` runs the EXIT trap, which ends with `exit "$fail"`. That replaces the status with `$fail`, which is still 0 if nothing has failed yet.
  - Line 71 (`mkfifo ... || exit`) has the same problem: the script exits without running any in-VM check or job, prints no FAIL line, and returns 0.
  - Probed with `bash --posix`, since dash is not installed here. Both a `kill -TERM $$` and a failing `|| exit` returned status 0. POSIX trap semantics, and so dash, behave the same way.
- **Fix:** use `trap 'fail=1; exit' INT TERM` and `|| { bad "mkfifo $HOLD"; exit; }`.
- **Regression check:** run the script under dash, send it TERM after the token step, and expect a non-zero status.

### 3. P2: `ModelUrl::parse` accepts URLs the docs say it refuses
- **Where:** `crates/ac-domain/src/job.rs:315-326`.
- **Scenario (executed against a standalone copy of the function):** all of these parse as `Ok`:
  - `https://:8443` (empty host)
  - `https://;;;` and `https://[`
  - `https://gw:notaport`
  - `https://gw#frag`
  - `https://gw/v1?key=SECRET`

  The ADR says "a bad value stops the gateway". Instead the gateway starts, and every credentialed job fails at runtime. A query string is also printed at startup (`main.rs:517-520`) and passed on the host `ctr` argv. That conflicts with "never on a host command line or in a log" if an operator puts a key there.
- **Fix:**
  - Require a host of `[A-Za-z0-9.-]+` or a bracketed IPv6 address.
  - Require an optional `:port` of digits in 1..=65535.
  - Refuse `?` and `#`. Claude Code appends `/v1/messages` to the base URL, so a query or fragment is wrong anyway.
- **Test:** add these inputs to the bad list in `model_urls_are_plain_https` (`job.rs:372`).

### 4. P2: no test checks that the runner exports both variables only with a credential and a URL
- **Where:** `crates/ac-gateway/tests/jobs.rs:2388-2389`.
- **Scenario (source-traced):** the ADR's Tests line claims this behaviour is tested. The only check is that the `RUN` text contains two substrings. If the `if [ "$model" != - ]` block moved outside `if [ "$cred" = 1 ]`, the assertions would still pass.
  - I ran the extracted `RUN` under bash with a fake `claude`:
    - credential and URL: both variables set, and the token redacted in `result.txt`;
    - credential with `-`: neither set;
    - no credential with a URL: neither set.

    So the code is correct today; only the guard is missing.
- **Fix:** add a test that runs `RUN` under bash with the paths substituted and a fake `claude` that prints the two variables. Assert all three cases. It should go red if the block moves.

## Design questions (for the owner, not findings)

- **The model URL applies to every agent, not just gateway-only ones.** The addendum is motivated by gateway-only agents, but the switch keys on whether the job has a credential, not on the agent's profile. Once `AC_JOB_MODEL_URL` is set, two things change:
  - On an agent with the base allowlist, a credentialed job stops using its own login. Its model calls are then refused by the proxy, unless the endpoint is also allowlisted.
  - Any `jobs:write` holder's credential goes to LEL's gateway as a Bearer header. ADR-028 calls the credential opaque and gives a GitHub-style token as one possible use.

  Should the URL apply only when the agent's profiles include `gateway`, or only when the submit opts in?
- **The operator rule is not enforced.** "URL host:port = the profile's endpoint" is never checked, and a mismatch only shows up as failed jobs and `egress_deny` in the witness. Should the gateway check it at startup, or should doctor?

## Optional improvements

- `untrusted-run.sh:59` creates the launcher token without `--expires`, so it never expires. If the script is SIGKILLed, the token outlives the run. Adding `--expires 1h` fixes that.
- `untrusted-run.sh:71`: `mktemp -u` followed by `mkfifo` in `/tmp` can race. `mktemp -d` and a FIFO inside that directory avoids it.
- `untrusted-run.sh:145`: `grep "^egress_allow $ENDPOINT "` treats the dots in the endpoint as regex wildcards. `grep -F`, or escaping the dots, fixes that.
- `main.rs:136`: the `/// The job start gate…` doc comment now sits on `model_url()`, so `limits()` has lost its doc.

## Checks performed

| Check | Result |
|---|---|
| `cargo fmt --all --check` | **passed** |
| `scripts/ci-local.sh scripts` | **passed** ("16 files pass"), but this host has no dash, so `sh -n` ran as bash, which is laxer. I read `untrusted-run.sh` by hand and found no bashisms. |
| `cargo clippy` and `cargo test` (`scripts/ci-local.sh rust`) | **not run.** The sandbox blocks github.com (pinned rusty_mill) and static.crates.io (`uuid 1.28.0`), and `~/.cargo` is read-only. With a copied cache in offline mode the build still stopped on the missing `uuid`. These are unconfirmed. |
| New `unwrap`/`expect` outside tests | none |
| I/O in `ac-domain` | none added |
| Runner `RUN` probe (bash, fake `claude`) | **executed**; the behaviour matches the ADR |
| `ModelUrl` hostile-input probe | **executed**; this is finding 3 |
| Trap exit-status probe (`bash --posix`) | **executed**; this is finding 2 |
| New tests at the base SHA | the model tests use `ModelUrl` and the new `start` signature, so they cannot compile at base. `the_launch_contract_end_to_end_over_http` tests behaviour that already existed; it is a contract test, so it guards no change in this PR. |

## Validation gaps (need the real host)

- `sudo scripts/untrusted-run.sh` on BaileyServ, with and without `AC_JOB_MODEL_URL`. It should confirm three things:
  - that Claude Code uses `ANTHROPIC_AUTH_TOKEN` and `ANTHROPIC_BASE_URL` over any existing login;
  - that the credential appears in no workspace file, including the agent's `$HOME/.claude*`;
  - that the file under `/dev/shm` is gone after each kind of end.
- That LEL's gateway accepts the Bearer credential at `$ANTHROPIC_BASE_URL/v1/messages`, and that the witness counts those calls under `egress_allow <endpoint>`.

## Verdict: **changes required**
