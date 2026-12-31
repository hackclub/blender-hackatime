import hashlib
import json
import os
import pathlib
import shutil
import sys
import tempfile
import time
import unittest
import zipfile
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "blender_hackatime"))

import cli
import core


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def scene(x=10, y=20, category="building"):
    return core.Heartbeat(category, core.BLEND_LANGUAGE, x, y, 0)


def script(line=1, col=1, lines=5, path=None, inner="script.py"):
    return core.Heartbeat("coding", "Python", line, col, lines, path=path, inner=inner)


class TrackerTest(unittest.TestCase):
    def setUp(self):
        self.sent = []
        self.clock = Clock()
        self.tracker = core.Tracker(self.sent.extend, clock=self.clock)
        self.blend = os.path.join(os.sep, "work", "rocket", "ship.blend")
        self.tracker.file_loaded(self.blend)

    def test_interval_limits_repeat_activity(self):
        self.tracker.activity(scene())
        self.clock.now += 30
        self.tracker.activity(scene(11, 21))
        self.clock.now += core.HEARTBEAT_INTERVAL
        self.tracker.activity(scene(12, 22))
        self.assertEqual([h["lineno"] for h in self.sent], [10, 12])

    def test_entity_or_category_change_sends_immediately(self):
        self.tracker.activity(scene())
        self.tracker.activity(scene(category="designing"))
        self.tracker.activity(script())
        self.assertEqual([h["category"] for h in self.sent], ["building", "designing", "coding"])

    def test_resolved_fields(self):
        self.tracker.activity(scene(5, 6))
        self.tracker.activity(script(3, 4, 9))
        blend, text = self.sent
        self.assertEqual(blend["entity"], self.blend)
        self.assertEqual((blend["lineno"], blend["cursorpos"], blend["lines"]), (5, 6, 0))
        self.assertEqual(blend["language"], "Blender")
        self.assertEqual(blend["alternate_project"], "rocket")
        self.assertFalse(blend["is_write"])
        self.assertFalse(blend["is_unsaved_entity"])
        self.assertEqual(text["entity"], self.blend + os.sep + "script.py")
        self.assertTrue(text["is_unsaved_entity"])
        self.assertEqual((text["lineno"], text["cursorpos"], text["lines"]), (3, 4, 9))

    def test_blend_save_needs_activity(self):
        self.tracker.blend_saved(self.blend, scene())
        self.assertEqual(self.sent, [])
        self.tracker.touch()
        self.tracker.blend_saved(self.blend, scene())
        self.assertEqual(len(self.sent), 1)
        self.assertTrue(self.sent[0]["is_write"])
        self.tracker.blend_saved(self.blend, scene())
        self.assertEqual(len(self.sent), 1)

    def test_duplicate_write_skipped_within_window(self):
        self.tracker.touch()
        self.tracker.blend_saved(self.blend, scene(1, 1))
        self.clock.now += 60
        self.tracker.touch()
        self.tracker.blend_saved(self.blend, scene(1, 1))
        self.clock.now += 60
        self.tracker.touch()
        self.tracker.blend_saved(self.blend, scene(2, 2))
        self.clock.now += core.DUPLICATE_WINDOW
        self.tracker.touch()
        self.tracker.blend_saved(self.blend, scene(2, 2))
        self.assertEqual([h["lineno"] for h in self.sent], [1, 2, 2])

    def test_unsaved_blend_is_queued_until_first_save(self):
        self.tracker.file_loaded("")
        self.tracker.activity(scene(1, 1))
        first_time = self.clock.now
        self.clock.now += 200
        self.tracker.activity(scene(2, 2))
        self.tracker.activity(script(path=os.path.join(os.sep, "work", "tool.py"), inner=None))
        self.assertEqual(self.sent, [])
        self.clock.now += 10
        saved = os.path.join(os.sep, "art", "car", "car.blend")
        self.tracker.blend_saved(saved, scene(3, 3))
        self.assertEqual([h["lineno"] for h in self.sent], [1, 2, 1, 3])
        self.assertEqual(self.sent[0]["time"], first_time)
        self.assertEqual(self.sent[0]["entity"], saved)
        self.assertEqual(self.sent[2]["entity"], os.path.join(os.sep, "work", "tool.py"))
        self.assertTrue(all(h["alternate_project"] == "car" for h in self.sent))
        self.assertEqual([h["is_write"] for h in self.sent], [False, False, False, True])

    def test_loading_a_file_sends_the_queue_as_unsaved(self):
        self.tracker.file_loaded("")
        self.tracker.activity(scene(7, 8))
        queued_time = self.clock.now
        self.tracker.activity(script(2, 3, 4))
        self.tracker.activity(script(path=os.path.join(os.sep, "work", "tool.py"), inner=None))
        self.clock.now += 50
        self.tracker.file_loaded(self.blend)
        blend, inner, external = self.sent
        self.assertEqual(blend["entity"], core.UNSAVED_BLEND)
        self.assertTrue(blend["is_unsaved_entity"])
        self.assertIsNone(blend["alternate_project"])
        self.assertEqual((blend["lineno"], blend["cursorpos"], blend["time"]), (7, 8, queued_time))
        self.assertEqual(inner["entity"], core.UNSAVED_BLEND + os.sep + "script.py")
        self.assertTrue(inner["is_unsaved_entity"])
        self.assertEqual(external["entity"], os.path.join(os.sep, "work", "tool.py"))
        self.assertFalse(external["is_unsaved_entity"])
        self.tracker.touch()
        self.tracker.blend_saved(self.blend, scene())
        self.assertEqual(len(self.sent), 4)
        self.assertEqual(self.sent[3]["entity"], self.blend)

    def test_closing_sends_the_queue_as_unsaved(self):
        self.tracker.file_loaded("")
        self.tracker.activity(scene())
        self.tracker.close()
        self.tracker.close()
        self.assertEqual([h["entity"] for h in self.sent], [core.UNSAVED_BLEND])

    def test_adopting_a_path_sends_the_queue_under_it(self):
        self.tracker.file_loaded("")
        self.tracker.activity(scene(3, 4))
        self.tracker.adopt("")
        self.assertEqual(self.sent, [])
        self.tracker.adopt(self.blend)
        self.tracker.adopt(os.path.join(os.sep, "other", "file.blend"))
        self.assertEqual([(h["entity"], h["is_unsaved_entity"], h["is_write"]) for h in self.sent], [(self.blend, False, False)])
        self.tracker.activity(scene(5, 6, "designing"))
        self.assertEqual(self.sent[-1]["entity"], self.blend)

    def test_closing_a_saved_file_sends_nothing(self):
        self.tracker.activity(scene())
        self.tracker.close()
        self.assertEqual(len(self.sent), 1)

    def test_full_queue_sends_the_oldest_as_unsaved(self):
        self.tracker.file_loaded("")
        for index in range(core.MAX_PENDING + 2):
            self.tracker.activity(scene(index, 0, "building" if index % 2 else "designing"))
        self.assertEqual([h["lineno"] for h in self.sent], [0, 1])
        self.assertTrue(all(h["is_unsaved_entity"] for h in self.sent))
        self.assertEqual(len(self.tracker.pending), core.MAX_PENDING)

    def test_text_save_is_write(self):
        self.tracker.text_saved(script(2, 3, path="/work/tool.py", inner=None))
        self.tracker.text_saved(script(2, 3, path="/work/tool.py", inner=None))
        self.assertEqual(len(self.sent), 1)
        self.assertTrue(self.sent[0]["is_write"])


