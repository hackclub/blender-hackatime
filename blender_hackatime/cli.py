import codecs
import configparser
import glob
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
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
UPDATE_SECONDS = 14400.0
UPDATE_RETRY_SECONDS = 3600.0
UPDATE = "update"
INSTALLED_FILE = "blender-hackatime-installed.json"
LOCAL_BUILD = b"<local-build>"
VERSION_SECONDS = 10.0
PLACE_TRIES = 20
PLACE_SECONDS = 0.1
PROCESS_TIMEOUT_SECONDS = 600.0
OFFLINE_EXIT_CODES = (0, 102, 112)
EXIT_REASONS = {
    103: "your .wakatime.cfg cannot be read",
    104: "your API key is missing or wrong, set it again",
}
SEND_RETRY_SECONDS = 60.0
MAX_WAITING = 1000
WAITING_FILE = "blender-hackatime-waiting.json"
AI_FLAG = "--sync-ai-disabled"
EDITS_FLAG = "--human-line-changes"
POINTS_FLAG = "--line-additions"
REMOVED_FLAG = "--line-deletions"
AI_KEY = "ai_logs_last_parsed_at"
AI_DATE = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d")
AI_WRITE_SECONDS = 30.0
AI_RECHECK_SECONDS = 0.1
FLAGS_SECONDS = 10.0
POLL_SECONDS = 0.02
AI_RETRY_SECONDS = 600.0
EARLIEST_CLOCK = 1796083200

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


def file_checksum(path):
    with open(path, "rb") as data:
        return hashlib.file_digest(data, "sha256").hexdigest()


def write_json(name, value):
    handle, temporary = tempfile.mkstemp(dir=resource_dir(), prefix=name + ".")
    with os.fdopen(handle, "w", encoding="utf-8") as out:
        json.dump(value, out)
    os.replace(temporary, os.path.join(resource_dir(), name))


def is_installed(target, wanted):
    try:
        with open(os.path.join(resource_dir(), INSTALLED_FILE), encoding="utf-8") as saved:
            return json.load(saved) == {"zip": wanted, "program": file_checksum(target)}
    except (OSError, ValueError):
        return False


def is_own_build(target):
    if os.path.islink(target):
        return True
    try:
        shown = subprocess.run([target, "--version"], capture_output=True, timeout=VERSION_SECONDS, **quiet_options())
    except (OSError, subprocess.SubprocessError):
        return False
    return LOCAL_BUILD in shown.stdout


def remove_old(target):
    for path in glob.glob(glob.escape(target) + ".*.old"):
        try:
            os.remove(path)
        except OSError:
            pass


def swap(source, target, old):
    try:
        os.replace(source, target)
        return
    except PermissionError:
        os.replace(target, old)
    try:
        os.replace(source, target)
    except OSError:
        os.replace(old, target)
        raise


def put_in_place(source, target):
    old = f"{target}.{os.getpid()}.old"
    for tries_left in reversed(range(PLACE_TRIES)):
        try:
            swap(source, target, old)
            return
        except OSError:
            if not tries_left:
                raise
            time.sleep(PLACE_SECONDS)


def download_cli(update=False):
    member = build_name() + exe_suffix()
    name = build_name() + ".zip"
    target_dir = resource_dir()
    target = os.path.join(target_dir, member)
    os.makedirs(target_dir, exist_ok=True)
    remove_old(target)
    with tempfile.TemporaryDirectory(dir=target_dir) as tmp:
        archive = os.path.join(tmp, name)
        checksums = os.path.join(tmp, CHECKSUMS)
        fetch(CHECKSUMS, checksums)
        with open(checksums, encoding="utf-8") as listed:
            wanted = listed_checksum(listed.read(), name)
        if update and (is_installed(target, wanted) or is_own_build(target)):
            return target
        fetch(name, archive)
        if file_checksum(archive) != wanted:
            raise RuntimeError("the download is not the file the release lists")
        with zipfile.ZipFile(archive) as zf:
            zf.extract(member, tmp)
        source = os.path.join(tmp, member)
        os.chmod(source, os.stat(source).st_mode | 0o755)
        program = file_checksum(source)
        put_in_place(source, target)
        write_json(INSTALLED_FILE, {"zip": wanted, "program": program})
    return target


def config_text():
    with open(config_path(), "rb") as existing:
        data = existing.read()
    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return data.decode("utf-16", "replace")
    return data.decode("utf-8-sig", "surrogateescape")


