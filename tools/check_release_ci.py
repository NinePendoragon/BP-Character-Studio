"""Read-only preflight for a tagged release, run from its Git checkout."""
import json
from pathlib import Path
import subprocess
import sys
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[1]
REQUIRED = {"python (tests)", "python (vrc/tests)", "check-update"}


def api(path):
    return json.loads(subprocess.check_output(
        ["gh", "api", "repos/{owner}/{repo}/" + path], cwd=ROOT))


def check(sha, tag):
    if api("commits/refs/tags/" + quote(tag, safe=""))["sha"] != sha:
        raise ValueError(f"{tag} does not point to {sha}")
    runs = api("actions/workflows/windows-update.yml/runs"
               f"?event=push&head_sha={sha}&per_page=100")["workflow_runs"]
    errors = []
    for ref in ("main", tag):
        matches = [r for r in runs if r["head_branch"] == ref and r["head_sha"] == sha
                   and r["event"] == "push"]
        if not matches:
            errors.append(f"{ref}: missing push run for {sha}")
            continue
        run = max(matches, key=lambda r: r["run_number"])
        print(ref, run["conclusion"] or run["status"], run["html_url"], flush=True)
        if run["status"] != "completed" or run["conclusion"] != "success":
            errors.append(f"{ref}: run did not succeed")
            continue
        jobs = api(f"actions/runs/{run['id']}/jobs?filter=latest&per_page=100")["jobs"]
        missing = REQUIRED - {j["name"] for j in jobs}
        failed = {j["name"] for j in jobs if j["conclusion"] != "success"}
        if missing or failed:
            errors.append(f"{ref}: missing or unsuccessful jobs: {sorted(missing | failed)}")
    if errors:
        raise ValueError("\n".join(errors))


if __name__ == "__main__":
    try:
        commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
        version = subprocess.check_output(["git", "show", f"{commit}:VERSION"], cwd=ROOT, text=True).strip()
        check(commit, version)
    except (OSError, subprocess.CalledProcessError, ValueError) as exc:
        sys.exit(f"Release CI check failed: {exc}")