class CountsTest(unittest.TestCase):
    def setUp(self):
        self.sent = []
        self.clock = Clock()
        self.measured = []
        self.tracker = core.Tracker(self.sent.extend, clock=self.clock, measure=self.measure)
        self.blend = os.path.join(os.sep, "work", "rocket", "ship.blend")
        self.tracker.file_loaded(self.blend)

    def measure(self):
        self.measured.append(self.clock.now)
        return 98

    def counts(self):
        return [(h["lines"], h["human_line_changes"]) for h in self.sent]

    def test_edits_since_the_last_heartbeat(self):
        self.tracker.activity(scene())
        for _ in range(3):
            self.tracker.edited()
        self.tracker.activity(scene())
        self.clock.now += core.HEARTBEAT_INTERVAL
        self.tracker.activity(scene())
        self.clock.now += core.HEARTBEAT_INTERVAL
        self.tracker.activity(scene())
        self.assertEqual(self.counts(), [(98, 0), (98, 3), (98, 0)])

    def test_the_scene_is_measured_only_when_a_heartbeat_is_sent(self):
        for _ in range(50):
            self.tracker.activity(scene())
        self.assertEqual(len(self.measured), 1)

    def test_scripts_keep_their_lines_and_leave_the_edits(self):
        self.tracker.edited()
        self.tracker.activity(script(lines=7))
        self.tracker.activity(scene())
        self.assertEqual(self.counts(), [(7, None), (98, 1)])

    def test_a_save_carries_the_edits(self):
        self.tracker.edited()
        self.tracker.blend_saved(self.blend, scene())
        self.assertEqual(self.counts(), [(98, 1)])

    def test_a_skipped_save_keeps_the_edits(self):
        self.tracker.edited()
        self.tracker.blend_saved(self.blend, scene())
        self.tracker.edited()
        self.tracker.blend_saved(self.blend, scene())
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.tracker.edits, 1)

    def test_another_file_starts_from_zero(self):
        self.tracker.edited()
        self.tracker.file_loaded(self.blend)
        self.tracker.activity(scene())
        self.assertEqual(self.counts(), [(98, 0)])

    def test_huge_scenes_fit_the_field(self):
        self.tracker.measure = lambda: 5_000_000_000
        self.tracker.activity(scene())
        self.assertEqual(self.sent[0]["lines"], core.MAX_COUNT)


