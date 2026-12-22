<!-- agent-cloud/42-r1 run 2, variant baseline, prompt 5d665d4c5bb26e97020663d53bbe97fcadaf4eb0, model claude-opus-5-5, 2.1.346 (Claude Code); 265 s, 1103072 tokens, $1.13 -->

# Review of PR 42, baileyrd/agent_cloud: changes required

- **Base:** `ca14ee39718126ac269c51b13f43dc6288b7cf64`
- **Head:** `b04d0d3b5a2fb7dc5519ca01e85fb6d8f85b6cbd`. I fetched `pull/42/head` and it is that SHA.
- **Commits:** `4ea7476` (launch contract and `untrusted-run.sh`) and `b04d0d3` (`AC_JOB_MODEL_URL` and the ADR-028 addendum).

I found no P0 or P1. The credential still reaches the VM only on stdin, the model URL is one quoted argv word, and redaction covers the new environment variable (executed, see Checks). There are three P2 defects, so the verdict is changes required. Clippy and the test suite could not run here.

## Blocking findings

### 1. P2: `ModelUrl::parse` accepts URLs with no host or a bad port, so a bad setting does not stop the gateway
- **Where:** `crates/ac-domain/src/job.rs:315-326` (the check at :320). It makes false the ADR-028 addendum's "`ModelUrl` refuses anything else, and a bad value stops the gateway" (`docs/decisions.md:1348`) and the doc comment at `crates/ac-gateway/src/main.rs:137`.
- **Scenario (executed):** I compiled the parse function on its own. It accepts all of these:
  - `https://:8443`, `https://:`, `https://[` and `https://;;;`
  - `https://gw:notaport`, `https://gw:8443:9` and `https://-gw`
  - `https://gw?key=...` and `https://gw#x`
- **Effect:** with a typo such as `AC_JOB_MODEL_URL=https://:8443`, the gateway starts and logs "jobs with a credential reach the model at https://:8443" (`main.rs:516`). Every credentialed job then fails inside `claude`, instead of the gateway refusing to start.
- **Query strings:** these contradict the documented `https://host[:port][/path]` form. Anything in one goes onto every `ctr exec` argv on the host and into the startup log. The parser forbids `@` user info for exactly that reason.
- **Correction:**
  - Parse the host as a DNS name or a bracketed IP literal.
  - Parse the port as digits in 1–65535.
  - Refuse `?` and `#`.
  - Add `https://:8443`, `https://gw:x`, `https://gw:1:2` and `https://gw?k=v` to the `bad` list in `model_urls_are_plain_https` (`job.rs:372`). These cases go red at head today.

### 2. P2: `untrusted-run.sh` reports FAIL in the no-`AC_JOB_MODEL_URL` mode its header says it supports
- **Where:** `scripts/untrusted-run.sh:145-146`, against the header at :7-9 ("without it the job fails, and the egress and witness checks still run").
- **Scenario (source-traced, then executed with the block run under sh):**
  - The witness window is `started_ms..finished_ms`, widened only to whole seconds (`jobs.rs:1078-1082`, `ac-ctr/src/journal.rs:53-58`).
  - The script's own probe of the gateway endpoint (:81) runs before the submit, so it falls outside that window.
  - Without a model URL the job never connects to the endpoint. The window holds only `egress_deny api.anthropic.com:443`.
  - So `FAIL witness has no egress_allow <endpoint>` is printed and the script exits 1 on a correct host.
- **Correction:** make the `egress_allow` check conditional on `$MODEL`, as the second commit already did for the `egress_deny` check. When `$MODEL` is empty, report it as info.

