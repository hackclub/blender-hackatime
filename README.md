# Blender Hackatime

Tracks the time you spend in Blender on [Hackatime](https://hackatime.hackclub.com). Based on [Godot Super-Wakatime](https://github.com/BudzioT/Godot_Super-Wakatime).

Works with Blender 4.2 or newer.

## Install

1. Download [blender-hackatime.zip](https://github.com/hackclub/blender-hackatime/releases/latest/download/blender-hackatime.zip).
2. Drag the downloaded file into the Blender window and click **OK**.
3. If Blender says Hackatime can't send your time, click **Allow Online Access**. If you closed that message, use the red button at the bottom of the Blender window. This turns on Blender's own setting, which also lets other add-ons use the internet. Until then, your time is kept on your computer.
4. Open the add-on's preferences and click **Set Hackatime API Key**. Skip this if `~/.wakatime.cfg` already has your key.

When there is a new version, an **Update Hackatime** button appears at the bottom of the Blender window.

Along with your time, it sends your mouse position, how many points your scene has, how many you added or removed and how many edits you made.

It also reads the chat logs of AI tools such as Claude Code, in all your projects, and sends the time they spent on your code, but not your prompts. This starts from the day you install the add-on. To turn it off, add `sync_ai_disabled = true` under `[settings]` in `~/.wakatime.cfg`.

## License

Distributed under the MIT License. See `LICENSE` for more information.