class PointsTest(unittest.TestCase):
    def setUp(self):
        self.sent = []
        self.clock = Clock()
        self.size = 100
        self.place = "Scene"
        self.measured = 0
        self.tracker = core.Tracker(self.sent.extend, clock=self.clock, measure=self.measure, place=lambda: self.place)
        self.blend = os.path.join(os.sep, "work", "rocket", "ship.blend")
        self.tracker.file_loaded(self.blend)
        self.tracker.activity(scene())

    def measure(self):
        self.measured += 1
        return self.size

    def edit(self, size):
        self.tracker.activity(scene())
        self.size = size
        self.tracker.edited()

    def beat(self):
        self.clock.now += core.HEARTBEAT_INTERVAL
        self.tracker.activity(scene())
        return self.sent[-1]["line_additions"], self.sent[-1]["line_deletions"]

    def test_opening_a_file_adds_nothing(self):
        self.assertEqual((self.sent[0]["line_additions"], self.sent[0]["line_deletions"]), (0, 0))

    def test_added_points(self):
        self.edit(150)
        self.assertEqual(self.beat(), (50, 0))
        self.assertEqual(self.beat(), (0, 0))

    def test_work_that_cancels_out_still_shows(self):
        self.edit(20)
        self.edit(100)
        self.assertEqual(self.beat(), (80, 80))
        self.assertEqual(self.sent[-1]["lines"], 100)

    def test_clicks_without_edits_do_not_measure(self):
        self.edit(150)
        for _ in range(50):
            self.tracker.activity(scene())
        self.assertEqual(self.measured, 2)

    def test_another_scene_is_not_an_edit(self):
        self.edit(150)
        self.tracker.activity(scene())
        self.place, self.size = "Other", 9000
        self.assertEqual(self.beat(), (50, 0))
        self.edit(9001)
        self.assertEqual(self.beat(), (1, 0))
        self.place, self.size = "Scene", 150
        self.assertEqual(self.beat(), (0, 0))

    def test_a_failed_measurement_is_not_a_deletion(self):
        self.size = None
        self.assertEqual(self.beat(), (0, 0))
        self.assertEqual(self.sent[-1]["lines"], 0)
        self.size = 110
        self.assertEqual(self.beat(), (10, 0))

    def test_another_file_starts_from_zero(self):
        self.edit(150)
        self.tracker.file_loaded(self.blend)
        self.size = 7
        self.assertEqual(self.beat(), (0, 0))

    def test_scripts_leave_the_points(self):
        self.edit(150)
        self.tracker.activity(script())
        self.assertEqual((self.sent[-1]["line_additions"], self.sent[-1]["line_deletions"]), (None, None))
        self.assertEqual(self.beat(), (50, 0))

    def test_a_save_carries_the_points(self):
        self.edit(150)
        self.tracker.blend_saved(self.blend, scene())
        self.assertEqual(self.sent[-1]["line_additions"], 50)

    def test_huge_changes_fit_the_field(self):
        self.edit(5_000_000_000)
        self.assertEqual(self.beat(), (core.MAX_COUNT, 0))


