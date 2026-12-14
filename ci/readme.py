"""Render only the image table in each README, using the published GHCR indexes."""
import os
from pathlib import Path
import re

from ci.release import REVISION, SNAPSHOT, VERSION, ghcr_image, published

START = "<!-- ghcr-tags:start -->"
END = "<!-- ghcr-tags:end -->"
HEADERS = {
    "README.md": "| Image | Tailscale commit |",
    "README.zh.md": "| 镜像 | Tailscale 提交 |",
}


def image_rows(image):
    rows = []
    for channel, pattern in (("latest", r"v\d+\.\d+\.\d+"), ("main", r"main-\d{8}")):
        current = published(image, channel) or {}
        snapshot = current.get(SNAPSHOT, "")
        if not re.fullmatch(pattern, snapshot):
            raise ValueError(f"Missing or invalid snapshot on {image}:{channel}")
        # A second main build on the same UTC day keeps the first snapshot.
        fixed = published(image, snapshot) or {}
        for tag, annotations in ((channel, current), (snapshot, fixed)):
            sha = annotations.get(REVISION, "")
            if not re.fullmatch(r"[a-f0-9]{40}", sha) or annotations.get(SNAPSHOT) != snapshot:
                raise ValueError(f"Invalid publication metadata on {image}:{tag}")
            if channel == "latest" and annotations.get(VERSION) != snapshot:
                raise ValueError(f"Stable version mismatch on {image}:{tag}")
            link = f"https://github.com/tailscale/tailscale/commit/{sha}"
            rows.append(f"| `{image}:{tag}` | [`{sha[:12]}`]({link}) |")
    return rows


def update(image, root=Path(".")):
    rows = image_rows(image)
    changes = {}
    for filename, header in HEADERS.items():
        path = root / filename
        text = path.read_text(encoding="utf-8")
        if text.count(START) != 1 or text.count(END) != 1 or text.index(START) >= text.index(END):
            raise ValueError(f"Expected one ordered pair of GHCR table markers in {path}")
        table = "\n".join([START, "", header, "|---|---|", *rows, "", END])
        new = text.split(START)[0] + table + text.split(END)[1]
        if new != text:
            changes[path] = new
    for path, text in changes.items():
        path.write_text(text, encoding="utf-8")
        print(f"Updated {path}")


if __name__ == "__main__":
    update(ghcr_image(os.environ["GITHUB_REPOSITORY_OWNER"]))
