import importlib
import os
import sys
import traceback

import bpy

MODULE = os.environ.get("BLENDER_HACKATIME_MODULE", "bl_ext.user_default.blender_hackatime")

ui = importlib.import_module(MODULE + ".update_ui")
popup = ui.BLENDERHACKATIME_OT_ask_online
failures = []
draws = 0
draw = popup.draw


def counted(self, context):
    global draws
    draws += 1
    draw(self, context)


popup.draw = counted


class Layout:
    direction = "HORIZONTAL"
    alert = False

    def __init__(self, drawn=None):
        self.drawn = [] if drawn is None else drawn

    def row(self):
        return Layout(self.drawn)

    def column(self):
        return Layout(self.drawn)

    def label(self, **kwargs):
        self.drawn.append(("label", self.alert))

    def operator(self, *args, **kwargs):
        self.drawn.append(("button", self.alert))


def check(name, condition, detail=""):
    print(("PASS " if condition else "FAIL ") + name + (f" ({detail})" if detail and not condition else ""), flush=True)
    if not condition:
        failures.append(name)


def window():
    return bpy.context.window_manager.windows[0]


def simulate(kind, value, x, y, unicode=""):
    extra = {"unicode": unicode} if unicode else {}
    window().event_simulate(kind, value, x=x, y=y, **extra)


def tap(kind, x, y, unicode=""):
    simulate(kind, "PRESS", x, y, unicode)
    simulate(kind, "RELEASE", x, y)


def click(x, y):
    simulate("MOUSEMOVE", "NOTHING", x, y)
    yield 0.2
    tap("LEFTMOUSE", x, y)
    yield 0.3


def ask():
    global draws
    draws = 0
    ui.ask_online()


def drawn():
    layout = Layout()
    ui.draw_button(layout)
    return layout.drawn


def forced_offline_steps():
    yield 3.0
    check("no pop-up in offline mode", draws == 0, draws)
    check("no red and no button in offline mode", drawn() == [("label", False)], drawn())


def steps():
    global draws
    x, y = window().width // 2, window().height // 2
    simulate("MOUSEMOVE", "NOTHING", x, y)
    yield 3.0
    check("pop-up at start", draws > 0)
    check("red warning and button", drawn() == [("label", True), ("button", True)], drawn())
    stray = {
        "the A key": lambda: tap("A", x, y, "a"),
        "Enter as it appears": lambda: tap("RET", x, y),
        "a click as it appears": lambda: tap("LEFTMOUSE", x, y),
    }
    for name, action in stray.items():
        tap("ESC", x, y)
        yield 0.5
        ask()
        yield 0.2
        action()
        yield 1.5
        check(f"{name} changes nothing", not bpy.app.online_access)
        bpy.context.preferences.system.use_online_access = False
        tap("RET", x, y)
        yield 0.5
        check(f"{name} leaves the pop-up open", bpy.app.online_access)
        bpy.context.preferences.system.use_online_access = False
        tap("ESC", x, y)
        yield 0.5
        ask()
        yield 1.0
        check(f"pop-up after {name}", draws > 0)
    tap("ESC", x, y)
    yield 0.5
    ask()
    yield 0.2
    tap("RET", x, y)
    yield 0.5
    tap("ESC", x, y)
    yield 0.5
    draws = 0
    yield 3.0
    check("a closed pop-up stays closed", draws == 0, draws)

    for key in ("RET", "NUMPAD_ENTER"):
        ask()
        yield 1.2
        tap(key, x, y)
        yield 0.5
        check(f"{key} turns it on", bpy.app.online_access)
        bpy.context.preferences.system.use_online_access = False
        tap("ESC", x, y)
        yield 0.5

    spot = None
    for below in range(0, 150, 10):
        for right in (0, 150):
            tap("ESC", x, y)
            simulate("MOUSEMOVE", "NOTHING", x, y)
            yield 0.2
            ask()
            yield 1.2
            yield from click(x + right, y - below)
            if bpy.app.online_access:
                spot = (x + right, y - below)
                break
        if spot:
            break
    check("the button turns it on", spot is not None)
    ask()
    yield 1.0
    check("no pop-up when it is on", draws == 0, draws)
    if spot is None:
        return

    bpy.context.preferences.system.use_online_access = False
    simulate("MOUSEMOVE", "NOTHING", x, y)
    yield 0.2
    ask()
    yield 1.2
    for step in [*range(0, 400, 40), *range(400, 0, -40)]:
        simulate("MOUSEMOVE", "NOTHING", x + step, y - step // 2)
        yield 0.05
    yield from click(*spot)
    check("moving the mouse away keeps the pop-up", bpy.app.online_access)


gen = forced_offline_steps() if bpy.app.online_access_override else steps()


def tick():
    try:
        return next(gen)
    except StopIteration:
        pass
    except Exception:
        traceback.print_exc()
        failures.append("exception")
    print("RESULT " + ("FAIL " + ", ".join(failures) if failures else "OK"), flush=True)
    sys.stdout.flush()
    os._exit(1 if failures else 0)


bpy.app.timers.register(tick, first_interval=0.0, persistent=True)