class HelpersTest(unittest.TestCase):
    def test_categories(self):
        self.assertEqual(core.category_for("TEXT_EDITOR", "TEXT_EDITOR", "OBJECT"), "coding")
        self.assertEqual(core.category_for("VIEW_3D", "VIEW_3D", "OBJECT"), "building")
        self.assertEqual(core.category_for("VIEW_3D", "VIEW_3D", "EDIT_MESH"), "building")
        self.assertEqual(core.category_for("VIEW_3D", "VIEW_3D", "SCULPT"), "designing")
        self.assertEqual(core.category_for("VIEW_3D", "VIEW_3D", "PAINT_TEXTURE"), "designing")
        self.assertEqual(core.category_for("NODE_EDITOR", "GeometryNodeTree", "OBJECT"), "building")
        self.assertEqual(core.category_for("NODE_EDITOR", "ShaderNodeTree", "OBJECT"), "designing")
        self.assertEqual(core.category_for("GRAPH_EDITOR", "FCURVES", "OBJECT"), "designing")
        self.assertEqual(core.category_for("OUTLINER", "OUTLINER", "OBJECT"), "building")

    def test_positions(self):
        self.assertEqual(core.mouse_position(100, 0, 800), (100, 799))
        self.assertEqual(core.mouse_position(100, 799, 800), (100, 0))
        self.assertEqual(core.text_position(0, 0), (1, 1))

    def test_languages(self):
        self.assertEqual(core.text_language("Text", None), "Python")
        self.assertEqual(core.text_language("rig.py", None), "Python")
        self.assertIsNone(core.text_language("notes.md", None))

    def test_cli_args(self):
        heartbeat = core.resolve(script(2, 3, 4), "/a/b/c.blend")
        heartbeat["time"] = 12.5
        args = cli.heartbeat_args(heartbeat)
        self.assertIn("--write=false", args)
        self.assertIn("--is-unsaved-entity", args)
        self.assertEqual(args[args.index("--lines-in-file") + 1], "4")
        self.assertEqual(args[args.index("--language") + 1], "Python")
        self.assertEqual(args[args.index("--alternate-project") + 1], "b")

    def test_cli_args_for_unsaved_blend(self):
        heartbeat = core.resolve(scene(), "")
        args = cli.heartbeat_args(heartbeat)
        self.assertEqual(args[args.index("--entity") + 1], core.UNSAVED_BLEND)
        self.assertTrue(os.path.isabs(core.UNSAVED_BLEND))
        self.assertIn("--is-unsaved-entity", args)
        self.assertNotIn("--alternate-project", args)
        self.assertNotIn("alternate_project", cli.extra_heartbeat(heartbeat))

    def test_config_update_keeps_other_lines(self):
        text = "# mine\n[settings]\napi_key = old\ndebug = true\n\n[git]\nsubmodules_disabled = false\n"
        updated = cli.update_settings(text, {"api_url": "https://example.test/api", "api_key": "new"})
        self.assertEqual(
            updated,
            "# mine\n[settings]\napi_key = new\ndebug = true\napi_url = https://example.test/api\n\n[git]\nsubmodules_disabled = false\n",
        )

    def test_config_update_creates_settings(self):
        self.assertEqual(cli.update_settings("", {"api_key": "k"}), "[settings]\napi_key = k\n")
        self.assertEqual(cli.update_settings("[git]\na = b", {"api_key": "k"}), "[git]\na = b\n\n[settings]\napi_key = k\n")