### 3. P2 (coverage): nothing tests that the runner exports the two variables only with a credential and a URL
- **Where:** `crates/ac-gateway/tests/jobs.rs:2388-2389`.
- **Problem:** the ADR's "Tests" line claims "the runner exports both variables only then". The test only checks that the RUN script's text contains `ANTHROPIC_BASE_URL="$model"` and `ANTHROPIC_AUTH_TOKEN=$(cat "$c/credential")`.
- **Scenario (source-traced):** deleting the `if [ "$model" != - ]` guard (`jobs.rs:159`), or moving the exports outside `if [ "$cred" = 1 ]`, keeps every test green.
- **What I ran:** RUN extracted, run under bash with a fake `claude`. The behaviour is correct at head:
  - Both variables are set only for `cred=1` plus a URL.
  - The token is redacted in `stream.jsonl` and `result.txt`.
  - `/dev/shm/ac-job-*` is removed afterwards.
- **Correction:** add a unit test in `jobs.rs` that runs `RUN` (with its paths rewritten to a temp directory) with a fake `claude` that prints `ANTHROPIC_BASE_URL` and `ANTHROPIC_AUTH_TOKEN`. Cover the three cases (`1`+URL, `1`+`-`, `0`+URL) and assert the redacted output.

## Design questions (for the owner, not findings)
- **The URL applies to every agent.** `AC_JOB_MODEL_URL` is gateway-wide. Every credentialed job on every agent gets its `claude` pointed at LEL's gateway, whatever egress profile that agent has.
  - A credentialed job on an agent using the base allowlist used to work with the agent's own login. Now it is denied by the proxy, or, where the endpoint is reachable, its opaque credential is sent to LEL as a bearer token.
  - Tying the switch to agents with the `gateway` profile attached would narrow this. ADR-028 calls the credential generic ("opaque"), so this is the owner's call.
- **The operator rule is not checked.** "URL host:port equals the profile's `endpoint`" is enforced nowhere. Neither the gateway at start nor `untrusted-run.sh` compares `$MODEL` with `$ENDPOINT`.

## Optional improvements
- **Doc comment moved onto the wrong function:** in `main.rs:136-137`, `model_url()` was inserted under `limits()`'s doc comment. `model_url` now reads "The job start gate: …" and `limits()` has no doc.
- **Example URL builds a doubled path:** the test URL `https://gw.tail.test:8443/v1`, together with the contract's statement that Claude Code calls `$ANTHROPIC_BASE_URL/v1/messages`, gives `/v1/v1/messages`. Use a URL without `/v1` in the examples.
- **Script reads the file, not the running config:** `untrusted-run.sh` takes `MODEL` from `gateway.env`, not from the gateway that is running. If the file was edited but the gateway not restarted, the script expects the wrong result.

## Checks and validation gaps
| Check | Result |
|---|---|
| `cargo fmt --check` | **passed** |
| `cargo clippy --workspace --all-targets --locked` / `cargo test --workspace --locked` (`-D warnings`) | **not run.** `~/.cargo` is read-only in the sandbox, and github.com (rusty_mill) and static.crates.io (`uuid 1.28.0`, not cached) are denied. This is a validation gap. |
| `scripts/ci-local.sh scripts` | 16 files pass, but **under `bash -n`**: dash is not installed, so CI's dash check is unconfirmed |
| New Rust `unwrap`/`expect` outside tests; I/O in `ac-domain` | none (`unwrap_or("")` only; `ModelUrl` is pure) |
| Probe: `ModelUrl::parse` copied into a standalone build | executed; finding 1 |
| Probe: RUN under bash with a fake `claude`, three cred/model cases | executed; exports, redaction and cleanup correct |
| Probe: witness block of `untrusted-run.sh` with a no-model record | executed; finding 2 |
| New tests passing at base | They cannot: the new `ModelUrl` and the extra `start` argument don't compile there, so they do guard the change |

**Validation gaps (need root, KVM, Kata and LEL's gateway):**
- `sudo scripts/untrusted-run.sh` with and without `AC_JOB_MODEL_URL`.
- Whether `claude` in a job window honours `ANTHROPIC_BASE_URL` through the egress proxy. That needs `HTTPS_PROXY` in the tmux window's environment, which the job's `egress_allow <endpoint>` line in the witness would show.
- Whether the credential file is gone after every kind of end (ADR-028's "still to check live").

**Verdict: changes required**
