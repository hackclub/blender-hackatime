import configparser
import hashlib
import json
import os
import platform
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import zipfile

RELEASE_URL = "https://github.com/hackclub/hackatime-cli/releases/latest/download"
CHECKSUMS = "checksums_sha256.txt"
HACKATIME = "hackatime-cli"
WAKATIME = "wakatime-cli"
FALLBACK_PATHS = ("/opt/wakatime/wakatime-cli-linux-amd64",)
DEFAULT_API_URL = "https://hackatime.hackclub.com/api/hackatime/v1"
DOWNLOAD_RETRY_SECONDS = 300.0
PROCESS_TIMEOUT_SECONDS = 600.0
OFFLINE_EXIT_CODES = (0, 102, 112)
PREPARE = "prepare"
AI_FLAG = "--sync-ai-disabled"
AI_KEY = "ai_logs_last_parsed_at"
AI_DATE = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d")
AI_WRITE_SECONDS = 30.0
AI_RETRY_SECONDS = 600.0
EARLIEST_CLOCK = 1796083200  # 2026-12-01; an earlier time means the clock is wrong

ARCHITECTURES = {
    "x86_64": "amd64",
    "amd64": "amd64",
    "aarch64": "arm64",
    "arm64": "arm64",
    "i386": "386",
    "i686": "386",
    "x86": "386",
}


def wakatime_home():
    home = os.environ.get("WAKATIME_HOME")
    if home:
        return os.path.expanduser(home)
    return os.path.expanduser("~")


def resource_dir():
    return os.path.join(wakatime_home(), ".wakatime")


def config_path():
    return os.path.join(wakatime_home(), ".wakatime.cfg")


def internal_path():
    """Where the uploader keeps its own values."""
    if os.environ.get("WAKATIME_HOME"):
        return os.path.join(wakatime_home(), "wakatime-internal.cfg")
    return os.path.join(resource_dir(), "wakatime-internal.cfg")


def build_name(flavor=HACKATIME):
    system = {"win32": "windows", "darwin": "darwin"}.get(sys.platform, "linux")
    machine = platform.machine().lower()
    arch = ARCHITECTURES.get(machine, "arm" if machine.startswith("arm") else machine)
    return f"{flavor}-{system}-{arch}"


def exe_suffix():
    return ".exe" if sys.platform == "win32" else ""


def usable(path):
    return os.path.isfile(path) and os.access(path, os.X_OK)


def find_hackatime():
    path = os.path.join(resource_dir(), build_name() + exe_suffix())
    return path if usable(path) else None


def find_wakatime():
    candidates = [
        os.path.join(resource_dir(), build_name(WAKATIME) + exe_suffix()),
        os.path.join(resource_dir(), WAKATIME + exe_suffix()),
        *FALLBACK_PATHS,
    ]
    return next((path for path in candidates if usable(path)), None)


def find_cli():
    return find_hackatime() or find_wakatime()


def is_wakatime(cli):
    return os.path.basename(cli).lower().startswith(WAKATIME)


def fetch(name, path):
    with urllib.request.urlopen(f"{RELEASE_URL}/{name}", timeout=60) as response, open(path, "wb") as out:
        shutil.copyfileobj(response, out)


def listed_checksum(text, name):
    for line in text.splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[1].lstrip("*") == name:
            return parts[0].lower()
    raise RuntimeError(f"the release does not list {name}")


def download_cli():
    member = build_name() + exe_suffix()
    name = build_name() + ".zip"
    target_dir = resource_dir()
    os.makedirs(target_dir, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target_dir) as tmp:
        archive = os.path.join(tmp, name)
        checksums = os.path.join(tmp, CHECKSUMS)
        fetch(CHECKSUMS, checksums)
        fetch(name, archive)
        with open(checksums, encoding="utf-8") as listed:
            wanted = listed_checksum(listed.read(), name)
        with open(archive, "rb") as downloaded:
            if hashlib.sha256(downloaded.read()).hexdigest() != wanted:
                raise RuntimeError("the download is not the file the release lists")
        with zipfile.ZipFile(archive) as zf:
            zf.extract(member, tmp)
        source = os.path.join(tmp, member)
        os.chmod(source, os.stat(source).st_mode | 0o755)
        target = os.path.join(target_dir, member)
        os.replace(source, target)
    return target


