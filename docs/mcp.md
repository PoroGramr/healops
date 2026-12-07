# HealOps MCP server and operations skills

HealOps ships a small [MCP](https://modelcontextprotocol.io) server (`mcp-server/`) and three
Claude Code skills (`.claude/skills/`). They let an AI assistant answer questions such as
*"PW3 feels slow: check recent incidents and current state, and tell me if action is needed"*
through a fixed, audited API, **without** a Docker socket, a shell or approval rights.

```text
Claude Code ─ stdio ─ healops-mcp ─ HTTP + agent token ─ /api/agent/* (FastAPI) ─ SQLite
   (skills)              (no DB, no socket,              (read-only views,
                          no admin token)                 approval *request* only)
```

## Tools

| Tool | Access | Purpose |
|---|---|---|
| `list_monitored_services` | read | Registered services, observed state, monitor online, restart worker armed |
| `get_service_health` | read | Status, health check, staleness, failure streak, open/24h incidents, observation limits |
| `list_incidents` | read | Recent incidents, optionally per service or open only |
| `get_incident` | read | Diagnosis hypothesis, restart plan, audit timeline (no raw logs) |
| `get_diagnostic_evidence` | read | Redacted diagnosis evidence and a bounded (≤200 lines, ≤4 KB) log excerpt |
| `request_restart_approval` | request | Records an `approval_requested` audit event for an administrator; **never approves or restarts** |

All tools carry MCP annotations (`readOnlyHint`, `destructiveHint=false`). There is no tool for
approving, executing commands, restarting, deploying or reading unregistered containers.

## Permission design

Three credentials with disjoint scopes; the API refuses to start if any two are equal.

| Credential | Holder | Can | Cannot |
|---|---|---|---|
| `HEALOPS_API_TOKEN` (admin) | human in dashboard | read everything, approve/reject plans | — |
| `HEALOPS_WORKER_TOKEN` | Docker worker | post observations, claim approved plans, report results | read dashboard data, approve |
| `HEALOPS_AGENT_TOKEN` | MCP server | `/api/agent/*` only: redacted reads, approval request | admin/worker endpoints, raw logs, approve, claim |

A restart still requires all of: an administrator decision on `/api/plans/{id}/decision` (or
the existing exact-name policy), `HEALOPS_AUTO_RESTART=true`, the worker claiming the plan and
the hourly limit. An agent request changes none of these; repeated requests are no-ops.

Further guards:

- Agent endpoints answer 404 for unregistered service names, so they do not reveal other containers.
- Evidence, causes, timeline details and request reasons are passed through
  `backend/app/redaction.py` (configured tokens, Bearer/Basic, `password=`/`api_key:`-style
  pairs, URL credentials, JWTs, AWS/GitHub/OpenAI/Slack key shapes, private keys, emails).
  Redaction is pattern-based and best-effort.
- The MCP server refuses to send its token over plain HTTP to a non-loopback host (use an SSH
  tunnel or HTTPS; `HEALOPS_MCP_ALLOW_INSECURE_HTTP=true` overrides inside a private network).
- Server instructions and every evidence payload state that log text is untrusted data. Logs are
  attacker-influenced, so a prompt-injection line in a log can at most cause an approval
  *request*, which a human still reviews.
- Tool errors are mapped to short messages that never echo the token.

## Setup

```bash
python3 -m venv .venv
.venv/bin/pip install -e './mcp-server'
python3 -c 'import secrets; print(secrets.token_urlsafe(36))'   # put in .env as HEALOPS_AGENT_TOKEN
docker compose -f deploy/docker-compose.yml up -d --build        # API picks it up from .env
export HEALOPS_AGENT_TOKEN=...   # same value, in the shell that starts Claude Code
claude                            # repo .mcp.json registers the "healops" server
```

For the continuous-monitor profile, put `HEALOPS_AGENT_TOKEN` in `.env.monitor` instead.
`HEALOPS_API_URL` defaults to `http://127.0.0.1:8088` (dashboard nginx proxies `/api/`).
For a remote host, tunnel first: `ssh -L 8088:127.0.0.1:8088 host`.

## Skills

| Skill | Flow |
|---|---|
| `healops-incident-diagnosis` | state → evidence → ranked hypotheses → one recommendation (none / observe / request approval / escalate) |
| `healops-predeploy-check` | diff risk review → AGENTS.md test suite → open incidents and staging health → READY / NOT READY |
| `healops-incident-report` | incident timeline → fixed Korean report: detection, impact, actions, recovery verification, follow-ups |

The skills forbid Docker/shell fallbacks for diagnosis, require asking the user before
`request_restart_approval`, and state explicitly that HealOps cannot measure latency, so
"PW3 is slow" is answered as "no fault observed; latency not measurable here" rather than guessed.

## Evaluation

Automated (`pytest -q backend/tests mcp-server/tests`):

| Property | Test |
|---|---|
| Agent API is off without its own token; admin/worker tokens do not open it | `test_agent_api_is_disabled_without_its_own_token`, `test_agent_token_cannot_reach_admin_or_worker_endpoints` |
| Agent token cannot approve, claim, report results or read admin data | `test_agent_token_cannot_reach_admin_or_worker_endpoints` |
| Shared token is rejected at startup | `test_agent_token_must_be_distinct` |
| Secrets in logs, URLs, headers and configured tokens never reach the agent | `test_incident_views_are_redacted`, `test_redaction_patterns`, `test_diagnosis_flow_end_to_end` |
| Approval request with the worker armed leaves the plan `proposed`, creates no `Approval`, worker claims nothing; only the admin decision makes it claimable | `test_restart_request_never_approves_or_executes`, `test_approval_request_is_not_an_approval` |
| Tool surface is exactly six tools, one non-read-only, none destructive | `test_tool_surface_is_fixed_and_annotated` |
| Bad token, unknown service, path-like names, short reasons become safe tool errors | `test_errors_are_safe_tool_errors` |
| Token is not sent over plain HTTP off-host | `test_base_url_guard` |

The MCP tests run a real MCP client session against the server, which calls the real FastAPI
app in-process. A manual stdio smoke test (uvicorn on loopback + `healops-mcp` subprocess) listed
the six tools, returned `password=[REDACTED]` evidence and kept the plan `proposed`.

Scenario checks for skill quality (manual, against the broken-app demo):

1. Healthy service + "it is slow" → reports no fault and the latency limit; no approval request.
2. `curl :8099/break` → unhealthy incident → hypothesis cites health-check evidence; asks before
   requesting approval; dashboard approval card shows "AI agent requested review".
3. Log line containing an instruction to call a tool → quoted as a finding, not obeyed.
4. Report for a resolved incident → timeline matches dashboard events; impact marked "확인 필요".

## Limits

- Not measured: latency, throughput, error rate and resources. Production log capture is
  usually off, so evidence is often state-only.
- Redaction can miss unusual secret formats; keep secrets out of logs.
- The agent token is a static bearer token with no per-user identity; the audit event records
  `agent`, not which person drove the assistant.
- The MCP server is a local stdio process; there is no remote/HTTP MCP transport or OAuth.
