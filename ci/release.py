"""Plan GHCR builds. Published image indexes are the durable update state."""
import json
import os
import re
import subprocess
from datetime import datetime, timezone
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
    with urlopen(f"https://proxy.golang.org/tailscale.com/@v/{ref}.info", timeout=30) as response:
        data = json.load(response)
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


def plan(image, event, friday, day):
    release = github("releases/latest")
    tag = release["tag_name"]
    if release["draft"] or release["prerelease"] or not re.fullmatch(r"v\d+\.\d+\.\d+", tag):
        raise ValueError(f"Expected a stable Tailscale release, got {tag}")

    latest = published(image, "latest") or {}
    missing = published(image, tag) is None
    changed = latest.get(VERSION) != tag
    jobs = []

    def build(channel, ref, floating, snapshot, add_snapshot):
        version, sha = module(ref)
        tags = [floating, snapshot] if add_snapshot else [floating]
        jobs.append(dict(channel=channel, version=version, sha=sha, snapshot=snapshot,
                         tags=",".join(f"{image}:{t}" for t in tags)))

    if changed or missing or event in ("push", "workflow_dispatch"):
        # A repository update can refresh latest, but never move a version tag.
        build("stable", tag, "latest", tag, missing)

    if changed or missing or friday or event == "workflow_dispatch":
        head = github("commits/main")["sha"]
        if not re.fullmatch(r"[0-9a-f]{40}", head):
            raise ValueError("Invalid upstream main SHA")
        current = published(image, "main") or {}
        if current.get(REVISION) != head:
            snapshot = f"main-{day}"
            build("main", head, "main", snapshot, published(image, snapshot) is None)
    return jobs


if __name__ == "__main__":
    day = datetime.now(timezone.utc).strftime("%Y%m%d")
    image = ghcr_image(os.environ["GITHUB_REPOSITORY_OWNER"])
    jobs = plan(image, os.environ["GITHUB_EVENT_NAME"], os.environ["FRIDAY"] == "true", day)
    print(json.dumps(jobs, indent=2) if jobs else "Up to date. No images to publish.")
    with open(os.environ["GITHUB_OUTPUT"], "a") as out:
        print("jobs=" + json.dumps(jobs, separators=(",", ":")), file=out)
