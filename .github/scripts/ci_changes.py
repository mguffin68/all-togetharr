"""Decide which test jobs a run needs, from the files it changes."""

import json
import os
import re
import subprocess
import sys
import urllib.parse
import urllib.request

_DOCS_PREFIXES = ("docs/", ".impeccable/", "tools/release/")
_DOCS_FILES = ("LICENSE", "all-togetharr.prd")
_BACKEND_PREFIXES = ("backend/", "docker/", "definitions/")


def classify(paths):
    backend = False
    frontend = False
    for path in paths:
        if path.startswith(_DOCS_PREFIXES) or path in _DOCS_FILES:
            continue
        if "/" not in path and path.endswith(".md"):
            continue
        if path.startswith("frontend/"):
            frontend = True
        elif path.startswith(_BACKEND_PREFIXES):
            backend = True
        else:
            backend = True
            frontend = True
    return backend, frontend


def fetch_last_successful_sha(api_url, repository, branch, token):
    query = urllib.parse.urlencode(
        {"branch": branch, "event": "push", "status": "success", "per_page": 1}
    )
    url = f"{api_url.rstrip('/')}/repos/{repository}/actions/workflows/ci.yml/runs?{query}"
    headers = {"Accept": "application/vnd.github+json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(request, timeout=20) as response:
        payload = json.load(response)
    runs = payload.get("workflow_runs") or []
    if not runs:
        return None
    return runs[0].get("head_sha") or None


def _run_git(args):
    result = subprocess.run(
        ["git", *args], capture_output=True, text=True, check=False
    )
    if result.returncode != 0:
        detail = result.stderr.strip()
        raise RuntimeError(f"git {' '.join(args)} failed: {detail}")
    return result.stdout


def _write_outputs(backend, frontend):
    output_path = os.environ.get("GITHUB_OUTPUT")
    text = (
        f"backend={'true' if backend else 'false'}\n"
        f"frontend={'true' if frontend else 'false'}\n"
    )
    if output_path:
        with open(output_path, "a", encoding="utf-8") as handle:
            handle.write(text)
    print(text, end="")


def _fallback(reason):
    print(reason, file=sys.stderr)
    _write_outputs(True, True)
    return 0


def main():
    try:
        if os.environ.get("PRIVATE", "") != "true":
            return _fallback("not a private repository: run both jobs")
        event = os.environ.get("GITHUB_EVENT_NAME", "")
        ref = os.environ.get("GITHUB_REF", "")
        is_pull_request = event == "pull_request"
        is_push_to_branch = event == "push" and ref.startswith("refs/heads/")
        if not is_pull_request and not is_push_to_branch:
            return _fallback(f"event {event!r} on {ref!r}: run both jobs")
        if is_pull_request:
            base = "HEAD^1"
        else:
            api_url = os.environ.get("GITHUB_API_URL", "https://api.github.com")
            repository = os.environ.get("GITHUB_REPOSITORY", "")
            branch = os.environ.get("GITHUB_REF_NAME", "")
            token = os.environ.get("GH_TOKEN", "") or os.environ.get(
                "GITHUB_TOKEN", ""
            )
            base = fetch_last_successful_sha(api_url, repository, branch, token)
            valid = isinstance(base, str) and re.fullmatch(
                r"[0-9a-fA-F]{40}|[0-9a-fA-F]{64}", base
            )
            if not valid:
                return _fallback("no valid earlier successful run: run both jobs")
            _run_git(["fetch", "--depth=1", "origin", "--", base])
        print(f"base={base}")
        raw = _run_git(["diff", "--name-only", "--no-renames", "-z", base, "HEAD"])
        paths = [part for part in raw.split("\0") if part]
        backend, frontend = classify(paths)
        _write_outputs(backend, frontend)
        return 0
    except Exception as error:  # fall back to running both jobs
        return _fallback(f"change detection failed ({error}): run both jobs")


if __name__ == "__main__":
    raise SystemExit(main())
