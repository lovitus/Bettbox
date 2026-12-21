"""Release discovery and publication contracts for lovitus/Bettbox, without contacting GitHub."""
import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch


SCRIPT = Path(__file__).resolve().parents[1] / "scripts/upstream_releases.py"
SPEC = importlib.util.spec_from_file_location("upstream_releases", SCRIPT)
RELEASES = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(RELEASES)
REPO = "lovitus/Bettbox"
COMMIT = "a" * 40


def release(tag, *, prerelease=False, draft=False, published="2026-12-02T00:00:00Z"):
    return {"tag_name": tag, "prerelease": prerelease, "draft": draft,
            "published_at": published}


class PendingReleases(unittest.TestCase):
    def test_builds_only_the_newest_stable_release_without_backfill(self):
        upstream = [
            release("v1.20.5", published="2026-12-17T00:00:00Z"),
            release("v1.20.5-pre2", prerelease=True, published="2026-12-16T00:00:00Z"),
            release("v1.20.5-pre1", prerelease=True, published="2026-12-15T00:00:00Z"),
            release("v1.20.4", published="2026-12-06T00:00:00Z"),
            release("v1.20.4-pre1", prerelease=True, published="2026-12-04T00:00:00Z"),
            release("v1.20.3", published="2026-12-01T16:26:08Z"),
        ]
        self.assertEqual(RELEASES.pending_tags(upstream, []), ["v1.20.5"])
        self.assertEqual(RELEASES.pending_tags(upstream, [release("v1.20.3")]), ["v1.20.5"])

    def test_numeric_order_wins_over_publication_order(self):
        upstream = [
            release("v1.20.10", published="2026-12-10T00:00:00Z"),
            release("v1.20.9", published="2026-12-11T00:00:00Z"),
        ]
        self.assertEqual(RELEASES.pending_tags(upstream, []), ["v1.20.10"])

    def test_nothing_pending_when_newest_stable_is_mirrored_or_only_previews_exist(self):
        upstream = [release("v1.20.4"), release("v1.20.5"), release("v1.20.6-pre1", prerelease=True)]
        self.assertEqual(RELEASES.pending_tags(upstream, [release("v1.20.5")]), [])
        self.assertEqual(RELEASES.pending_tags([release("v1.20.6-pre1", prerelease=True)], []), [])
        self.assertEqual(RELEASES.pending_tags([], []), [])

    def test_rollout_boundary_skips_pre_v1203_and_drafts_and_mirrored_releases(self):
        upstream = [
            release("v1.20.1", published="2026-11-25T07:29:16Z"),
            release("v1.20.2", published="2026-11-26T13:32:33Z"),
            release("v1.20.3-pre1", prerelease=True, published="2026-11-30T11:19:09Z"),
            release("v1.20.3-early", published="2026-12-01T16:26:07Z"),
            release("v1.20.3", published="2026-12-01T16:26:08Z"),
            release("v1.20.4", draft=True, published=None),
            release("v1.20.4-pre1", prerelease=True, published="2026-12-04T00:00:00Z"),
        ]
        downstream = [release("v1.20.4-pre1", prerelease=True)]
        self.assertEqual(RELEASES.pending_tags(upstream, downstream), ["v1.20.3"])

    def test_retries_failed_draft_and_same_tag_channel_promotion(self):
        upstream = [release("v1.20.3"), release("v1.20.4")]
        self.assertEqual(RELEASES.pending_tags(upstream, [release("v1.20.4", draft=True)]), ["v1.20.4"])
        downstream = [release("v1.20.3", draft=True), release("v1.20.4", prerelease=True)]
        self.assertEqual(RELEASES.pending_tags(upstream, downstream), ["v1.20.4"])

    def test_a_preview_does_not_count_as_its_same_version_stable_release(self):
        downstream = [release("v1.20.4-pre1", prerelease=True)]
        self.assertEqual(RELEASES.pending_tags([release("v1.20.4")], downstream), ["v1.20.4"])


class LatestStable(unittest.TestCase):
    def test_uses_numeric_versions_and_keeps_latest_on_equal_version_rebuild(self):
        downstream = [release("v1.20.9")]
        for tag, expected in [("v1.20.8", False), ("v1.20.9", True),
                              ("v1.20.10", True), ("v1.21.0", True), ("v2.0.0", True)]:
            with self.subTest(tag=tag):
                self.assertEqual(RELEASES.latest_stable(tag, downstream), expected)

    def test_drafts_and_previews_do_not_block_a_stable_release(self):
        downstream = [release("v9.0.0", draft=True), release("v8.0.0", prerelease=True),
                      release("v7.0.0-pre1", prerelease=True)]
        self.assertTrue(RELEASES.latest_stable("v1.20.3", downstream))

    def test_only_numeric_stable_tags_can_be_latest(self):
        for tag in ["v1.20.3-pre1", "nightly", "1.20.3", "v1.20", "v1.20.3+build"]:
            with self.subTest(tag=tag):
                self.assertFalse(RELEASES.latest_stable(tag, []))
        self.assertTrue(RELEASES.latest_stable("v1.20.3", []))


