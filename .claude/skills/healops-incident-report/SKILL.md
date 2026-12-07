---
name: healops-incident-report
description: Write a factual post-incident report from HealOps incident data in a fixed format — detection time, impact, actions, recovery verification and follow-ups. Use when asked for an incident report, postmortem or 장애 보고서 for a HealOps incident id or a service's recent outage.
---

# HealOps incident report

Build the report only from HealOps MCP tool output and what the user tells you. Mark anything
else as unknown. Never invent times, user impact numbers or actions.

## Gather

1. Identify the incident: use the id the user gives, or `list_incidents` for the service and
   confirm which one with the user if more than one matches.
2. `get_incident` → status, diagnosis, plan, timeline.
3. `get_diagnostic_evidence` → observed state, exit code, redacted evidence. Quote at most a few
   short log lines; never include anything resembling a credential.
4. `get_service_health` → whether the service is healthy **now**.

## Interpret the timeline

| event kind | meaning |
|---|---|
| `detected` | HealOps first observed the fault (start of detection, not necessarily onset) |
| `diagnosed` | diagnosis hypothesis stored |
| `approval_requested` | an agent asked an administrator to review the restart plan |
| `approved` / `auto_approved` / `rejected` | human or policy decision |
| `repairing` | worker claimed the restart |
| `verified` / `verification_failed` | post-restart health check result |
| `recovered` / `superseded` | became healthy without a HealOps restart / replaced by a healthy container |
| `circuit_open` / `execution_timeout` | safety limit stopped further action |
| `patch_queued` / `patch_started` | code fix job queued / taken by the patcher |
| `patch_pr_opened` / `patch_validated` / `patch_failed` | PR opened (link in `code_patch`) / tests passed but not published / no patch |
| `patch_skipped` / `patch_cancelled` | gate refused a code fix (reason in detail) / admin cancelled |

Time to detect is unknown unless the user supplies the real onset. Time to recover is from
`detected` to `verified`, `recovered` or `superseded`.

## Report format

Write in the user's language. Use this exact structure:

```
# 장애 보고서: <service> — Incident #<id>

| 항목 | 내용 |
|---|---|
| 서비스 | <service> (<image>) |
| 상태 | <resolved/failed/open> |
| 감지 시각 | <detected timestamp, UTC> |
| 복구 시각 | <timestamp or "미복구"> |
| 감지→복구 | <duration or "-"> |
| 조치 주체 | <none / administrator / policy> |

## 요약
<2–3 sentences: what failed, how it was handled, current state>

## 영향
<Observed only: container status/health, duration. User-facing impact: "확인 필요" unless the
user provided it.>

## 타임라인
<UTC time — event — detail, from the HealOps timeline>

## 원인
- 관측 사실: …
- 원인 가설: … (provider, confidence) — 확정되지 않은 경우 "가설"로 표시

## 조치
<what was done, by whom, and the approval path; say explicitly if no restart was executed>

## 복구 확인
<verification events plus current get_service_health result and time checked>

## 후속 조치
- [ ] <owner?> <action> — e.g. root-cause fix, alert, test, runbook update

## 한계
<HealOps-only data; no latency metrics; logs redacted/possibly disabled>
```

If the incident is still open, title it `장애 보고서(진행 중)` and keep the recovery fields empty.
