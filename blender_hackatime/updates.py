import hashlib
import json
import os
import re
import shutil
import tempfile
import threading
import time
import urllib.request

RELEASES_URL = "https://github.com/wally-hc/blender-hackatime/releases"
LATEST = "latest.json"
CHECK_SECONDS = 86400.0
RETRY_SECONDS = 3600.0
TIMEOUT_SECONDS = 30
MAX_BYTES = 20_000_000
VERSION = re.compile(r"\d{1,6}\.\d{1,6}\.\d{1,6}")
CHECKSUM = re.compile(r"[0-9a-f]{64}")


def numbers(version):
    if not isinstance(version, str) or not VERSION.fullmatch(version):
        raise ValueError(f"not a version: {version!r}")
    return tuple(int(part) for part in version.split("."))


def fetch(url):
    with urllib.request.urlopen(url, timeout=TIMEOUT_SECONDS) as response:
        data = response.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise RuntimeError("the download is too large")
    return data


def read_latest(data):
    latest = json.loads(data)
    if not isinstance(latest, dict):
        raise ValueError("the update information is not readable")
    numbers(latest.get("version"))
    numbers(latest.get("blender_version_min"))
    if not isinstance(latest.get("sha256"), str) or not CHECKSUM.fullmatch(latest["sha256"]):
        raise ValueError("the update information has no checksum")
    return latest


class Updater:
    def __init__(self, version, blender_version, clock=time.monotonic):
        self.version = version
        self.blender_version = tuple(blender_version)
        self.clock = clock
        self.latest = None
        self.file = None
        self.error = ""
        self.busy = ""
        self.next_check = clock()

    def due(self):
        return not self.busy and not self.file and self.clock() >= self.next_check

    def status(self):
        return (self.latest and self.latest["version"], self.file, self.error, self.busy)

    def check(self):
        self.next_check = self.clock() + RETRY_SECONDS
        latest = read_latest(fetch(f"{RELEASES_URL}/latest/download/{LATEST}"))
        newer = numbers(latest["version"]) > numbers(self.version)
        fits = numbers(latest["blender_version_min"]) <= self.blender_version
        self.latest = latest if newer and fits else None
        self.next_check = self.clock() + CHECK_SECONDS

    def download(self):
        latest = self.latest
        if latest is None:
            return
        self.error = ""
        version = latest["version"]
        name = f"blender_hackatime-{version}.zip"
        try:
            data = fetch(f"{RELEASES_URL}/download/v{version}/{name}")
            if hashlib.sha256(data).hexdigest() != latest["sha256"]:
                raise RuntimeError("the download is not the file the release lists")
            path = os.path.join(tempfile.mkdtemp(prefix="blender-hackatime-"), name)
            with open(path, "wb") as out:
                out.write(data)
            self.file = path
        except Exception as exc:
            self.error = f"could not download the update: {exc}"
            self.next_check = self.clock()

    def start(self, job, label):
        if self.busy:
            return
        self.busy = label

        def run():
            try:
                job()
            except Exception:
                pass
            finally:
                self.busy = ""

        threading.Thread(target=run, name="blender-hackatime-update", daemon=True).start()

    def take_file(self):
        path, self.file = self.file, None
        return path


def remove_file(path):
    shutil.rmtree(os.path.dirname(path), ignore_errors=True)
