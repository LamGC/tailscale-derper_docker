"""Validate the bilingual README tables without access to GHCR."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from ci import readme
from ci.release import REVISION, SNAPSHOT, VERSION

IMAGE = "ghcr.io/example/tailscale-derper"


class Readme(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.paths = [self.root / name for name in readme.HEADERS]
        for path in self.paths:
            path.write_text(Path(path.name).read_text())
        self.stable = {VERSION: "v1.2.3", REVISION: "a" * 40, SNAPSHOT: "v1.2.3"}
        self.registry = {
            "latest": self.stable,
            "v1.2.3": self.stable,
            "main": {REVISION: "b" * 40, SNAPSHOT: "main-20261218"},
            "main-20261218": {REVISION: "c" * 40, SNAPSHOT: "main-20261218"},
        }
        mock = patch.object(readme, "published", side_effect=lambda image, tag: self.registry.get(tag))
        mock.start()
        self.addCleanup(mock.stop)

    def test_bilingual_refresh_is_scoped_and_repeatable(self):
        readme.update(IMAGE, self.root)
        for path in self.paths:
            text = path.read_text()
            before, block = text.split(readme.START)
            block, after = block.split(readme.END)
            original = Path(path.name).read_text()
            self.assertEqual(before, original.split(readme.START)[0])
            self.assertEqual(after, original.split(readme.END)[1])
            self.assertIn(readme.HEADERS[path.name], block)
            for tag, annotations in self.registry.items():
                self.assertIn(f"`{IMAGE}:{tag}` | [`{annotations[REVISION][:12]}`]", block)
        with patch.object(Path, "write_text") as write:
            readme.update(IMAGE, self.root)
            write.assert_not_called()

    def test_broken_metadata_is_never_committed(self):
        for bad in (None, {}, {SNAPSHOT: "main-20261218", REVISION: "bad\nlink"}):
            self.registry["main-20261218"] = bad
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                readme.update(IMAGE, self.root)
        for path in self.paths:
            self.assertEqual(path.read_text(), Path(path.name).read_text())

    def test_marker_error_leaves_both_files_untouched(self):
        for broken in ("", readme.END + readme.START, readme.START * 2 + readme.END):
            self.paths[1].write_text(broken)
            with self.subTest(broken=broken), self.assertRaises(ValueError):
                readme.update(IMAGE, self.root)
            self.assertEqual(self.paths[0].read_text(), Path(self.paths[0].name).read_text())