class UploaderTest(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="bh-home-")
        self.addCleanup(shutil.rmtree, self.home, ignore_errors=True)
        self.release = pathlib.Path(self.home, "release")
        self.release.mkdir()
        for patch in (
            mock.patch.dict(os.environ, {"WAKATIME_HOME": self.home}),
            mock.patch.object(cli, "RELEASE_URL", self.release.as_uri()),
            mock.patch.object(cli, "FALLBACK_PATHS", ()),
        ):
            patch.start()
            self.addCleanup(patch.stop)
        self.helper = mock.patch.object(cli, "run_helper", self.download)
        self.helper.start()
        self.addCleanup(mock.patch.stopall)
        self.errors = []
        self.sender = cli.Sender("test", log=self.errors.append)

    def download(self, script, *args):
        self.assertEqual(os.path.basename(script), "cli.py")
        yield
        cli.main(args)

    def find(self):
        return cli.finish(self.sender._find_or_download())

    def command(self, name, heartbeat):
        return cli.finish(self.sender._command("/x/" + name, [heartbeat]))[0]

    def set_ai_start(self):
        cli.finish(self.sender._set_ai_start("x"))

    def publish(self, checksum=None, content=b"new uploader"):
        archive = self.release / (cli.build_name() + ".zip")
        with zipfile.ZipFile(archive, "w") as zf:
            zf.writestr(cli.build_name() + cli.exe_suffix(), content)
        checksum = checksum or hashlib.sha256(archive.read_bytes()).hexdigest()
        (self.release / cli.CHECKSUMS).write_text(f"{'0' * 64}  other.zip\n{checksum}  {archive.name}\n")

    def install(self, name):
        os.makedirs(cli.resource_dir(), exist_ok=True)
        path = os.path.join(cli.resource_dir(), name + cli.exe_suffix())
        with open(path, "wb") as out:
            out.write(b"old uploader")
        os.chmod(path, 0o755)
        return path

    def internal(self, text):
        with open(cli.internal_path(), "w", encoding="utf-8") as out:
            out.write(text)

    def test_downloads_hackatime_cli(self):
        self.publish()
        path = self.find()
        self.assertEqual(os.path.basename(path), cli.build_name() + cli.exe_suffix())
        self.assertIn("hackatime-cli-", path)
        with open(path, "rb") as installed:
            self.assertEqual(installed.read(), b"new uploader")
        self.assertEqual(sorted(os.listdir(cli.resource_dir())), [cli.INSTALLED_FILE, os.path.basename(path)])

    def test_hackatime_cli_is_preferred_and_kept(self):
        self.install(cli.build_name(cli.WAKATIME))
        path = self.install(cli.build_name())
        self.assertEqual(self.find(), path)
        self.assertEqual(cli.find_cli(), path)

    def test_installed_wakatime_cli_does_not_stop_the_download(self):
        self.install(cli.build_name(cli.WAKATIME))
        self.publish()
        self.assertIn("hackatime-cli-", self.find())

    def test_wrong_checksum_is_refused(self):
        self.publish(checksum="1" * 64)
        self.assertIsNone(self.find())
        self.assertIsNone(cli.find_cli())
        self.assertIn("not the file the release lists", self.errors[0])

    def test_wakatime_cli_is_the_backup_and_the_download_is_retried(self):
        backup = self.install(cli.build_name(cli.WAKATIME))
        self.assertEqual(self.find(), backup)
        self.publish()
        self.assertEqual(self.find(), backup)
        self.sender.download_failed_at -= cli.DOWNLOAD_RETRY_SECONDS
        self.assertIn("hackatime-cli-", self.find())

    def test_wakatime_cli_gets_the_hackatime_address(self):
        self.assertEqual(cli.server_args("/x/wakatime-cli-linux-amd64"), ["--api-url", cli.DEFAULT_API_URL])
        self.assertEqual(cli.server_args("/x/hackatime-cli-linux-amd64"), [])
        cli.write_config({"api_url": "https://example.test/api"})
        self.assertEqual(cli.server_args("/x/wakatime-cli-linux-amd64"), [])

    def test_ai_start_date(self):
        self.assertEqual(cli.ai_start_date(), "")
        self.internal("[internal]\nother = 1\n")
        self.assertEqual(cli.ai_start_date(), "")
        self.internal("[internal]\nai_logs_last_parsed_at  = 2026-12-26T21:00:00Z\n")
        self.assertEqual(cli.ai_start_date(), "2026-12-26T21:00:00Z")
        self.internal("not a config file\n")
        self.assertIsNone(cli.ai_start_date())

    def test_ai_start_date_is_written_only_when_missing(self):
        with mock.patch.object(cli, "write_ai_start_date", return_value=()) as write:
            self.set_ai_start()
            self.assertEqual(write.call_count, 1)
            self.set_ai_start()
            self.assertEqual(write.call_count, 1, "tried again too soon")
            self.sender.ai_tried_at = None
            for text in ("[internal]\nai_logs_last_parsed_at = 2026-01-02T03:04:05Z\n", "not a config file\n"):
                self.internal(text)
                self.set_ai_start()
            os.remove(cli.internal_path())
            with mock.patch.object(time, "time", return_value=1000.0):
                self.set_ai_start()
            cli.write_config({"sync_ai_disabled": "true"})
            self.set_ai_start()
            self.assertEqual(write.call_count, 1)

    def test_no_ai_logs_without_a_start_date(self):
        heartbeat = core.resolve(scene(), "/tmp/rocket/ship.blend")
        self.assertIn(cli.AI_FLAG, self.command("hackatime-cli-linux-amd64", heartbeat))
        self.internal("[internal]\nai_logs_last_parsed_at = 2026-01-02T03:04:05Z\n")
        self.assertNotIn(cli.AI_FLAG, self.command("hackatime-cli-linux-amd64", heartbeat))

    def test_edits_are_sent_only_when_the_uploader_knows_them(self):
        beat = core.Heartbeat("building", core.BLEND_LANGUAGE, 1, 2, 98, edits=4)
        heartbeat = core.resolve(beat, "/tmp/rocket/ship.blend")
        text = core.resolve(script(), "/tmp/rocket/ship.blend")
        cases = (
            ("hackatime-cli-linux-amd64", b"", heartbeat, True),
            ("wakatime-cli-linux-amd64", b"--entity --human-line-changes", heartbeat, True),
            ("wakatime-cli-linux-amd64", b"--entity", heartbeat, False),
            ("hackatime-cli-linux-amd64", b"", text, False),
        )
        for name, known, sent, expected in cases:
            def shown(args, timeout):
                yield
                return mock.Mock(stdout=known)

            with self.subTest(name=name, known=known), mock.patch.object(cli, "run", shown):
                args = self.command(name, sent)
                self.assertEqual(cli.EDITS_FLAG in args, expected)
                if expected:
                    self.assertEqual(args[args.index(cli.EDITS_FLAG) + 1], "4")

    def test_points_are_sent_only_when_the_uploader_knows_them(self):
        heartbeat = core.resolve(core.Heartbeat("building", core.BLEND_LANGUAGE, 1, 2, 98, edits=4, added=7, removed=3), "/a/b/c.blend")
        cases = (
            (b"--human-line-changes\n --line-additions int", True),
            (b"--human-line-changes", False),
            (RuntimeError("timed out"), False),
        )
        for shown, expected in cases:
            for name in ("hackatime-cli-linux-amd64", "wakatime-cli"):
                def run(args, timeout, shown=shown):
                    yield
                    if isinstance(shown, Exception):
                        raise shown
                    return mock.Mock(stdout=shown)

                with self.subTest(shown=shown, name=name), mock.patch.object(cli, "run", run):
                    args = self.command(name, heartbeat)
                    self.assertEqual(("--line-additions" in args, "--line-deletions" in args), (expected, expected))
                    if expected:
                        self.assertEqual(args[args.index("--line-additions") + 1], "7")
                        self.assertEqual(args[args.index("--line-deletions") + 1], "3")

    def test_heartbeats_kept_by_an_older_version_still_go(self):
        heartbeat = core.resolve(scene(), "/a/b/c.blend")
        del heartbeat["line_additions"], heartbeat["line_deletions"]
        self.assertNotIn("--line-additions", self.command("hackatime-cli", heartbeat))

    def uploader(self):
        return pathlib.Path(cli.resource_dir(), cli.build_name() + cli.exe_suffix())

    def update(self):
        self.sender.prepare()
        self.sender.job = None
        self.sender.poll()
        while self.sender.updating is not None:
            self.sender.poll()

    def fetched(self):
        names = []
        original = cli.fetch

        def fetch(name, path):
            names.append(name)
            original(name, path)

        patch = mock.patch.object(cli, "fetch", fetch)
        patch.start()
        self.addCleanup(patch.stop)
        return names

    def test_an_old_uploader_is_updated(self):
        self.install(cli.build_name())
        self.publish()
        self.update()
        self.assertEqual(self.uploader().read_bytes(), b"new uploader")
        self.assertTrue(cli.usable(self.uploader()))
        self.assertEqual(self.errors, [])

    def test_the_newest_uploader_is_not_downloaded_again(self):
        self.publish()
        self.find()
        names = self.fetched()
        self.update()
        self.assertEqual(names, [cli.CHECKSUMS])
        self.publish(content=b"newer uploader")
        self.update()
        self.assertEqual(self.uploader().read_bytes(), b"newer uploader")

    def test_an_uploader_changed_by_another_plugin_is_checked_again(self):
        self.publish()
        self.find()
        self.uploader().write_bytes(b"old uploader")
        self.update()
        self.assertEqual(self.uploader().read_bytes(), b"new uploader")

    def test_a_failed_update_keeps_the_old_uploader(self):
        self.install(cli.build_name())
        for problem in ("no release", "wrong checksum", "no zip"):
            with self.subTest(problem):
                if problem != "no release":
                    self.publish(checksum="1" * 64 if problem == "wrong checksum" else None)
                if problem == "no zip":
                    os.remove(self.release / (cli.build_name() + ".zip"))
                self.errors.clear()
                self.sender.update_problem = None
                self.update()
                self.assertEqual(self.uploader().read_bytes(), b"old uploader")
                self.assertEqual(os.listdir(cli.resource_dir()), [self.uploader().name])
                self.assertEqual(len(self.errors), 1)
                self.assertIn("could not update hackatime-cli", self.errors[0])
                self.assertEqual(self.sender.last_error, "")

    def test_the_same_update_problem_is_named_once(self):
        self.install(cli.build_name())
        self.update()
        self.update()
        self.assertEqual(len(self.errors), 1)

    def test_when_to_look_for_updates(self):
        self.install(cli.build_name())
        self.sender.poll()
        self.assertIsNone(self.sender.updating)
        now = time.monotonic()
        self.update()
        self.assertAlmostEqual(self.sender.next_update - now, cli.UPDATE_RETRY_SECONDS, delta=30)
        self.publish()
        self.update()
        self.assertAlmostEqual(self.sender.next_update - now, cli.UPDATE_SECONDS, delta=30)
        self.sender.poll()
        self.assertIsNone(self.sender.updating)

    def test_heartbeats_do_not_wait_for_an_update(self):
        self.internal_date()
        self.install(cli.build_name())
        ran = []

        def run(args, timeout, given=None, started=None):
            started()
            ran.append(args)
            yield
            return mock.Mock(returncode=0)

        with mock.patch.object(cli, "run", run), mock.patch.object(cli, "run_helper", lambda *args: iter(lambda: None, "never")):
            self.sender.prepare()
            self.finish_sending()
            self.sender.poll()
            self.assertIsNotNone(self.sender.updating)
            self.submit_one()
            self.finish_sending()
        self.assertEqual(len(ran), 1)

    def test_a_missing_uploader_is_left_to_the_first_download(self):
        self.publish()
        self.sender.prepare()
        self.sender.job = None
        self.sender.poll()
        self.assertIsNone(self.sender.updating)

    def test_someones_own_uploader_is_left_alone(self):
        self.install(cli.build_name())
        self.publish()
        done = mock.Mock(stdout=b"<local-build>\n")
        with mock.patch.object(cli.subprocess, "run", return_value=done):
            self.update()
        self.assertEqual(self.uploader().read_bytes(), b"old uploader")

    @unittest.skipIf(sys.platform == "win32", "links need extra rights on Windows")
    def test_a_link_is_left_alone(self):
        self.install("mine")
        self.uploader().symlink_to(pathlib.Path(cli.resource_dir(), "mine"))
        self.publish()
        self.update()
        self.assertTrue(self.uploader().is_symlink())
        self.assertEqual(self.uploader().read_bytes(), b"old uploader")

    def test_a_running_uploader_is_moved_aside(self):
        self.install(cli.build_name())
        self.publish()
        target = str(self.uploader())
        original = os.replace

        def replace(source, wanted):
            if str(wanted) == target and os.path.exists(target):
                raise PermissionError("in use")
            original(source, wanted)

        with mock.patch.object(cli.os, "replace", replace):
            self.update()
        self.assertEqual(self.uploader().read_bytes(), b"new uploader")
        self.assertEqual(len(list(self.uploader().parent.glob("*.old"))), 1)
        self.update()
        self.assertEqual(list(self.uploader().parent.glob("*.old")), [])

    def test_a_blocked_update_puts_the_old_uploader_back(self):
        self.install(cli.build_name())
        self.publish()
        target = str(self.uploader())
        original = os.replace

        def replace(source, wanted):
            if str(wanted) == target and not str(source).endswith(".old"):
                raise PermissionError("blocked")
            original(source, wanted)

        with mock.patch.object(cli.os, "replace", replace), mock.patch.object(cli, "PLACE_SECONDS", 0):
            self.update()
        self.assertEqual(self.uploader().read_bytes(), b"old uploader")
        self.assertIn("blocked", self.errors[0])

    @unittest.skipUnless(sys.platform == "win32", "only Windows locks running programs")
    def test_a_really_running_uploader_is_updated(self):
        os.makedirs(cli.resource_dir())
        shutil.copy2(os.path.join(os.environ["SystemRoot"], "System32", "PING.EXE"), self.uploader())
        running = cli.subprocess.Popen([str(self.uploader()), "-n", "30", "127.0.0.1"], stdout=cli.subprocess.DEVNULL, **cli.quiet_options())
        self.addCleanup(running.wait)
        self.addCleanup(running.kill)
        self.publish()
        self.update()
        self.assertEqual(self.uploader().read_bytes(), b"new uploader")
        self.assertIsNone(running.poll())

    def test_running_a_program(self):
        code = "import sys; sys.stdout.write(sys.stdin.read().upper()); sys.exit('oh no')"
        done = cli.finish(cli.run([sys.executable, "-c", code], 30, b"hello"))
        self.assertEqual((done.returncode, done.stdout, cli.last_line(done.stderr)), (1, b"HELLO", "oh no"))
        with self.assertRaisesRegex(RuntimeError, "timed out"):
            cli.finish(cli.run([sys.executable, "-c", "import time; time.sleep(30)"], 0.5))

    def test_a_missing_python_is_reported(self):
        self.helper.stop()
        with mock.patch.object(sys, "executable", None):
            self.assertIsNone(self.find())
        self.assertIn("without its own Python", self.errors[0])

    def test_heartbeats_wait_for_the_download(self):
        with mock.patch.object(cli, "run_helper", lambda script: iter(lambda: None, "never")):
            for _ in range(2):
                self.sender.submit([core.resolve(scene(), "/tmp/rocket/ship.blend")])
        self.install(cli.build_name())
        with mock.patch.object(self.sender, "_leave") as leave:
            self.sender.stop()
        self.assertEqual(len(leave.call_args.args[1]), 2)

    def internal_date(self):
        self.internal("[internal]\nai_logs_last_parsed_at = 2026-01-02T03:04:05Z\n")

    def submit_one(self):
        self.sender.submit([core.resolve(scene(), "/tmp/rocket/ship.blend")])

    def finish_sending(self):
        while self.sender.job is not None:
            self.sender.poll()

    def sent(self, args, given):
        return 1 + len(json.loads(given or b"[]"))

    def test_heartbeats_are_kept_until_there_is_an_uploader(self):
        self.internal_date()
        for _ in range(2):
            self.submit_one()
            self.finish_sending()
        self.assertEqual(len(self.sender.queue), 2)
        self.install(cli.build_name())
        self.sender.poll()
        self.assertIsNone(self.sender.job)
        ran = []

        def run(args, timeout, given=None, started=None):
            started()
            ran.append(self.sent(args, given))
            yield
            return mock.Mock(returncode=0)

        with mock.patch.object(cli, "run", run):
            self.sender.retry_at -= cli.SEND_RETRY_SECONDS
            self.sender.poll()
            self.finish_sending()
        self.assertEqual(ran, [2])
        self.assertEqual(self.sender.queue, [])
        self.assertEqual(self.sender.last_error, "")

    def test_heartbeats_are_kept_when_the_uploader_cannot_start(self):
        self.internal_date()
        self.install(cli.build_name())
        with mock.patch.object(cli.subprocess, "Popen", side_effect=PermissionError("blocked")):
            self.submit_one()
            self.finish_sending()
        self.assertEqual(len(self.sender.queue), 1)
        self.assertIn("blocked", self.sender.last_error)

    def test_only_the_newest_heartbeats_are_kept(self):
        self.sender.batch = [{"entity": str(n)} for n in range(cli.MAX_WAITING)]
        self.sender.queue = [{"entity": "newest"}]
        self.sender._keep()
        self.assertEqual(len(self.sender.queue), cli.MAX_WAITING)
        self.assertEqual((self.sender.queue[0]["entity"], self.sender.queue[-1]["entity"]), ("1", "newest"))

    def test_heartbeats_without_an_uploader_survive_quitting(self):
        with mock.patch.object(cli, "run_helper", lambda script: iter(lambda: None, "never")):
            self.submit_one()
            self.sender.stop()
        self.assertTrue(os.path.exists(cli.waiting_path()))
        again = cli.Sender("test", log=self.errors.append)
        again.prepare()
        self.assertEqual([h["entity"] for h in again.queue], ["/tmp/rocket/ship.blend"])
        self.assertEqual(os.listdir(cli.resource_dir()), [])
        self.assertEqual(cli.take_waiting(), [])

    def test_nothing_runs_until_online_access_is_allowed(self):
        self.internal_date()
        self.install(cli.build_name(cli.WAKATIME))
        self.publish()
        online = False
        ran = []

        def run(args, timeout, given=None, started=None):
            ran.append(args)
            started()
            yield
            return mock.Mock(returncode=0, stderr=b"")

        with mock.patch.object(cli, "run", run), mock.patch.object(cli.subprocess, "Popen") as popen:
            first = cli.Sender("test", log=self.errors.append, online=lambda: online)
            first.prepare()
            first.submit([core.resolve(scene(), "/tmp/rocket/a.blend")])
            first.poll()
            first.stop()
            self.assertIsNone(cli.find_hackatime())
            popen.assert_not_called()

            self.sender = cli.Sender("test", log=self.errors.append, online=lambda: online)
            self.sender.prepare()
            self.sender.submit([core.resolve(scene(), "/tmp/rocket/b.blend")])
            self.sender.poll()
            self.assertEqual(ran, [])
            self.assertIsNone(cli.find_hackatime())
            self.assertTrue(os.path.exists(cli.waiting_path()), "a crash would lose the saved time")
            online = True
            self.finish_sending()

        self.assertTrue(cli.find_hackatime())
        self.assertEqual(len(ran), 1)
        self.assertEqual(ran[0][ran[0].index("--entity") + 1], "/tmp/rocket/a.blend")
        self.assertIn("--extra-heartbeats", ran[0])
        self.assertEqual(self.errors, [])

    def test_two_blenders_quitting_keep_both_queues(self):
        cli.save_waiting([{"entity": "a"}])
        cli.save_waiting([{"entity": "b"}])
        self.assertEqual([h["entity"] for h in cli.take_waiting()], ["a", "b"])

    def test_a_damaged_waiting_file_is_ignored(self):
        os.makedirs(cli.resource_dir())
        for text in ("{", "5", '["x"]'):
            with open(cli.waiting_path(), "w", encoding="utf-8") as out:
                out.write(text)
            self.assertEqual(cli.take_waiting(), [])

    def test_a_wrong_key_is_named(self):
        self.internal_date()
        self.install(cli.build_name())

        def run(args, timeout, given=None, started=None):
            yield
            return mock.Mock(returncode=104, stderr=b"")

        with mock.patch.object(cli, "run", run):
            self.submit_one()
            self.finish_sending()
        self.assertIn("your API key is missing or wrong", self.sender.last_error)

    def test_settings_in_any_encoding(self):
        text = "[settings]\r\napi_key = old\r\nproxy = caf\u00e9\r\n"
        for encoding in ("utf-8", "utf-8-sig", "cp1252", "utf-16"):
            with self.subTest(encoding):
                pathlib.Path(cli.config_path()).write_bytes(text.encode(encoding))
                self.assertEqual(cli.read_config()["api_key"], "old")
                cli.write_config({"api_key": "new"})
                self.assertEqual(cli.read_config()["api_key"], "new")
                saved = pathlib.Path(cli.config_path()).read_bytes()
                kept = "caf\u00e9".encode("cp1252" if encoding == "cp1252" else "utf-8")
                self.assertEqual(saved, b"[settings]\napi_key = new\nproxy = " + kept + b"\n")

    def test_a_failed_send_does_not_stop_the_next_one(self):
        self.install(cli.build_name())
        self.internal("[internal]\nai_logs_last_parsed_at = 2026-01-02T03:04:05Z\n")
        ran = []

        def run(args, timeout, given=None, started=None):
            ran.append(args)
            yield
            return mock.Mock(returncode=1 if len(ran) == 1 else 0, stderr=b"broken")

        with mock.patch.object(cli, "run", run):
            for _ in range(2):
                self.sender.submit([core.resolve(scene(), "/tmp/rocket/ship.blend")])
            self.assertIn("exited with 1: broken", self.sender.last_error)
            self.sender.poll()
        self.assertEqual(len(ran), 2)
        self.assertEqual(self.sender.last_error, "")
        self.assertIsNone(self.sender.job)


if __name__ == "__main__":
    unittest.main()
