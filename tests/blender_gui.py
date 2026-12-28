import glob
import importlib
import json
import os
import sys
import threading
import time
import traceback

import bpy

MODULE = os.environ.get("BLENDER_HACKATIME_MODULE", "bl_ext.user_default.blender_hackatime")
LOG = os.environ["FAKE_HACKATIME_LOG"]
ROOT = os.environ.get("TEST_ROOT", "/tmp/bh-gui")
LIFETIME = float(os.environ.get("LISTENER_LIFETIME", "3"))
AUTOSAVE_WAIT = float(os.environ.get("AUTOSAVE_WAIT", "0"))

hooks = importlib.import_module(MODULE + ".hooks")
hooks.LISTENER_LIFETIME = 100000
failures = []
facts = {}


def check(name, condition, detail=""):
    print(("PASS " if condition else "FAIL ") + name + (f" ({detail})" if detail and not condition else ""), flush=True)
    if not condition:
        failures.append(name)


def received():
    if not os.path.exists(LOG):
        return []
    with open(LOG, encoding="utf-8") as log:
        return [json.loads(line)["heartbeat"] for line in log if line.strip()]


def window():
    return bpy.context.window_manager.windows[0]


def area_of(kind):
    return max((a for a in window().screen.areas if a.type == kind), key=lambda a: a.width * a.height)


def center(area):
    return area.x + area.width // 2, area.y + area.height // 2


def simulate(kind, value, x, y, unicode=""):
    if unicode:
        window().event_simulate(kind, value, x=x, y=y, unicode=unicode)
    else:
        window().event_simulate(kind, value, x=x, y=y)


def click(x, y):
    simulate("MOUSEMOVE", "NOTHING", x, y)
    simulate("LEFTMOUSE", "PRESS", x, y)
    simulate("LEFTMOUSE", "RELEASE", x, y)


def call(op, **kwargs):
    win = window()
    with bpy.context.temp_override(window=win, screen=win.screen):
        return op(**kwargs)


def wait_count(count, timeout=30):
    end = time.time() + timeout
    while time.time() < end:
        if len(received()) >= count:
            return
        yield 0.25


