import time

import bpy

from . import cli, hooks, updates

WATCH_SECONDS = 1.0
STRAY_INPUT_SECONDS = 1.0
ALLOW_EVENTS = {"LEFTMOUSE", "RET", "NUMPAD_ENTER"}
OFFLINE_TITLE = "Hackatime can't send your time"
ALLOW_ONLINE = "Allow Online Access"

updater = None
shown = None
asked_at = None


def own_repo():
    parts = __package__.split(".")
    if len(parts) != 3 or parts[0] != "bl_ext":
        return None
    for repo in bpy.context.preferences.extensions.repos:
        if repo.module == parts[1] and repo.enabled and not repo.use_remote_url:
            return repo.module
    return None


def fetch(url):
    return cli.run_helper(updates.__file__, url)


def redraw():
    for window in bpy.context.window_manager.windows:
        for area in window.screen.areas:
            if area.type == "PREFERENCES":
                area.tag_redraw()


def install(path):
    try:
        bpy.ops.extensions.package_install_files("EXEC_DEFAULT", repo=own_repo(), filepath=path, enable_on_install=True)
    except Exception as exc:
        if updater is not None:
            updater.error = f"could not install the update: {str(exc).strip()}"
    finally:
        updates.remove_file(path)


def watch():
    global shown
    if updater is None:
        return None
    updater.poll()
    path = updater.take_file()
    if path:
        install(path)
        return WATCH_SECONDS if updater is not None else None
    if bpy.app.online_access and updater.due():
        updater.start(updater.check, "check")
    if updater.status() != shown:
        shown = updater.status()
        redraw()
    return WATCH_SECONDS


class BLENDERHACKATIME_OT_update(bpy.types.Operator):
    bl_idname = "preferences.blender_hackatime_update"
    bl_label = "Update Blender Hackatime"
    bl_description = "Install the new version of Blender Hackatime"
    bl_options = {"INTERNAL"}

    @classmethod
    def poll(cls, context):
        return bpy.app.online_access and updater is not None and updater.latest is not None and not updater.busy

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, width=320)

    def draw(self, context):
        if updater is None or updater.latest is None:
            return
        version = updater.latest["version"]
        self.layout.label(text=f"Version {version} is ready. You have {updater.version}.")
        self.layout.operator("wm.url_open", text="What's New", icon="URL").url = f"{updates.RELEASES_URL}/tag/v{version}"

    def execute(self, context):
        updater.start(updater.download, "download")
        return {"FINISHED"}


class BLENDERHACKATIME_OT_allow_online(bpy.types.Operator):
    bl_idname = "preferences.blender_hackatime_allow_online"
    bl_label = ALLOW_ONLINE
    bl_description = "Let Blender and its add-ons use the internet"
    bl_options = {"INTERNAL"}

    def invoke(self, context, event):
        # Blender opens the pop-up with this button under the mouse, so input meant for something else can land on it.
        if event.type not in ALLOW_EVENTS or time.monotonic() - asked_at < STRAY_INPUT_SECONDS:
            if not bpy.app.timers.is_registered(ask_online):
                bpy.app.timers.register(ask_online, first_interval=0.0, persistent=True)
            return {"CANCELLED"}
        return bpy.ops.extensions.userpref_allow_online()


class BLENDERHACKATIME_OT_ask_online(bpy.types.Operator):
    bl_idname = "preferences.blender_hackatime_ask_online"
    bl_label = OFFLINE_TITLE
    bl_options = {"INTERNAL"}

    def invoke(self, context, event):
        global asked_at
        asked_at = None
        return context.window_manager.invoke_props_dialog(self, width=400, title=OFFLINE_TITLE)

    def draw(self, context):
        global asked_at
        if asked_at is None:
            asked_at = time.monotonic()
        column = self.layout.column()
        column.label(text="Blender's online access is off, so your time stays on this computer.")
        column.label(text="Turning it on also lets Blender and other add-ons use the internet.")
        column.template_popup_confirm(
            BLENDERHACKATIME_OT_allow_online.bl_idname, text=ALLOW_ONLINE, cancel_text="Not Now"
        )

    def execute(self, context):
        return {"FINISHED"}


def ask_online():
    if bpy.app.online_access or bpy.app.online_access_override:
        return None
    windows = bpy.context.window_manager.windows
    if not windows:
        return WATCH_SECONDS
    window = next((w for w in windows if any(a.type == "PREFERENCES" for a in w.screen.areas)), windows[0])
    with bpy.context.temp_override(window=window):
        bpy.ops.preferences.blender_hackatime_ask_online("INVOKE_DEFAULT")
    return None


def draw_button(layout):
    if not bpy.app.online_access:
        layout = layout.column() if layout.direction == "VERTICAL" else layout.row()
        layout.alert = not bpy.app.online_access_override
        layout.label(text=OFFLINE_TITLE, icon="ERROR")
        if not bpy.app.online_access_override:
            layout.operator("extensions.userpref_allow_online", text=ALLOW_ONLINE)
        return
    if updater is None or updater.latest is None:
        return
    if updater.busy == "download" or updater.file:
        layout.label(text="Updating Hackatime...", icon="IMPORT")
    else:
        layout.operator(BLENDERHACKATIME_OT_update.bl_idname, text=f"Update Hackatime to {updater.latest['version']}", icon="IMPORT")


def draw_status_bar(self, context):
    draw_button(self.layout)


def draw_preferences(layout):
    draw_button(layout)
    if updater is not None and updater.error:
        layout.label(text=f"Last error: {updater.error}", icon="ERROR")


def register():
    global updater, shown
    bpy.utils.register_class(BLENDERHACKATIME_OT_update)
    bpy.utils.register_class(BLENDERHACKATIME_OT_allow_online)
    bpy.utils.register_class(BLENDERHACKATIME_OT_ask_online)
    if bpy.app.background:
        return
    bpy.types.STATUSBAR_HT_header.append(draw_status_bar)
    bpy.app.timers.register(ask_online, first_interval=WATCH_SECONDS, persistent=True)
    if own_repo() is None:
        return
    updater = updates.Updater(hooks.read_version(), bpy.app.version, fetch)
    shown = updater.status()
    bpy.app.timers.register(watch, first_interval=WATCH_SECONDS, persistent=True)


def unregister():
    global updater
    if updater is not None:
        updater = None
        if bpy.app.timers.is_registered(watch):
            bpy.app.timers.unregister(watch)
    if not bpy.app.background:
        bpy.types.STATUSBAR_HT_header.remove(draw_status_bar)
    if bpy.app.timers.is_registered(ask_online):
        bpy.app.timers.unregister(ask_online)
    bpy.utils.unregister_class(BLENDERHACKATIME_OT_ask_online)
    bpy.utils.unregister_class(BLENDERHACKATIME_OT_allow_online)
    bpy.utils.unregister_class(BLENDERHACKATIME_OT_update)
