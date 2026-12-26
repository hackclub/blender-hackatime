# Blender Hackatime

Tracks the time you spend in Blender on [Hackatime](https://hackatime.hackclub.com). Based on [Godot Super-Wakatime](https://github.com/BudzioT/Godot_Super-Wakatime).

It sends your time to Hackatime. For another WakaTime server, set its address as the API URL in the add-on's preferences. Needs Blender 4.2 or newer.

## Install

1. Download [blender-hackatime.zip](https://github.com/wally-hc/blender-hackatime/releases/latest/download/blender-hackatime.zip).
2. Drag the downloaded file into the Blender window and click **Install**.
3. Open the add-on's preferences and click **Set Hackatime API Key**. Skip this if `~/.wakatime.cfg` already has your key.

The first time it runs, the add-on downloads [hackatime-cli](https://github.com/hackclub/hackatime-cli), the program that sends your time.

## AI chat logs

AI coding tools such as Claude Code and Codex keep logs of your chats on your computer. hackatime-cli reads those logs to find out when AI worked on your files, in any project, and sends that time as AI coding. The text of your prompts is not sent.

It starts from the day you install the add-on. If another Hackatime or WakaTime plugin already had it reading these logs, it carries on from there.

To turn this off, add this line to `.wakatime.cfg` in your home folder, under `[settings]`:

```ini
sync_ai_disabled = true
```

## License

Distributed under the MIT License. See `LICENSE` for more information.