def steps():
    os.makedirs(os.path.join(ROOT, "garden"), exist_ok=True)
    blend = os.path.join(ROOT, "garden", "shed.blend")
    yield 2.0
    win = window()
    facts["height"] = win.height
    check("listener running", win.as_pointer() in hooks.state.listeners, str(hooks.state.listeners))

    view = area_of("VIEW_3D")
    vx, vy = center(view)
    click(vx, vy)
    yield 1.0
    check("unsaved click held back", len(received()) == 0 and len(hooks.state.tracker.pending) == 1, f"{received()} {hooks.state.tracker.pending}")

    call(bpy.ops.wm.save_as_mainfile, filepath=blend)
    yield from wait_count(2)
    got = received()
    check("first save sends click + write", len(got) == 2, str(got))
    if len(got) >= 2:
        clicked, write = got[0], got[1]
        check("click entity", clicked.get("entity") == blend, clicked.get("entity"))
        check("click lineno is mouse x", clicked.get("lineno") == vx, f"{clicked.get('lineno')} vs {vx}")
        check("click cursorpos is flipped mouse y", clicked.get("cursorpos") == win.height - 1 - vy, f"{clicked.get('cursorpos')} vs {win.height - 1 - vy}")
        check("click lines is the scene size", clicked.get("lines") == 8, clicked.get("lines"))
        check("first click has no edits yet", clicked.get("human_line_changes") == 0, clicked.get("human_line_changes"))
        check("first click adds no points", (clicked.get("line_additions"), clicked.get("line_deletions")) in ((0, 0), (None, None)), str(clicked))
        check("click category building", clicked.get("category") == "building", clicked.get("category"))
        check("click language", clicked.get("language") == "Blender", clicked.get("language"))
        check("click project", clicked.get("project") == "garden", clicked.get("project"))
        check("click is_write false", clicked.get("is_write") is False, clicked.get("is_write"))
        check("write is_write true", write.get("is_write") is True, write.get("is_write"))
        check("write uses last mouse position", write.get("lineno") == vx, write.get("lineno"))

    click(vx + 5, vy + 5)
    yield 1.0
    check("repeat click within interval skipped", len(received()) == 2, str(len(received())))

    call(bpy.ops.object.mode_set, mode="SCULPT") if bpy.context.object else None
    mode_ok = bpy.context.mode == "SCULPT"
    click(vx + 10, vy - 10)
    yield from wait_count(3)
    got = received()
    if mode_ok:
        check("sculpt click is designing", len(got) >= 3 and got[2].get("category") == "designing", str(got[2:]))
    else:
        check("sculpt mode available", False, bpy.context.mode)
    call(bpy.ops.object.mode_set, mode="OBJECT")
    yield 0.5

    other = min((a for a in win.screen.areas if a.type != "VIEW_3D"), key=lambda a: -a.width * a.height)
    other.type = "TEXT_EDITOR"
    text = bpy.data.texts.new("garden_tools.py")
    other.spaces.active.text = text
    yield 0.5
    tx, ty = center(other)
    simulate("MOUSEMOVE", "NOTHING", tx, ty)
    for ch in "hi":
        simulate(ch.upper(), "PRESS", tx, ty, unicode=ch)
        simulate(ch.upper(), "RELEASE", tx, ty)
    yield from wait_count(4)
    got = received()
    hb = got[3] if len(got) >= 4 else {}
    check("typing sends coding", bool(hb) and hb.get("category") in (None, "coding") and hb.get("language") == "Python", str(hb))
    check("typed text content", text.as_string() == "hi", repr(text.as_string()))
    check("typing entity", hb.get("entity") == blend + os.sep + "garden_tools.py", hb.get("entity"))
    check("typing lineno 1-based", hb.get("lineno") == 1, hb.get("lineno"))
    check("typing cursorpos after keys", hb.get("cursorpos") in (2, 3), hb.get("cursorpos"))
    check("typing lines", hb.get("lines") == 1, hb.get("lines"))
    check("typing language", hb.get("language") == "Python", hb.get("language"))

    simulate("RET", "PRESS", tx, ty)
    simulate("RET", "RELEASE", tx, ty)
    yield 0.5
    call(bpy.ops.wm.save_mainfile)
    yield from wait_count(5)
    got = received()
    hb = got[4] if len(got) >= 5 else {}
    check("save over text editor writes the internal script", hb.get("is_write") is True and hb.get("entity") == blend + os.sep + "garden_tools.py" and hb.get("lineno") == 2, str(hb))

    cube = bpy.context.view_layer.objects.active
    if cube is not None:
        name = cube.name
        call(bpy.ops.ed.undo_push, message="before move")
        cube.location.x = 5.0
        call(bpy.ops.ed.undo_push, message="move")
        simulate("MOUSEMOVE", "NOTHING", vx, vy)
        window().event_simulate("Z", "PRESS", x=vx, y=vy, ctrl=True)
        window().event_simulate("Z", "RELEASE", x=vx, y=vy, ctrl=True)
        yield 1.0
        moved = bpy.data.objects[name].location.x
        check("ctrl+z still undoes with the listener running", abs(moved) < 1e-4, str(moved))

    if LIFETIME < 1000:
        hooks.LISTENER_LIFETIME = LIFETIME
        hooks.state.listen_until = 0.0
        starts = []
        original = hooks.start_listeners

        def counting():
            before = set(hooks.state.listeners)
            original()
            starts.extend(hooks.state.listeners - before)

        hooks.start_listeners = counting
        for _ in range(int(LIFETIME * 2) + 6):
            simulate("MOUSEMOVE", "NOTHING", vx, vy)
            yield 0.5
        hooks.start_listeners = original
        check("listener stopped and restarted", len(starts) >= 1 and win.as_pointer() in hooks.state.listeners, f"{starts} {hooks.state.listeners}")
        click(vx + 1, vy)
        yield 1.0
        check("events still handled after restart", hooks.state.scene_pointer is not None and hooks.state.scene_pointer[1] == vx + 1, str(hooks.state.scene_pointer))

    if AUTOSAVE_WAIT:
        prefs = bpy.context.preferences.filepaths
        prefs.use_auto_save_temporary_files = True
        prefs.auto_save_time = 1
        call(bpy.ops.wm.save_mainfile)
        call(bpy.ops.wm.window_new)
        yield 2.0
        check("every window listens", len(hooks.state.listeners) == len(bpy.context.window_manager.windows) == 2 or LIFETIME < 1000, str(hooks.state.listeners))
        started = time.time()
        bases = {os.path.dirname(bpy.app.tempdir.rstrip("/\\")), "/tmp", prefs.temporary_directory or "/tmp"}
        name = os.path.splitext(os.path.basename(bpy.data.filepath))[0] + "_*autosave.blend"
        click(vx + 2, vy + 2)
        yield 0.5
        call(bpy.ops.ed.undo_push, message="autosave test")
        found = []
        while time.time() - started < AUTOSAVE_WAIT and not found:
            simulate("MOUSEMOVE", "NOTHING", vx + int(time.time()) % 20, vy)
            found = [p for base in bases for p in glob.glob(os.path.join(base, name)) if os.path.getmtime(p) >= started]
            yield 1.0
        facts["autosave"] = found
        print(f"AUTOSAVE {found}", flush=True)
        check("autosave ran" if LIFETIME < 1000 else "autosave blocked without restarts", bool(found) == (LIFETIME < 1000), str(found))
        second = bpy.context.window_manager.windows[-1]
        with bpy.context.temp_override(window=second, screen=second.screen):
            bpy.ops.wm.window_close()
        yield 1.0


