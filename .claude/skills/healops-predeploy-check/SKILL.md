---
name: healops-predeploy-check
description: Pre-deployment readiness check for HealOps or a HealOps-monitored service — review the change set, run the required tests and confirm staging and production health through the HealOps MCP tools. Use before merging, deploying or promoting ("배포 전 점검", "is this ready to deploy?", "pre-deploy check").
---

# HealOps pre-deployment check

This skill **checks** readiness. It never deploys, merges, pushes, promotes, restarts or runs
`scripts/staging_rollout.py`. Those need explicit user approval outside this skill.

## 1. Change set

1. `git status --short` and `git log --oneline main..HEAD` (or the branch the user names).
2. `git diff --stat main...HEAD`, then read the diff for risky areas:
   - Docker socket mounts, published ports other than `127.0.0.1:` and new privileged settings
     in `deploy/*.yml`;
   - authentication (`require`, `admin`, `worker`, `agent` dependencies) and new endpoints;
   - DB models without an Alembic migration in `backend/alembic/versions/`;
   - for PW3 candidates, Flyway migration or deployment file paths (these are not rolled back).
3. Run `git diff --cached --check` and look for staged `.env`, keys, `*.db` or logs. Flag any.

## 2. Tests

Run the verification list from `AGENTS.md` (ruff, pytest for backend/worker/executor/mcp-server,
frontend build and tests, `docker compose ... config --quiet`). Report each command as
pass/fail with the failing test names. Do not edit code to make tests pass inside this skill.
If a failure also occurs on the base branch, label it pre-existing and verify that claim.

## 3. Runtime state (read-only)

Using the `healops` MCP tools:

1. `list_monitored_services`: any service not `healthy`, or `monitor_online` false?
2. `list_incidents` with `open_only=true`: any open incident is a **blocker** unless the user
   says the deploy is its fix.
3. For a registered staging service (e.g. a PW3 staging container), `get_service_health`.
   If staging is not registered with HealOps, say that and, only if the user agrees, check the
   loopback staging endpoint with a single `curl -fsS http://127.0.0.1:18080/actuator/health`.

## Output format

Reply in the user's language:

```
판정 / Verdict: READY | READY WITH RISKS | NOT READY
변경 사항 / Changes: <commits, files, notable risks>
테스트 / Tests: <command → pass/fail>
스테이징·운영 상태 / Runtime: <services, open incidents, staging health>
차단 요인 / Blockers: <list or "none">
배포 후 확인 / After deploy: <what to watch in HealOps>
```

`READY` requires: all tests pass (or only verified pre-existing failures), no open incidents on
the target, staging healthy when a staging environment exists, no secrets staged.
