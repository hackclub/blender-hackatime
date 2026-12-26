import hashlib
import json
import os
import pathlib
import shutil
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "blender_hackatime"))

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
        self.updater = updates.Updater("0.1.9", (4, 2, 0), clock=self.clock)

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
        self.updater.check()
        self.assertEqual(self.updater.latest["version"], "0.1.10")
        self.updater.download()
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
            self.updater.check()
            self.assertIsNone(self.updater.latest, version)

    def test_version_for_a_newer_blender_is_not_offered(self):
        self.publish(blender_version_min="5.0.0")
        self.updater.check()
        self.assertIsNone(self.updater.latest)

    def test_withdrawn_version_is_no_longer_offered(self):
        self.publish()
        self.updater.check()
        self.publish("0.1.9")
        self.updater.check()
        self.assertIsNone(self.updater.latest)

    def test_wrong_checksum_is_refused(self):
        self.publish(sha256="0" * 64)
        self.updater.check()
        self.updater.download()
        self.assertIsNone(self.updater.file)
        self.assertIn("not the file the release lists", self.updater.error)
        self.assertTrue(self.updater.due())

    def test_missing_download_is_reported(self):
        self.publish()
        self.updater.check()
        shutil.rmtree(self.site / "download")
        self.updater.download()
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
                self.updater.check()
            self.assertIsNone(self.updater.latest, text)

    def test_too_large_download_is_refused(self):
        self.publish(data=b"x" * 2000)
        self.updater.check()
        with mock.patch.object(updates, "MAX_BYTES", 1000):
            self.updater.download()
        self.assertIsNone(self.updater.file)
        self.assertIn("too large", self.updater.error)

    def test_checks_once_a_day_and_retries_after_an_hour(self):
        self.assertTrue(self.updater.due())
        with self.assertRaises(Exception):
            self.updater.check()
        self.assertFalse(self.updater.due())
        self.clock.now += updates.RETRY_SECONDS
        self.assertTrue(self.updater.due())
        self.publish()
        self.updater.check()
        self.clock.now += updates.CHECK_SECONDS - 1
        self.assertFalse(self.updater.due())
        self.clock.now += 1
        self.assertTrue(self.updater.due())

    def test_only_one_job_runs_and_a_failed_one_ends(self):
        jobs = []

        def slow():
            jobs.append("slow")
            time.sleep(0.2)
            raise RuntimeError("no internet")

        self.updater.start(slow, "check")
        self.updater.start(lambda: jobs.append("second"), "check")
        self.assertFalse(self.updater.due())
        end = time.time() + 5
        while self.updater.busy and time.time() < end:
            time.sleep(0.01)
        self.assertEqual(jobs, ["slow"])
        self.assertEqual(self.updater.busy, "")
        self.assertEqual(self.updater.error, "")


if __name__ == "__main__":
    unittest.main()
