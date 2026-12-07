"""healops-patcher: host process that turns queued incident patch jobs into pull requests.

It is deliberately separate from the API: it needs Docker (for the isolated Codex and test
containers), the target Git checkout and GitHub credentials, none of which the API may hold.
It talks to the API only with HEALOPS_PATCHER_TOKEN and acts only on services listed in its
local policy file. It never merges, pushes to the default branch or deploys.

Policy file (HEALOPS_PATCH_POLICY_FILE, JSON), one entry per registered service::

    {"pw3-app": {"repository": "/srv/pw3", "github_repo": "owner/pw3",
                 "allowed_files": ["src/main/java/..."], "test_image": "sha256:...",
                 "test_command": ["/runner/run-pw3-tests.sh"], "codex_image": "sha256:...",
                 "codex_auth": "/home/me/.codex/auth.json", "timeout": 600,
                 "stage_pw3": true, "publish": true}}
"""

import argparse
import ipaddress
import json
import os
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from app.patches import PatchPolicy, propose_patch


def load_policies(path: Path) -> dict[str, tuple[PatchPolicy, bool]]:
    raw = json.loads(path.read_text())
    if not isinstance(raw, dict) or not raw:
        raise ValueError("Patch policy file must map service names to policies")
    policies = {}
    for service, entry in raw.items():
        policy = PatchPolicy(
            repository=Path(entry["repository"]),
            github_repo=entry["github_repo"],
            allowed_files=frozenset(entry["allowed_files"]),
            test_image=entry["test_image"],
            test_command=tuple(entry["test_command"]),
            codex_image=entry["codex_image"],
            codex_auth=Path(entry["codex_auth"]),
            timeout=int(entry.get("timeout", 180)),
            stage_pw3=bool(entry.get("stage_pw3", False)),
        )
        policy.validate()
        policies[service] = (policy, entry.get("publish") is True)
    return policies


def check_api_url(url: str) -> str:
    parts = urlsplit(url)
    if parts.scheme == "https":
        return url.rstrip("/")
    host = parts.hostname or ""
    try:
        loopback = ipaddress.ip_address(host).is_loopback
    except ValueError:
        loopback = host == "localhost"
    if parts.scheme != "http" or not loopback:
        raise ValueError("HEALOPS_API_URL must be https or http on loopback (use an SSH tunnel)")
    return url.rstrip("/")


def run_once(client: httpx.Client, policies: dict[str, tuple[PatchPolicy, bool]], runner=None):
    """Claim and process one job. Returns the reported result, or None when idle."""
    runner = runner or propose_patch
    response = client.post("/api/patcher/claim")
    response.raise_for_status()
    job = response.json()["job"]
    if job is None:
        return None
    entry = policies.get(job["service"])
    if entry is None:
        result = {"outcome": "failed", "error": "No local patch policy for this service"}
    else:
        policy, publish = entry
        try:
            out = runner(policy, job["incident_id"], job["cause"], job["evidence"], publish=publish)
            result = {
                "outcome": "pr_opened" if out.get("published") else "validated",
                "branch": f"healops/incident-{job['incident_id']}",
                "pr_url": out.get("pr_url", ""),
                "files": out.get("files", []),
                "diff": out.get("diff", "")[:20000],
                "test_output": out.get("test_output", "")[-4000:],
            }
        except Exception as exc:  # report every failure; never retry blindly
            result = {"outcome": "failed", "error": f"{type(exc).__name__}: {exc}"[:2000]}
    client.post(f"/api/patcher/jobs/{job['id']}/result", json=result).raise_for_status()
    return result


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--once", action="store_true", help="process at most one job and exit")
    parser.add_argument("--interval", type=float, default=15.0)
    args = parser.parse_args(argv)
    try:
        token = os.environ["HEALOPS_PATCHER_TOKEN"]
        base = check_api_url(os.environ.get("HEALOPS_API_URL", "http://127.0.0.1:8088"))
        policies = load_policies(Path(os.environ["HEALOPS_PATCH_POLICY_FILE"]))
    except (KeyError, ValueError, OSError) as exc:
        print(f"healops-patcher: configuration error: {exc}", file=sys.stderr)
        raise SystemExit(2) from None
    headers = {"Authorization": f"Bearer {token}"}
    with httpx.Client(base_url=base, headers=headers, timeout=30.0) as client:
        while True:
            try:
                result = run_once(client, policies)
                if result:
                    print(f"healops-patcher: job finished: {result['outcome']}", flush=True)
            except httpx.HTTPError as exc:
                print(f"healops-patcher: API error: {type(exc).__name__}", file=sys.stderr)
                result = None
            if args.once:
                return
            if result is None:
                time.sleep(args.interval)


if __name__ == "__main__":
    main()