def read_config():
    parser = configparser.ConfigParser(interpolation=None, strict=False)
    try:
        parser.read_string(config_text())
    except (OSError, configparser.Error):
        return {}
    if not parser.has_section("settings"):
        return {}
    return dict(parser.items("settings"))


def ai_disabled():
    return read_config().get("sync_ai_disabled", "").strip().lower() == "true"


def ai_start_date():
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
    return {"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {"start_new_session": True}


def last_line(output):
    lines = output.decode(errors="replace").strip().splitlines()
    return lines[-1] if lines else ""


def run(args, timeout, given=None, started=None):
    with tempfile.TemporaryFile() as stdin, tempfile.TemporaryFile() as stdout, tempfile.TemporaryFile() as stderr:
        stdin.write(given or b"")
        stdin.seek(0)
        process = subprocess.Popen(args, stdin=stdin, stdout=stdout, stderr=stderr, **quiet_options())
        if started:
            started()
        end = time.monotonic() + timeout
        while process.poll() is None:
            if time.monotonic() >= end:
                process.kill()
                process.wait()
                raise RuntimeError(f"{os.path.basename(args[0])} timed out")
            yield
        stdout.seek(0)
        stderr.seek(0)
        return subprocess.CompletedProcess(args, process.returncode, stdout.read(), stderr.read())


def run_helper(script, *args):
    if not sys.executable:
        raise RuntimeError("this Blender comes without its own Python")
    done = yield from run([sys.executable, "-I", os.path.abspath(script), *args], PROCESS_TIMEOUT_SECONDS)
    if done.returncode:
        raise RuntimeError(last_line(done.stderr) or f"the helper exited with {done.returncode}")
    return done.stdout


def finish(job):
    while True:
        try:
            next(job)
        except StopIteration as done:
            return done.value
        time.sleep(POLL_SECONDS)


def write_ai_start_date(cli):
    date = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    args = [cli, "--config", internal_path(), "--config-section", "internal", "--config-write", f"{AI_KEY}={date}"]
    yield from run(args, AI_WRITE_SECONDS)


def knows_flag(cli, flag):
    if flag != POINTS_FLAG and not is_wakatime(cli):
        return True
    try:
        shown = yield from run([cli, "--help"], FLAGS_SECONDS)
    except (OSError, RuntimeError):
        return flag != POINTS_FLAG
    return flag.encode() in shown.stdout


def server_args(cli):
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
        text = config_text()
    except FileNotFoundError:
        text = ""
    updated = update_settings(text, values)
    directory = os.path.dirname(path) or "."
    handle, temporary = tempfile.mkstemp(dir=directory, prefix=".wakatime.cfg.")
    try:
        with os.fdopen(handle, "w", encoding="utf-8", errors="surrogateescape", newline="\n") as out:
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


def waiting_path():
    return os.path.join(resource_dir(), WAITING_FILE)


def save_waiting(heartbeats):
    os.makedirs(resource_dir(), exist_ok=True)
    heartbeats = take_waiting() + heartbeats
    write_json(WAITING_FILE, heartbeats[-MAX_WAITING:])


def take_waiting():
    claimed = f"{waiting_path()}.{os.getpid()}"
    try:
        os.replace(waiting_path(), claimed)
    except OSError:
        return []
    try:
        with open(claimed, encoding="utf-8") as saved:
            heartbeats = json.load(saved)
        return [h for h in heartbeats if isinstance(h, dict) and "entity" in h]
    except (OSError, ValueError, TypeError):
        return []
    finally:
        try:
            os.remove(claimed)
        except OSError:
            pass


class Sender:
    def __init__(self, plugin, log=print, online=lambda: True):
        self.plugin = plugin
        self.online = online
        self.log = log
        self.queue = []
        self.batch = []
        self.job = None
        self.cli = None
        self.download_failed_at = None
        self.retry_at = None
        self.ai_tried_at = None
        self.last_error = ""
        self.logged = None
        self.updating = None
        self.next_update = None
        self.update_problem = None

    def prepare(self):
        self.next_update = time.monotonic()
        if self.online():
            self.queue = take_waiting() + self.queue
        if self.job is None:
            self.job = self._work()

    def submit(self, heartbeats):
        self.queue.extend(heartbeats)
        self.poll()

    def poll(self):
        self._poll_update()
        while self.job is not None or self.queue:
            if self.job is None:
                if self.retry_at is not None and time.monotonic() < self.retry_at:
                    return
                self.job = self._work()
            try:
                next(self.job)
                return
            except StopIteration:
                pass
            except OSError as exc:
                self._keep()
                self._report(str(exc))
            except Exception as exc:
                self._report(str(exc))
            self.job = None
            self.batch = []

    def _poll_update(self):
        if self.updating is None:
            waiting = self.next_update is None or time.monotonic() < self.next_update
            if waiting or self.job is not None or not self.online() or not find_hackatime():
                return
            self.next_update = time.monotonic() + UPDATE_RETRY_SECONDS
            self.updating = self._update()
        try:
            next(self.updating)
            return
        except StopIteration:
            self.update_problem = None
        except Exception as exc:
            problem = str(exc)
            if problem != self.update_problem:
                self.update_problem = problem
                self.log(f"Blender Hackatime: could not update {HACKATIME}: {problem}")
        self.updating = None

    def _update(self):
        yield from run_helper(__file__, UPDATE)
        self.next_update = time.monotonic() + UPDATE_SECONDS

    def _keep(self):
        if self.batch:
            self.queue = (self.batch + self.queue)[-MAX_WAITING:]
            self.batch = []
            self.retry_at = time.monotonic() + SEND_RETRY_SECONDS

    def _started(self):
        self.batch = []
        self.retry_at = None

    def stop(self):
        self.job = None
        self.updating = None
        self.next_update = None
        leftover = self.batch + self.queue
        self.batch, self.queue = [], []
        if not leftover:
            return
        try:
            cli = find_cli() if self.online() else None
            if cli:
                self._leave(cli, leftover)
                return
        except Exception as exc:
            self._report(str(exc))
        try:
            save_waiting(leftover)
        except Exception as exc:
            self._report(str(exc))

    def _work(self):
        if not self.online():
            while not self.online():
                self.queue = self.queue[-MAX_WAITING:]
                yield
            self.queue = take_waiting() + self.queue
        self.batch, self.queue = self.queue, []
        cli = yield from self._find_or_download()
        if cli:
            yield from self._set_ai_start(cli)
        if not cli:
            self._keep()
        elif self.batch:
            yield from self._send(cli)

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
                yield from run_helper(__file__)
                self.cli = find_hackatime()
                if self.cli:
                    return self.cli
                raise RuntimeError("the downloaded file is missing")
            except Exception as exc:
                self.download_failed_at = now
                self._report(f"could not download {HACKATIME}: {exc}")
        self.cli = find_wakatime()
        return self.cli

    def _set_ai_start(self, cli):
        if ai_disabled() or ai_start_date() != "" or time.time() < EARLIEST_CLOCK:
            return
        now = time.monotonic()
        if self.ai_tried_at is not None and now - self.ai_tried_at < AI_RETRY_SECONDS:
            return
        while time.monotonic() - now < AI_RECHECK_SECONDS:
            yield
        if ai_start_date() != "":
            return
        self.ai_tried_at = now
        try:
            yield from write_ai_start_date(cli)
        except (OSError, RuntimeError) as exc:
            self._report(f"could not record a start date for AI chat logs: {exc}")

    def _command(self, cli, batch):
        first, extra = batch[0], batch[1:]
        args = [cli, *heartbeat_args(first), "--plugin", self.plugin, *server_args(cli)]
        if not ai_start_date() and (yield from knows_flag(cli, AI_FLAG)):
            args.append(AI_FLAG)
        if first.get("human_line_changes") is not None and (yield from knows_flag(cli, EDITS_FLAG)):
            args += [EDITS_FLAG, str(first["human_line_changes"])]
        if first.get("line_additions") is not None and (yield from knows_flag(cli, POINTS_FLAG)):
            args += [POINTS_FLAG, str(first["line_additions"]), REMOVED_FLAG, str(first["line_deletions"])]
        if not extra:
            return args, b""
        return [*args, "--extra-heartbeats"], json.dumps([extra_heartbeat(h) for h in extra]).encode() + b"\n"

    def _send(self, cli):
        args, given = yield from self._command(cli, self.batch)
        done = yield from run(args, PROCESS_TIMEOUT_SECONDS, given, self._started)
        if done.returncode not in OFFLINE_EXIT_CODES:
            reason = EXIT_REASONS.get(done.returncode) or last_line(done.stderr) or "see wakatime.log"
            raise RuntimeError(f"{os.path.basename(cli)} exited with {done.returncode}: {reason}")
        self.last_error = ""
        self.logged = None

    def _leave(self, cli, batch):
        args, given = finish(self._command(cli, batch))
        with tempfile.TemporaryFile() as stdin:
            stdin.write(given)
            stdin.seek(0)
            subprocess.Popen(args, stdin=stdin, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **quiet_options())


def main(args):
    download_cli(update=UPDATE in args)


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except Exception as exc:
        sys.exit(str(exc))
