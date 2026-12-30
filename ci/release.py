"""Plan GHCR builds. Published image indexes are the durable update state."""
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

UPSTREAM = "https://api.github.com/repos/tailscale/tailscale"
VERSION = "org.opencontainers.image.version"
REVISION = "org.opencontainers.image.revision"
SNAPSHOT = "io.github.lamgc.tailscale-derper.snapshot"


def ghcr_image(owner):
    return f"ghcr.io/{owner.lower()}/tailscale-derper"


def github(path):
    headers = {"Accept": "application/vnd.github+json"}
    if token := os.getenv("GH_TOKEN"):
        headers["Authorization"] = f"Bearer {token}"
    with urlopen(Request(f"{UPSTREAM}/{path}", headers=headers), timeout=30) as response:
        return json.load(response)


def module(ref):
    # Dockerfile needs the canonical Go module directory, even for a commit.
    url = f"https://proxy.golang.org/tailscale.com/@v/{ref}.info"
    for attempt in range(1, 4):
        try:
            with urlopen(url, timeout=30) as response:
                data = json.load(response)
            break
        except (OSError, HTTPError) as error:
            if isinstance(error, HTTPError):
                transient = error.code in (408, 429, 500, 502, 503, 504)
            else:
                reason = error.reason if isinstance(error, URLError) else error
                transient = isinstance(reason, (TimeoutError, ConnectionError))
            if not transient or attempt == 3:
                raise RuntimeError(f"Go module lookup failed for {ref} ({url}): {error}") from error
            print(f"Go module lookup {attempt}/3 failed for {ref} ({url}): {error}; retrying",
                  file=sys.stderr, flush=True)
            time.sleep(2 ** (attempt - 1))
    version, sha = data["Version"], data["Origin"]["Hash"]
    if not re.fullmatch(r"v\d+\.\d+\.\d+[-.a-zA-Z0-9]*", version) or not re.fullmatch(r"[a-f0-9]{40}", sha):
        raise ValueError("Invalid Go module metadata")
    if ref != (version if ref.startswith("v") else sha):
        raise ValueError(f"Go module does not match {ref}")
    return version, sha


def published(image, tag):
    result = subprocess.run(["docker", "buildx", "imagetools", "inspect", "--raw", f"{image}:{tag}"],
                            text=True, capture_output=True, timeout=60)
    if result.returncode:
        # A failed login, rate limit or network error must not trigger a republish.
        if result.stderr.strip().endswith(f"{image}:{tag}: not found"):
            return None
        raise RuntimeError(result.stderr)
    return json.loads(result.stdout).get("annotations", {})


def stable_state(image):
    release = github("releases/latest")
    tag = release["tag_name"]
    if release["draft"] or release["prerelease"] or not re.fullmatch(r"v\d+\.\d+\.\d+", tag):
        raise ValueError(f"Expected a stable Tailscale release, got {tag}")

    latest = published(image, "latest") or {}
    missing = published(image, tag) is None
    return tag, latest.get(VERSION) != tag, missing


def build(image, channel, ref, floating, snapshot, add_snapshot):
    version, sha = module(ref)
    tags = [floating, snapshot] if add_snapshot else [floating]
    return dict(channel=channel, version=version, sha=sha, snapshot=snapshot,
                tags=",".join(f"{image}:{t}" for t in tags))


def plan_stable(image, event, state):
    tag, changed, missing = state
    if changed or missing or event in ("push", "workflow_dispatch"):
        # A repository update can refresh latest, but never move a version tag.
        return [build(image, "stable", tag, "latest", tag, missing)]
    return []


def plan_main(image, day):
    head = github("commits/main")["sha"]
    if not re.fullmatch(r"[0-9a-f]{40}", head):
        raise ValueError("Invalid upstream main SHA")
    current = published(image, "main") or {}
    if current.get(REVISION) == head:
        return []
    snapshot = f"main-{day}"
    return [build(image, "main", head, "main", snapshot, published(image, snapshot) is None)]


def emit(key, value):
    with open(os.environ["GITHUB_OUTPUT"], "a") as out:
        print(f"{key}={json.dumps(value, separators=(',', ':'))}", file=out)


if __name__ == "__main__":
    image = ghcr_image(os.environ["GITHUB_REPOSITORY_OWNER"])
    command, = sys.argv[1:]
    if command == "stable-state":
        state = stable_state(image)
        emit("state", state)
        emit("check-main", state[1] or state[2])
    else:
        if command == "stable":
            jobs = plan_stable(image, os.environ["GITHUB_EVENT_NAME"], json.loads(os.environ["STABLE_STATE"]))
        elif command == "main":
            jobs = plan_main(image, datetime.now(timezone.utc).strftime("%Y%m%d"))
        else:
            raise SystemExit(f"Unknown release planning command: {command}")
        print(json.dumps(jobs, indent=2) if jobs else "Up to date. No images to publish.")
        emit("jobs", jobs)
