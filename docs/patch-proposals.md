# Incident → code patch → isolated tests → pull request

HealOps can turn an application crash into a **reviewable pull request**. It never merges, pushes to a default branch or deploys. A human merges, and the target repository's own CI/CD decides what happens after that.

```text
worker observes fault ─▶ API incident + diagnosis
                           │  gates: HEALOPS_AUTO_PATCH, HEALOPS_PATCH_SERVICES,
                           │  stack trace in logs, same-error dedup, daily limit
                           ▼
                        PatchJob (queued) ◀─ or admin "Request code fix"
                           │  HEALOPS_PATCHER_TOKEN, lease
                           ▼
healops-patcher (host) ─▶ propose_patch(): temp worktree → Codex container → allowlist check
                           → networkless test container → [PW3 staging] → push healops/incident-N
                           → gh pr create ─▶ result (PR URL, diff, test output) ─▶ dashboard/MCP
```

**Gates.** Automatic queueing needs `HEALOPS_AUTO_PATCH=true` and the service in `HEALOPS_PATCH_SERVICES` (which must also be in the monitor allowlist). The incident's captured logs must contain an exception or stack trace; health-check-only faults are skipped with a `patch_skipped` event. A job is not queued if a job for the same error signature (last exception line with numbers/ids/quoted values removed) is queued, running or has an open PR within 7 days, or after `HEALOPS_PATCH_DAILY_LIMIT` jobs per service per 24 h. An administrator can queue one manually from the incident page (same evidence/dedup/limit gates) and cancel a queued job. A running job whose patcher disappears fails after `HEALOPS_PATCH_LEASE_MINUTES` (60) and is not retried. Queueing or a PR never changes the incident status or any restart plan.

**Data to the model.** The patcher receives the diagnosis cause and at most 2,500 characters of the log tail, **redacted** by `app/redaction.py`, as five 500-character items marked as untrusted data. Diff, test output and errors are redacted again before storage.

**Running the patcher.** It needs Docker, the clean target checkout, `gh` authenticated to the target repo, and Codex auth, so it runs on the host, not in Compose:

```bash
.venv/bin/pip install -e ./backend
cp deploy/patch-policy.example.json ~/healops-patch-policy.json   # fill in, keep outside the repo
export HEALOPS_PATCHER_TOKEN=...    # same value as in the API env file; distinct from other tokens
export HEALOPS_PATCH_POLICY_FILE=~/healops-patch-policy.json
export HEALOPS_API_URL=http://127.0.0.1:8088   # https, or loopback/SSH tunnel only
.venv/bin/healops-patcher           # --once to process a single job
```

`"publish": false` (default) stops after tests and records `validated` with the diff; set `true` to push `healops/incident-<id>` and open the PR. Services absent from the policy file fail their jobs.

**Verification status.** Automated tests cover gates, dedup/limits, token scopes, redaction, lease expiry, and an end-to-end path from a worker observation through the real worktree/allowlist code to a branch pushed to a local bare remote and a recorded PR URL (Docker/Codex/`gh` replaced by fakes). The individual Codex container and PW3 staging steps were exercised earlier (below). **The wired loop has not yet run with real Codex against a real repository or opened a real GitHub PR.** PW3 production does not capture logs, so its health-check incidents are never patched automatically.

## Patch runner internals

`backend/app/patches.py` is called by the patcher for queued incident jobs (or directly). It creates a temporary Git worktree, checks an exact file allowlist, runs Codex once with a timeout, rejects unregistered paths and symlinks, tests changed code in a separate networkless read-only Docker container using a preloaded image digest and fixed argv, and optionally pushes a branch and opens a GitHub PR. It never merges a PR or deploys a container. Local unit tests cover path rejection, worktree isolation, local-remote push and mocked PR creation. **No actual GitHub PR has been created by HealOps yet.**

The host's native Codex `workspace-write` mode failed: bubblewrap could not use Linux user namespaces and patch writing failed despite CLI exit 0. The adapter now runs Codex in a **separate ephemeral Docker container**, non-root, without the Docker socket, with a read-only filesystem, dropped capabilities, resource caps and only the temporary worktree and Git metadata mounted. Codex runs without an *inner* sandbox because the container is its sandbox. The user's existing Codex OAuth file is mounted read-only for model access. Its contents remain readable to a compromised process **inside that network-enabled job**; this residual credential-exfiltration risk was explicitly accepted for this host. Use a dedicated, limited credential if available. Never pass production `.env`, host home or Docker socket to the patch job.

The containerized adapter was exercised with **real Codex inference** on a disposable Git fixture: it changed `BUG = True` to `BUG = False` only within an allowlisted file, passed a test in a second Docker container with `--network none`, and returned a validated diff. `publish=False` ensured no GitHub write. The runner image is built from `patch-runner/Dockerfile` and pinned by its local SHA256 image ID in the policy; the separate test image must also be preinstalled and pinned by digest.

The optional `stage_pw3=True` policy was also exercised on a **separate tracked-only clone** of PW3 with an intentionally failing Java JUnit fixture. Codex changed only the registered Java source file; the networkless JDK 17/Playwright runner passed the full Gradle suite and exported a JAR. That JAR was built into a candidate image and promoted to the isolated PW3 staging stack after Actuator/page checks. The real PW3 repository and production app were not patched by this test, and `publish=False` created no PR. Migration/deployment files cannot be registered in this mode.

Automatic PR merging and direct pushes to a default branch are intentionally not implemented: for PW3, a push to `main` triggers production deployment, so an unreviewed LLM change would go straight to production. PW3 production does not capture logs; healthcheck-only evidence cannot justify an autonomous source fix. The PW3 Actions deploy workflow now backs up and health-verifies image/env/Compose rollback on a failed promotion, but its failure path has been exercised in offline tests and isolated staging, **not by deliberately breaking production**. Required before unattended promotion: CI review on the PR, artifact provenance and a human merge decision. An LLM-generated command is never forwarded to a shell outside the isolated Codex job.