def read_config():
    parser = configparser.ConfigParser(interpolation=None, strict=False)
    try:
        parser.read(config_path(), encoding="utf-8")
    except (OSError, configparser.Error):
        return {}
    if not parser.has_section("settings"):
        return {}
    return dict(parser.items("settings"))


def ai_disabled():
    return read_config().get("sync_ai_disabled", "").strip().lower() == "true"


def ai_start_date():
    """Since when the uploader reads AI chat logs, "" if never set, None if that cannot be read."""
    parser = configparser.ConfigParser(interpolation=None, strict=False)
    try:
        with open(internal_path(), encoding="utf-8-sig") as internal:
            parser.read_file(internal)
    except FileNotFoundError:
        return ""
    except (OSError, UnicodeError, configparser.Error):
        return None
    date = parser.get("internal", AI_KEY, fallback="").strip()
    return date if AI_DATE.match(date) else ""


def quiet_options():
    return {"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {}


def write_ai_start_date(cli):
    date = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    # the uploader does the writing, as it has a lock on the file
    subprocess.run(
        [cli, "--config", internal_path(), "--config-section", "internal", "--config-write", f"{AI_KEY}={date}"],
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        timeout=AI_WRITE_SECONDS, **quiet_options(),
    )


def knows_ai_flag(cli):
    if not is_wakatime(cli):
        return True
    try:
        text = subprocess.run([cli, "--help"], stdin=subprocess.DEVNULL, capture_output=True, timeout=10, **quiet_options()).stdout
    except (OSError, subprocess.SubprocessError):
        return True
    return AI_FLAG.encode() in text


def server_args(cli):
    # wakatime-cli needs the address, as its own default is another server
    if is_wakatime(cli) and not read_config().get("api_url"):
        return ["--api-url", DEFAULT_API_URL]
    return []


def update_settings(text, values):
    lines = text.splitlines()
    missing = set(values)
    start = None
    end = len(lines)
    for index, line in enumerate(lines):
        stripped = line.strip()
        if not (stripped.startswith("[") and stripped.endswith("]")):
            continue
        if start is None and stripped[1:-1].strip().lower() == "settings":
            start = index
        elif start is not None:
            end = index
            break
    if start is None:
        if lines and lines[-1].strip():
            lines.append("")
        lines.append("[settings]")
        start = len(lines) - 1
        end = len(lines)
    for index in range(start + 1, end):
        line = lines[index]
        if line[:1] in ("#", ";", " ", "\t") or "=" not in line:
            continue
        key = line.split("=", 1)[0].strip().lower()
        if key in values:
            lines[index] = f"{key} = {values[key]}"
            missing.discard(key)
    insert_at = end
    while insert_at > start + 1 and not lines[insert_at - 1].strip():
        insert_at -= 1
    lines[insert_at:insert_at] = [f"{key} = {value}" for key, value in values.items() if key in missing]
    return "\n".join(lines) + "\n"


def write_config(values):
    path = config_path()
    try:
        with open(path, encoding="utf-8") as existing:
            text = existing.read()
    except FileNotFoundError:
        text = ""
    updated = update_settings(text, values)
    directory = os.path.dirname(path) or "."
    handle, temporary = tempfile.mkstemp(dir=directory, prefix=".wakatime.cfg.")
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as out:
            out.write(updated)
        try:
            os.chmod(temporary, 0o600)
        except OSError:
            pass
        os.replace(temporary, path)
    except BaseException:
        try:
            os.remove(temporary)
        except OSError:
            pass
        raise


def heartbeat_args(heartbeat):
    args = [
        "--entity", heartbeat["entity"],
        "--entity-type", heartbeat["type"],
        "--category", heartbeat["category"],
        "--lineno", str(heartbeat["lineno"]),
        "--cursorpos", str(heartbeat["cursorpos"]),
        "--lines-in-file", str(heartbeat["lines"]),
        "--time", f"{heartbeat['time']:.3f}",
        "--write=true" if heartbeat["is_write"] else "--write=false",
    ]
    if heartbeat["alternate_project"]:
        args += ["--alternate-project", heartbeat["alternate_project"]]
    if heartbeat["language"]:
        args += ["--language", heartbeat["language"]]
    if heartbeat["is_unsaved_entity"]:
        args.append("--is-unsaved-entity")
    return args


def extra_heartbeat(heartbeat):
    return {key: value for key, value in heartbeat.items() if value is not None}


class Sender:
    def __init__(self, plugin, log=print):
        self.plugin = plugin
        self.log = log
        self.queue = queue.Queue()
        self.thread = None
        self.lock = threading.Lock()
        self.cli = None
        self.download_failed_at = None
        self.ai_tried_at = None
        self.last_error = ""
        self.logged = None

    def prepare(self):
        self._put(PREPARE)

    def submit(self, heartbeats):
        if heartbeats:
            self._put(list(heartbeats))

    def stop(self):
        with self.lock:
            thread, self.thread = self.thread, None
        leftover, _ = self._drain()
        if thread is not None and thread.is_alive():
            self.queue.put(None)
        if not leftover:
            return
        cli = self.cli if self.cli and os.path.isfile(self.cli) else find_cli()
        if not cli:
            return
        try:
            self._spawn(cli, leftover, wait=False)
        except Exception as exc:
            self._report(str(exc))

    def _put(self, item):
        with self.lock:
            if self.thread is None or not self.thread.is_alive():
                self.thread = threading.Thread(target=self._run, name="blender-hackatime", daemon=True)
                self.thread.start()
            self.queue.put(item)

    def _drain(self):
        batch = []
        while True:
            try:
                item = self.queue.get_nowait()
            except queue.Empty:
                return batch, False
            if item is None:
                return batch, True
            if isinstance(item, list):
                batch.extend(item)

    def _run(self):
        while True:
            item = self.queue.get()
            if item is None:
                return
            batch = item if isinstance(item, list) else []
            more, stopped = self._drain()
            batch.extend(more)
            try:
                cli = self._find_or_download()
                if cli:
                    self._set_ai_start(cli)
                if cli and batch:
                    self._spawn(cli, batch, wait=True)
            except Exception as exc:
                self._report(str(exc))
            if stopped:
                return

    def _report(self, message):
        self.last_error = message
        if message != self.logged:
            self.logged = message
            self.log(f"Blender Hackatime: {message}")

    def _find_or_download(self):
        self.cli = find_hackatime()
        if self.cli:
            return self.cli
        now = time.monotonic()
        if self.download_failed_at is None or now - self.download_failed_at >= DOWNLOAD_RETRY_SECONDS:
            try:
                self.cli = download_cli()
                return self.cli
            except Exception as exc:
                self.download_failed_at = now
                self._report(f"could not download {HACKATIME}: {exc}")
        self.cli = find_wakatime()
        return self.cli

    def _set_ai_start(self, cli):
        """Without a start date the uploader would also send AI chats from before the install."""
        if ai_disabled() or ai_start_date() != "" or time.time() < EARLIEST_CLOCK:
            return
        now = time.monotonic()
        if self.ai_tried_at is not None and now - self.ai_tried_at < AI_RETRY_SECONDS:
            return
        # a file that is just being saved looks empty for a moment
        time.sleep(0.1)
        if ai_start_date() != "":
            return
        self.ai_tried_at = now
        try:
            write_ai_start_date(cli)
        except (OSError, subprocess.SubprocessError) as exc:
            self._report(f"could not record a start date for AI chat logs: {exc}")

    def _spawn(self, cli, batch, wait):
        first, extra = batch[0], batch[1:]
        args = [cli, *heartbeat_args(first), "--plugin", self.plugin, *server_args(cli)]
        if not ai_start_date() and knows_ai_flag(cli):
            args.append(AI_FLAG)
        if extra:
            args.append("--extra-heartbeats")
        options = {"stdout": subprocess.DEVNULL, "stderr": subprocess.PIPE if wait else subprocess.DEVNULL, **quiet_options()}
        if sys.platform != "win32" and not wait:
            options["start_new_session"] = True
        if extra:
            with tempfile.TemporaryFile() as stdin:
                stdin.write(json.dumps([extra_heartbeat(h) for h in extra]).encode() + b"\n")
                stdin.seek(0)
                process = subprocess.Popen(args, stdin=stdin, **options)
        else:
            process = subprocess.Popen(args, stdin=subprocess.DEVNULL, **options)
        if not wait:
            return
        try:
            _, stderr = process.communicate(timeout=PROCESS_TIMEOUT_SECONDS)
        except subprocess.TimeoutExpired:
            process.kill()
            process.communicate()
            raise RuntimeError(f"{os.path.basename(cli)} timed out")
        if process.returncode not in OFFLINE_EXIT_CODES:
            message = stderr.decode(errors="replace").strip().splitlines()
            raise RuntimeError(f"{os.path.basename(cli)} exited with {process.returncode}: {message[-1] if message else ''}")
        self.last_error = ""
        self.logged = None