def lifecycle_steps():
    win = window()
    vx, vy = center(area_of("VIEW_3D"))
    count = len(received())
    call(bpy.ops.preferences.addon_disable, module=MODULE)
    yield 0.5
    click(vx, vy)
    yield 1.0
    check("no heartbeat while disabled", len(received()) == count, str(len(received())))
    call(bpy.ops.preferences.addon_enable, module=MODULE)
    enabled = importlib.import_module(MODULE + ".hooks")
    yield 1.5
    check("listener back after re-enable", window().as_pointer() in enabled.state.listeners, str(enabled.state.listeners))
    click(vx + 3, vy + 3)
    yield from wait_count(count + 1)
    check("heartbeat after re-enable", len(received()) == count + 1, str(len(received())))
    check("no background threads", threading.active_count() == 1, str(threading.enumerate()))

    call(bpy.ops.wm.read_homefile)
    loaded = importlib.import_module(MODULE + ".hooks")
    loaded.LISTENER_LIFETIME = 60.0
    loaded.state.listen_until = 0.0
    yield 2.0
    qx, qy = center(area_of("VIEW_3D"))
    click(qx, qy)
    yield 1.0
    check("unsaved click queued before quit", len(loaded.state.tracker.pending) == 1, str(loaded.state.tracker.pending))