class PublishRelease(unittest.TestCase):
    def setUp(self):
        self.gh = self.enterContext(patch.object(RELEASES, "gh", return_value=""))
        self.upstream = self.enterContext(patch.object(RELEASES, "upstream_release"))
        self.downstream = self.enterContext(patch.object(RELEASES, "releases", return_value=[]))
        self.assets = [Path("dist/z.zip"), Path("dist/a.apk")]
        self.enterContext(patch.object(RELEASES.Path, "iterdir", side_effect=lambda: iter(self.assets)))

    def publish(self, tag="v1.20.3", prerelease=False, downstream=()):
        self.upstream.return_value = release(tag, prerelease=prerelease)
        self.downstream.return_value = list(downstream)
        RELEASES.publish(REPO, tag, prerelease, COMMIT)
        return [call.args for call in self.gh.call_args_list]

    def test_new_release_uploads_to_draft_before_becoming_public(self):
        calls = self.publish()
        self.assertEqual([args[:2] for args in calls],
                         [("release", "create"), ("release", "upload"), ("release", "edit")])
        self.assertIn("--draft", calls[0])
        self.assertIn("Bettbox v1.20.3 · mesh + persistent-pin", calls[0])
        self.assertEqual(calls[0][calls[0].index("--target") + 1], COMMIT)
        self.assertEqual(calls[1][3:5], tuple(sorted(map(str, self.assets))))
        self.assertIn("--clobber", calls[1])
        self.assertIn("--draft=false", calls[2])
        self.assertIn("--prerelease=false", calls[2])
        self.assertIn("--latest=true", calls[2])
        self.upstream.assert_called_once_with("v1.20.3")
        self.downstream.assert_called_once_with(REPO)

    def test_prerelease_is_never_latest_even_with_numeric_tag(self):
        for tag in ["v1.20.4-pre1", "v1.20.4"]:
            with self.subTest(tag=tag):
                self.gh.reset_mock()
                calls = self.publish(tag, prerelease=True)
                self.assertIn("--prerelease=true", calls[-1])
                self.assertIn("--latest=false", calls[-1])

    def test_older_stable_backfill_and_rebuild_cannot_steal_latest(self):
        for existing in [[], [release("v1.20.3")]]:
            with self.subTest(rebuild=bool(existing)):
                self.gh.reset_mock()
                calls = self.publish("v1.20.3", downstream=existing + [release("v1.20.4")])
                self.assertIn("--prerelease=false", calls[-1])
                self.assertIn("--latest=false", calls[-1])
                self.assertEqual(any(args[:2] == ("release", "create") for args in calls),
                                 not existing)

    def test_recovers_existing_draft_without_creating_another_release(self):
        calls = self.publish(downstream=[release("v1.20.3", draft=True)])
        self.assertEqual([args[:2] for args in calls], [("release", "upload"), ("release", "edit")])
        self.assertIn("--draft=false", calls[-1])
        self.assertIn("--latest=true", calls[-1])

    def test_promotes_same_tag_from_preview_to_stable(self):
        calls = self.publish(downstream=[release("v1.20.3", prerelease=True)])
        self.assertEqual([args[:2] for args in calls], [("release", "upload"), ("release", "edit")])
        self.assertIn("--prerelease=false", calls[-1])
        self.assertIn("--latest=true", calls[-1])

    def test_reclassified_stable_is_withdrawn_before_uploading_preview_binaries(self):
        calls = self.publish(prerelease=True, downstream=[release("v1.20.3")])
        self.assertEqual([args[:2] for args in calls], [("release", "edit"), ("release", "upload"), ("release", "edit")])
        self.assertIn("--draft=true", calls[0])
        self.assertIn("--prerelease=true", calls[0])
        self.assertIn("--latest=false", calls[0])
        self.assertIn("--draft=false", calls[-1])
        self.assertIn("--prerelease=true", calls[-1])

    def test_failed_upload_never_publishes_new_or_retried_draft(self):
        def fail_upload(*args):
            if args[:2] == ("release", "upload"):
                raise subprocess.CalledProcessError(1, ["gh", *args])
            return ""

        self.gh.side_effect = fail_upload
        for downstream in [[], [release("v1.20.3", draft=True)]]:
            with self.subTest(retry=bool(downstream)):
                self.gh.reset_mock()
                with self.assertRaises(subprocess.CalledProcessError):
                    self.publish(downstream=downstream)
                calls = [call.args[:2] for call in self.gh.call_args_list]
                self.assertIn(("release", "upload"), calls)
                self.assertNotIn(("release", "edit"), calls)

    def test_channel_change_during_build_aborts_before_any_write(self):
        for upstream_pre, built_pre in [(False, True), (True, False)]:
            with self.subTest(upstream_pre=upstream_pre):
                self.upstream.return_value = release("v1.20.3", prerelease=upstream_pre)
                with self.assertRaisesRegex(ValueError, "changed the release channel"):
                    RELEASES.publish(REPO, "v1.20.3", built_pre, COMMIT)
        self.gh.assert_not_called()
        self.downstream.assert_not_called()

    def test_repository_guard_rejects_other_repositories(self):
        for wrong_repo in ["appshubcc/Bettbox", "lovitus/Bettbox-persistent-pin", ""]:
            with self.subTest(repo=wrong_repo), \
                    patch.dict(os.environ, {"GITHUB_REPOSITORY": wrong_repo}, clear=True), \
                    patch.object(sys, "argv", [str(SCRIPT), "pending"]):
                with self.assertRaises(SystemExit):
                    RELEASES.main()

    def test_publish_cli_passes_complete_tag_and_boolean_channel(self):
        for prerelease in [True, False]:
            env = {"GITHUB_REPOSITORY": REPO, "RELEASE_TAG": "v1.20.4-pre1",
                   "PRERELEASE": str(prerelease).lower(), "GITHUB_SHA": COMMIT}
            with self.subTest(prerelease=prerelease), patch.dict(os.environ, env, clear=True), \
                    patch.object(sys, "argv", [str(SCRIPT), "publish"]), \
                    patch.object(RELEASES, "publish") as publish:
                RELEASES.main()
                publish.assert_called_once_with(REPO, "v1.20.4-pre1", prerelease, COMMIT)


if __name__ == "__main__":
    unittest.main()
