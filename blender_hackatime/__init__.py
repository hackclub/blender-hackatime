from . import hooks, prefs, update_ui


def register():
    prefs.register()
    hooks.register()
    update_ui.register()


def unregister():
    update_ui.unregister()
    hooks.unregister()
    prefs.unregister()