def edit_steps():
    loaded = importlib.import_module(MODULE + ".hooks")
    loaded.LISTENER_LIFETIME = 60.0
    tracker = loaded.state.tracker
    original = tracker.edited
    edits = []

    def counted():
        edits.append(1)
        original()

    tracker.edited = counted
    x, y = center(area_of("VIEW_3D"))

    def expect(name, count):
        check(f"edits: {name}", len(edits) == count, f"{len(edits)} instead of {count}")
        edits.clear()
        loaded.state.input_seen = False

    def tap(key, tx=x, ty=y, **keys):
        window().event_simulate(key, "PRESS", x=tx, y=ty, **keys)
        window().event_simulate(key, "RELEASE", x=tx, y=ty, **keys)

    def drag(distance):
        for step in range(8):
            simulate("MOUSEMOVE", "NOTHING", x + step * distance, y)
            yield 0.05

    def choose_cube():
        cube = bpy.data.objects["Cube"]
        cube.select_set(True)
        bpy.context.view_layer.objects.active = cube

    choose_cube()
    yield 0.5
    expect("nothing before any input", 0)
    click(x + 250, y + 150)
    yield 0.6
    click(x, y)
    yield 0.6
    expect("selecting", 0)
    simulate("MIDDLEMOUSE", "PRESS", x, y)
    yield from drag(6)
    simulate("MIDDLEMOUSE", "RELEASE", x + 42, y)
    yield 0.4
    expect("looking around", 0)

    choose_cube()
    yield 0.3
    tap("G")
    yield from drag(10)
    tap("LEFTMOUSE", x + 70)
    yield 0.6
    check("the cube moved", bpy.data.objects["Cube"].location.length > 0.01, str(bpy.data.objects["Cube"].location))
    expect("one drag", 1)
    tap("Z", ctrl=True)
    yield 0.6
    expect("undo", 1)
    choose_cube()
    yield 0.3
    tap("G")
    yield 0.2
    tap("X")
    yield from drag(10)
    tap("LEFTMOUSE", x + 70)
    yield 0.6
    expect("one drag along an axis", 1)

    choose_cube()
    yield 0.3
    tap("TAB")
    yield 0.6
    check("in edit mode", bpy.context.mode == "EDIT_MESH", bpy.context.mode)
    tap("A", alt=True)
    yield 0.4
    tap("A")
    yield 0.4
    expect("edit mode and selecting in it", 0)
    before = loaded.scene_size()
    tap("E")
    yield from drag(8)
    tap("LEFTMOUSE", x + 56)
    yield 0.6
    check("scene size grows in edit mode", loaded.scene_size() > before == 8, f"{before} to {loaded.scene_size()}")
    expect("extruding", 1)
    tap("TAB")
    yield 0.6
    expect("leaving edit mode", 0)

    call(bpy.ops.object.mode_set, mode="SCULPT")
    yield 0.6
    for _ in range(2):
        simulate("MOUSEMOVE", "NOTHING", x, y)
        yield 0.2
        simulate("LEFTMOUSE", "PRESS", x, y)
        yield from drag(4)
        simulate("LEFTMOUSE", "RELEASE", x + 28, y)
        yield 0.5
    expect("two sculpt strokes", 2)
    call(bpy.ops.object.mode_set, mode="OBJECT")
    yield 0.4
    expect("leaving sculpt mode", 0)

    tracker.count_points()
    tracker.added = tracker.removed = 0
    size, count = loaded.scene_size(), len(bpy.data.objects)
    choose_cube()
    yield 0.3
    tap("D", shift=True)
    yield from drag(5)
    tap("LEFTMOUSE", x + 35)
    yield 0.6
    check("duplicating adds to the scene size", len(bpy.data.objects) == count + 1 and loaded.scene_size() == size * 2, f"{size} to {loaded.scene_size()}")
    expect("duplicating", 1)
    tap("DEL")
    yield 0.6
    check("the copy is gone", len(bpy.data.objects) == count and loaded.scene_size() == size, f"{len(bpy.data.objects)} {loaded.scene_size()}")
    expect("deleting", 1)
    tracker.count_points()
    check("points added and removed are both counted", (tracker.added, tracker.removed) == (size, size), f"{tracker.added} {tracker.removed} {size}")

    first = window().scene
    key = loaded.scene_key()
    window().scene = bpy.data.scenes.new("Empty")
    yield 0.3
    tracker.count_points()
    check("another scene has its own size", loaded.scene_key() != key and (tracker.added, tracker.removed) == (size, size), f"{tracker.added} {tracker.removed}")
    window().scene = first
    yield 0.3
    tracker.count_points()
    check("going back is no edit", loaded.scene_key() == key and (tracker.added, tracker.removed) == (size, size), f"{tracker.added} {tracker.removed}")

    bpy.data.objects["Cube"].location.x += 1
    yield 0.5
    expect("a script on its own", 0)
    tracker.edited = original


def all_steps():
    yield from steps()
    yield from lifecycle_steps()
    yield from edit_steps()


gen = all_steps()


def tick():
    try:
        return next(gen)
    except StopIteration:
        pass
    except Exception:
        traceback.print_exc()
        failures.append("exception")
    print("RESULT " + ("FAIL " + ", ".join(failures) if failures else "OK"), flush=True)
    print("FACTS " + json.dumps(facts), flush=True)
    try:
        call(bpy.ops.wm.quit_blender)
    except Exception:
        traceback.print_exc()
        os._exit(1)


bpy.app.timers.register(tick, first_interval=3.0, persistent=True)
