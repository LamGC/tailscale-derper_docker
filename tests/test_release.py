"""Offline release planning tests. No registry credentials required."""
import io
import json
import subprocess
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError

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
        self.module = patch.object(release, "module", side_effect={TAG: (TAG, "b" * 40), HEAD: (DEV, HEAD)}.__getitem__).start()
        self.addCleanup(patch.stopall)

    def plan(self, friday=False, event="schedule"):
        state = release.stable_state(IMAGE)
        stable = release.plan_stable(IMAGE, event, state)
        main = release.plan_main(IMAGE, DATE) if any(state[1:]) or friday or event == "workflow_dispatch" else []
        return stable + main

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

    def test_main_timeout_does_not_discard_stable_plan(self):
        self.registry.clear()
        def module(ref):
            if ref == HEAD:
                raise TimeoutError()
            return TAG, "b" * 40
        self.module.side_effect = module
        state = release.stable_state(IMAGE)
        with self.assertRaises(TimeoutError):
            release.plan_main(IMAGE, DATE)
        stable, = release.plan_stable(IMAGE, "schedule", state)
        self.assertEqual(stable["tags"], f"{IMAGE}:latest,{IMAGE}:{TAG}")

    def test_main_only_retry_never_checks_or_plans_stable(self):
        self.registry.pop("main")
        job, = release.plan_main(IMAGE, DATE)
        self.github.assert_called_once_with("commits/main")
        self.module.assert_called_once_with(HEAD)
        self.assertEqual(job["tags"], f"{IMAGE}:main,{IMAGE}:main-{DATE}")

    def test_stable_lookup_failure_does_not_affect_eligible_main(self):
        self.registry.clear()
        def module(ref):
            if ref == TAG:
                raise TimeoutError()
            return DEV, HEAD
        self.module.side_effect = module
        with self.assertRaises(TimeoutError):
            release.plan_stable(IMAGE, "schedule", release.stable_state(IMAGE))
        main, = release.plan_main(IMAGE, DATE)
        self.assertEqual(main["tags"], f"{IMAGE}:main,{IMAGE}:main-{DATE}")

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


class ModuleLookup(unittest.TestCase):
    @patch("ci.release.time.sleep")
    @patch("ci.release.urlopen")
    def test_retries_transient_errors(self, urlopen, sleep):
        payload = json.dumps({"Version": DEV, "Origin": {"Hash": HEAD}}).encode()
        urlopen.side_effect = [URLError(TimeoutError("slow")), HTTPError("", 503, "busy", {}, None),
                               io.BytesIO(payload)]
        self.assertEqual(release.module(HEAD), (DEV, HEAD))
        self.assertEqual(urlopen.call_count, 3)
        self.assertEqual([call.args for call in sleep.call_args_list], [(1,), (2,)])

    @patch("ci.release.time.sleep")
    @patch("ci.release.urlopen")
    def test_timeout_exhaustion_includes_exact_lookup(self, urlopen, sleep):
        urlopen.side_effect = TimeoutError("slow")
        with self.assertRaisesRegex(RuntimeError, f"{HEAD}.*proxy.golang.org.*{HEAD}"):
            release.module(HEAD)
        self.assertEqual(urlopen.call_count, 3)
        self.assertEqual(sleep.call_count, 2)

    @patch("ci.release.time.sleep")
    @patch("ci.release.urlopen")
    def test_no_retry_for_permanent_http_error_or_invalid_identity(self, urlopen, sleep):
        urlopen.side_effect = HTTPError("", 404, "not found", {}, None)
        with self.assertRaises(RuntimeError):
            release.module(HEAD)
        urlopen.assert_called_once()
        urlopen.reset_mock()
        urlopen.side_effect = None
        urlopen.return_value = io.BytesIO(json.dumps({"Version": DEV, "Origin": {"Hash": "b" * 40}}).encode())
        with self.assertRaises(ValueError):
            release.module(HEAD)
        urlopen.assert_called_once()
        sleep.assert_not_called()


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
