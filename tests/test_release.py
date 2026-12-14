"""Offline release planning tests. No registry credentials required."""
import subprocess
import unittest
from unittest.mock import patch

from ci import release


IMAGE = "ghcr.io/example/tailscale-derper"
TAG = "v1.2.3"
HEAD = "a" * 40
DEV = "v1.3.0-pre.0.20261213122802-aaaaaaaaaaaa"
DATE = "20261218"


class ReleasePlan(unittest.TestCase):
    def setUp(self):
        self.upstream = {
            "releases/latest": {"tag_name": TAG, "draft": False, "prerelease": False},
            "commits/main": {"sha": HEAD},
        }
        self.registry = {
            "latest": {release.VERSION: TAG},
            TAG: {release.VERSION: TAG},
            "main": {release.REVISION: HEAD},
        }
        self.github = patch.object(release, "github", side_effect=self.upstream.__getitem__).start()
        patch.object(release, "published", side_effect=lambda image, tag: self.registry.get(tag)).start()
        patch.object(release, "module", side_effect={TAG: (TAG, "b" * 40), HEAD: (DEV, HEAD)}.__getitem__).start()
        self.addCleanup(patch.stopall)

    def plan(self, friday=False, event="schedule"):
        return release.plan(IMAGE, event, friday, DATE)

    def test_weekday_skips_main_even_if_changed(self):
        self.registry["main"] = {release.REVISION: "c" * 40}
        self.assertEqual(self.plan(), [])
        self.github.assert_called_once_with("releases/latest")

    def test_friday_only_changed_main(self):
        self.assertEqual(self.plan(friday=True), [])
        self.registry.pop("main")
        job, = self.plan(friday=True)
        self.assertEqual(job["version"], DEV)
        self.assertEqual(job["tags"], f"{IMAGE}:main,{IMAGE}:main-{DATE}")

    def test_release_checks_but_does_not_move_unchanged_main(self):
        self.registry.pop(TAG)
        self.registry["latest"] = {release.VERSION: "v1.2.2"}
        job, = self.plan()
        self.github.assert_any_call("commits/main")
        self.assertEqual(job["version"], TAG)
        self.assertEqual(job["tags"], f"{IMAGE}:latest,{IMAGE}:{TAG}")

    def test_new_release_and_new_main_are_independent(self):
        self.registry.clear()
        stable, main = self.plan()
        self.assertEqual((stable["version"], main["version"]), (TAG, DEV))
        self.assertEqual((stable["sha"], main["sha"]), ("b" * 40, HEAD))
        self.assertNotIn(":main", stable["tags"])
        self.assertNotIn(":latest", main["tags"])

    def test_fixed_tags_are_preserved(self):
        self.registry.pop("main")
        self.registry[f"main-{DATE}"] = {release.REVISION: "c" * 40}
        stable, main = self.plan(event="workflow_dispatch")
        self.assertEqual(stable["tags"], f"{IMAGE}:latest")
        self.assertEqual(main["tags"], f"{IMAGE}:main")

    def test_unexpected_release_rejected(self):
        for change in ({"tag_name": "main"}, {"draft": True}, {"prerelease": True}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.upstream["releases/latest"] = dict(tag_name=TAG, draft=False, prerelease=False) | change
                self.plan()


class Registry(unittest.TestCase):
    def test_owner_is_lowercase(self):
        self.assertEqual(release.ghcr_image("Example"), IMAGE)

    @patch("ci.release.subprocess.run")
    def test_unknown_tag_vs_registry_failure(self, run):
        run.return_value = subprocess.CompletedProcess([], 1, stderr=f"ERROR: {IMAGE}:main: not found\n")
        self.assertIsNone(release.published(IMAGE, "main"))
        run.return_value = subprocess.CompletedProcess([], 1, stderr="unauthorized")
        with self.assertRaises(RuntimeError):
            release.published(IMAGE, "main")


if __name__ == "__main__":
    unittest.main()
