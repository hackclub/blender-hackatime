import hashlib
import json
import os
import pathlib
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "blender_hackatime"))

import cli
import updates


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


class UpdaterTest(unittest.TestCase):
    def setUp(self):
        self.site = pathlib.Path(tempfile.mkdtemp(prefix="bh-site-"))
        self.addCleanup(shutil.rmtree, self.site, ignore_errors=True)
        patch = mock.patch.object(updates, "RELEASES_URL", self.site.as_uri())
        patch.start()
        self.addCleanup(patch.stop)
        self.clock = Clock()
        self.updater = updates.Updater("0.1.9", (4, 2, 0), self.fetch, clock=self.clock)

    def fetch(self, url):
        yield
        return updates.read_url(url)

    def check(self):
        cli.finish(self.updater.check())

    def download(self):
        cli.finish(self.updater.download())

    def publish(self, version="0.1.10", data=b"new add-on", **changes):
        folder = self.site / "download" / f"v{version}"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"blender_hackatime-{version}.zip").write_bytes(data)
        latest = {"version": version, "blender_version_min": "4.2.0", "sha256": hashlib.sha256(data).hexdigest(), **changes}
        self.write_latest(json.dumps(latest))

    def write_latest(self, text):
        folder = self.site / "latest" / "download"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / updates.LATEST).write_text(text, encoding="utf-8")

    def test_newer_version_is_offered_and_downloaded(self):
        self.publish()
        self.check()
        self.assertEqual(self.updater.latest["version"], "0.1.10")
        self.download()
        self.assertEqual(self.updater.error, "")
        path = self.updater.take_file()
        self.assertEqual(os.path.basename(path), "blender_hackatime-0.1.10.zip")
        self.assertEqual(pathlib.Path(path).read_bytes(), b"new add-on")
        self.assertIsNone(self.updater.take_file())
        updates.remove_file(path)
        self.assertFalse(os.path.exists(os.path.dirname(path)))

    def test_same_or_older_version_is_not_offered(self):
        for version in ("0.1.9", "0.1.8", "0.0.99"):
            self.publish(version)
            self.check()
            self.assertIsNone(self.updater.latest, version)

    def test_version_for_a_newer_blender_is_not_offered(self):
        self.publish(blender_version_min="5.0.0")
        self.check()
        self.assertIsNone(self.updater.latest)

    def test_withdrawn_version_is_no_longer_offered(self):
        self.publish()
        self.check()
        self.publish("0.1.9")
        self.check()
        self.assertIsNone(self.updater.latest)

    def test_wrong_checksum_is_refused(self):
        self.publish(sha256="0" * 64)
        self.check()
        self.download()
        self.assertIsNone(self.updater.file)
        self.assertIn("not the file the release lists", self.updater.error)
        self.assertTrue(self.updater.due())

    def test_missing_download_is_reported(self):
        self.publish()
        self.check()
        shutil.rmtree(self.site / "download")
        self.download()
        self.assertIsNone(self.updater.file)
        self.assertIn("could not download the update", self.updater.error)

    def test_unusable_information_is_refused(self):
        self.publish()
        good = json.loads((self.site / "latest" / "download" / updates.LATEST).read_text())
        bad = ["", "[]", "null", "not json"]
        bad += [json.dumps({**good, **change}) for change in (
            {"version": "../../evil"}, {"version": "1.0"}, {"version": 2}, {"version": "9.9.9\n"},
            {"sha256": None}, {"sha256": "abc"}, {"blender_version_min": None},
        )]
        for text in bad:
            self.write_latest(text)
            with self.assertRaises(Exception, msg=text):
                self.check()
            self.assertIsNone(self.updater.latest, text)

    def test_too_large_download_is_refused(self):
        self.publish(data=b"x" * 2000)
        self.check()
        with mock.patch.object(updates, "MAX_BYTES", 1000):
            self.download()
        self.assertIsNone(self.updater.file)
        self.assertIn("too large", self.updater.error)

    def test_checks_once_a_day_and_retries_after_an_hour(self):
        self.assertTrue(self.updater.due())
        with self.assertRaises(Exception):
            self.check()
        self.assertFalse(self.updater.due())
        self.clock.now += updates.RETRY_SECONDS
        self.assertTrue(self.updater.due())
        self.publish()
        self.check()
        self.clock.now += updates.CHECK_SECONDS - 1
        self.assertFalse(self.updater.due())
        self.clock.now += 1
        self.assertTrue(self.updater.due())

    def test_only_one_job_runs_and_a_failed_one_ends(self):
        jobs = []

        def job(name):
            jobs.append(name)
            yield
            raise RuntimeError("no internet")

        self.updater.start(lambda: job("slow"), "check")
        self.updater.start(lambda: job("second"), "check")
        self.updater.poll()
        self.assertFalse(self.updater.due())
        self.assertEqual(self.updater.busy, "check")
        self.updater.poll()
        self.assertEqual(jobs, ["slow"])
        self.assertEqual(self.updater.busy, "")
        self.assertEqual(self.updater.error, "")

    def test_the_helper_fetches_and_reports_problems(self):
        data = bytes(range(256)) * 50
        self.publish(data=data)
        good = f"{updates.RELEASES_URL}/download/v0.1.10/blender_hackatime-0.1.10.zip"
        self.assertEqual(cli.finish(cli.run_helper(updates.__file__, good)), data)
        with self.assertRaisesRegex(RuntimeError, "missing.zip"):
            cli.finish(cli.run_helper(updates.__file__, f"{updates.RELEASES_URL}/missing.zip"))


if __name__ == "__main__":
    unittest.main()
