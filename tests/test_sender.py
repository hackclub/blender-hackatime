import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from http.server import ThreadingHTTPServer
from unittest import mock

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "blender_hackatime"))

import cli
import core
import fake_hackatime

REAL_CLI = os.environ.get("HACKATIME_CLI") or cli.find_hackatime()


@unittest.skipUnless(REAL_CLI, "needs a hackatime-cli in ~/.wakatime or HACKATIME_CLI")
class SenderTest(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="bh-home-")
        self.addCleanup(shutil.rmtree, self.home, ignore_errors=True)
        self.log = os.path.join(self.home, "heartbeats.jsonl")
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), fake_hackatime.make_handler(self.log))
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.shutdown)
        home = mock.patch.dict(os.environ, {name: self.home for name in ("WAKATIME_HOME", "HOME", "USERPROFILE")})
        home.start()
        self.addCleanup(home.stop)
        os.environ.pop("CLAUDE_CONFIG_DIR", None)
        os.environ.pop("CODEX_HOME", None)
        os.makedirs(cli.resource_dir())
        shutil.copy2(REAL_CLI, os.path.join(cli.resource_dir(), cli.build_name() + cli.exe_suffix()))
        cli.write_config({
            "api_url": f"http://127.0.0.1:{self.server.server_port}/api/hackatime/v1",
            "api_key": "6f1c2a3b-4d5e-4f60-8a7b-9c0d1e2f3a4b",
            "heartbeat_rate_limit_seconds": "0",
        })
        self.blend = os.path.join(self.home, "rocket", "ship.blend")
        os.makedirs(os.path.dirname(self.blend))
        open(self.blend, "wb").close()
        self.errors = []
        self.sender = cli.Sender("blender/0.0.0 blender-hackatime/test", log=self.errors.append)

    def received(self, count, timeout=60):
        end = time.time() + timeout
        entries = []
        while time.time() < end:
            self.sender.poll()
            if os.path.exists(self.log):
                with open(self.log, encoding="utf-8") as log:
                    entries = [json.loads(line)["heartbeat"] for line in log if line.strip()]
            if len(entries) >= count:
                break
            time.sleep(0.2)
        return entries

    def heartbeat(self, x, blend, when, lines=0, edits=0, points=(0, 0)):
        heartbeat = core.resolve(core.Heartbeat("building", core.BLEND_LANGUAGE, x, 5, lines, edits=edits, added=points[0], removed=points[1]), blend)
        heartbeat["time"] = when
        return heartbeat

    def test_batches_reach_the_server(self):
        now = time.time()
        self.sender.submit([self.heartbeat(1, self.blend, now - 30, 2253001, 4), self.heartbeat(2, self.blend, now - 20, 98, 6)])
        self.sender.submit([self.heartbeat(3, "", now - 10)])
        entries = self.received(3)
        self.sender.stop()
        self.assertEqual(self.errors, [])
        self.assertEqual(sorted(h["lineno"] for h in entries), [1, 2, 3])
        by_line = {h["lineno"]: h for h in entries}
        self.assertEqual(by_line[1]["project"], "rocket")
        self.assertEqual([(by_line[n]["lines"], by_line[n]["human_line_changes"]) for n in (1, 2, 3)], [(2253001, 4), (98, 6), (0, 0)])
        self.assertIs(by_line[1]["is_write"], False)
        self.assertEqual(by_line[1]["category"], "building")
        self.assertEqual(os.path.normpath(by_line[3]["entity"]), core.UNSAVED_BLEND)
        self.assertFalse(by_line[3].get("project"))

    def test_points_reach_the_server_when_the_uploader_knows_them(self):
        now = time.time()
        knows = cli.finish(cli.knows_flag(cli.find_hackatime(), cli.POINTS_FLAG))
        self.sender.submit([self.heartbeat(1, self.blend, now - 30, 98, 4, (7, 3)), self.heartbeat(2, self.blend, now - 20, 98, 6, (0, 5))])
        entries = self.received(2)
        self.sender.stop()
        self.assertEqual(self.errors, [])
        points = {h["lineno"]: (h.get("line_additions"), h.get("line_deletions")) for h in entries}
        self.assertEqual(points, {1: (7, 3), 2: (0, 5)} if knows else {1: (None, None), 2: (None, None)})

    def test_stop_sends_what_is_left(self):
        now = time.time()
        self.sender.queue += [self.heartbeat(8, "", now - 5), self.heartbeat(9, "", now - 4)]
        self.sender.stop()
        entries = self.received(2)
        self.assertEqual(self.errors, [])
        self.assertEqual(sorted(h["lineno"] for h in entries), [8, 9])
        self.assertTrue(all(os.path.normpath(h["entity"]) == core.UNSAVED_BLEND for h in entries))

    def ai_chat(self, name, age):
        folder = os.path.join(self.home, name)
        path = os.path.join(folder, name + ".py")
        os.makedirs(folder, exist_ok=True)
        with open(path, "w", encoding="utf-8") as out:
            out.write("a\nb\n")
        start = datetime.now(timezone.utc) - age
        session, ids = str(uuid.uuid4()), [str(uuid.uuid4()) for _ in range(3)]
        messages = [
            ("user", {"role": "user", "content": "change it"}, {}),
            ("assistant", {
                "id": "msg_1", "type": "message", "role": "assistant", "model": "claude-sonnet-4-5",
                "content": [{"type": "tool_use", "id": "toolu_1", "name": "Edit", "input": {"file_path": path, "old_string": "a", "new_string": "a\nb"}}],
                "usage": {"input_tokens": 10, "output_tokens": 5},
            }, {}),
            ("user", {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "toolu_1", "content": "ok"}]}, {
                "toolUseResult": {
                    "filePath": path, "oldString": "a", "newString": "a\nb", "originalFile": "a\n",
                    "structuredPatch": [{"oldStart": 1, "oldLines": 1, "newStart": 1, "newLines": 2, "lines": ["-a", "+a", "+b"]}],
                },
            }),
        ]
        logs = os.path.join(self.home, ".claude", "projects", name)
        os.makedirs(logs)
        with open(os.path.join(logs, session + ".jsonl"), "w", encoding="utf-8") as out:
            for index, (kind, message, extra) in enumerate(messages):
                out.write(json.dumps({
                    "type": kind, "uuid": ids[index], "parentUuid": ids[index - 1] if index else None, "sessionId": session,
                    "cwd": folder, "version": "2.1.0", "gitBranch": "main", "userType": "external", "isSidechain": False,
                    "timestamp": (start + timedelta(seconds=index)).strftime("%Y-%m-%dT%H:%M:%S.000Z"), "message": message, **extra,
                }) + "\n")
        return path

    def test_sends_ai_chats_from_the_install_on_only(self):
        self.ai_chat("before", timedelta(days=200))
        self.sender.prepare()
        self.sender.next_update = None
        end = time.time() + 30
        while not cli.ai_start_date() and time.time() < end:
            self.sender.poll()
            time.sleep(0.1)
        self.assertTrue(cli.ai_start_date())
        time.sleep(1.5)
        self.ai_chat("after", timedelta(0))
        time.sleep(3)
        self.sender.submit([self.heartbeat(1, self.blend, time.time())])
        entries = self.received(2)
        self.sender.stop()
        self.assertEqual(self.errors, [])
        names = {os.path.basename(h["entity"]) for h in entries}
        self.assertEqual(names, {"after.py", "ship.blend"})

    def test_edits_next_to_an_ai_chat_stay_blender_time(self):
        self.sender.prepare()
        self.sender.next_update = None
        end = time.time() + 30
        while not cli.ai_start_date() and time.time() < end:
            self.sender.poll()
            time.sleep(0.1)
        time.sleep(1.5)
        self.ai_chat("rocket", timedelta(0))
        time.sleep(3)
        self.sender.submit([self.heartbeat(1, self.blend, time.time(), 98, 5)])
        entries = self.received(2)
        self.sender.stop()
        self.assertEqual(self.errors, [])
        categories = {os.path.basename(h["entity"]): h.get("category") for h in entries}
        self.assertEqual(categories, {"rocket.py": "ai coding", "ship.blend": "building"})


if __name__ == "__main__":
    unittest.main()
