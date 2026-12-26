# Cachy Pulse plugins

Extras for [Cachy Pulse](https://github.com/coolio986/cachy-pulse). Those that work on every PC need Cachy Pulse 1.3 or newer, Fan control and CPU tuning need 1.2.

| Plugin | What it does | Works on |
| --- | --- | --- |
| Drive health | Wear, temperature, errors and early signs of failure of SSDs and hard disks, which files are damaged on Btrfs and what to do about them, and software RAID | Every PC. Wear and age only where UDisks2 runs |
| Services and logs | Failed and restarting services, new errors in the log, crashes and unclean shutdowns | Every PC with systemd |
| Containers | State, health, restarts, CPU and memory of Docker and Podman containers | Every PC |
| Updates | Pending updates and security fixes, whether a restart is due, and whether the NVIDIA driver still matches its libraries | Arch, Debian, Ubuntu, Fedora, openSUSE and relatives |
| AI servers | Which model servers are up, the loaded model, tokens per second, waiting requests and GPU memory. Knows Ollama, vLLM, SGLang, llama.cpp, LM Studio and LiteLLM | Every PC, each with its own servers. This PC shows all of them, and servers you add by address |
| [Fan control](fan-control/README.md) | Sets the speed of case fans, CPU fans and cooler pumps, fixed or by CPU temperature | This PC only, an MSI board with a Nuvoton NCT6687D |
| [CPU tuning](cpu-tuning/README.md) | Power, temperature and boost limits and the Curve Optimizer of each core, with timed trials, stability tests and an MCP server for an AI assistant. Never changes the BIOS | This PC only, a Ryzen 7000 desktop processor |

All but Fan control and CPU tuning only read, and use no administrator rights. They need `python3` on the PC they look at. Green means fine, yellow means look at it when you have time, red means act.

## Install

In Cachy Pulse, open **Settings** at the bottom left, then **Plugins**. For a PC without internet access, download the plugin's `.tar.gz` from [Releases](https://github.com/coolio986/cachy-pulse-plugins/releases) and use **Install from file** there. One file works with every package of Cachy Pulse.

Cachy Pulse downloads over HTTPS and compares each file with the checksum in the release's `index.json`. A plugin runs with your rights inside Cachy Pulse, so install only those you trust.

## What they read and where it goes

- What a plugin reads on another PC travels over the encrypted SSH connection of Cachy Pulse and is not stored. Log messages, the names of services and containers, and server addresses may be private, so think of that when you share a screenshot.
- Another PC runs only the plugins that were installed there after a login. The key that Cachy Pulse uses can name one of them, but cannot send it anything or start something else.
- **Updates** asks your package servers for their current lists, every three hours. **AI servers** asks the servers for their state and never sends a prompt. An API key goes only to the address it was entered for, and redirects are not followed. No other plugin uses the network.

## Write one

Make a folder named after the plugin's id with a `plugin.json` and one of these.

**A report** works on every PC. Write `probe.py`, which prints one JSON object and exits within 90 seconds. `build.sh` puts `lib/report.py` before it, which has helpers for all of this. Read only, take no arguments, and expect to run as an ordinary user.

```json
{
  "status": "warn",
  "summary": "One line for the top of the page",
  "metrics": [{"name": "Memory", "value": 1048576, "unit": "B", "max": 4194304, "status": "good"}],
  "sections": [{
    "title": "Drives", "note": "Shown above the table", "empty": "Shown when there are no rows",
    "columns": ["Name", "*What", ">Size"],
    "rows": [{"status": "good", "cells": ["one", "text", "5 GiB"], "detail": "Shown when the row is chosen"}]
  }]
}
```

`status` is `good`, `warn`, `bad` or `none`. A metric with `"counter": true` is shown as its rate per second. `*` marks the column that takes the free space, `>` a column of numbers. In `plugin.json`, `"api"` is 4, `every` is the number of seconds between checks and `live` the same while the page is open. `settings` describes a list that the user can edit, see `ai/plugin.json`. A row may carry an `action`, for which Cachy Pulse shows a button on This PC: `{"kind": "btrfs-check", "at": "/"}` or `btrfs-reset`. The commands are part of Cachy Pulse, so a report cannot bring its own. With `"overview": true`, the probe on This PC finds `CACHY_PULSE_PCS=stdin` in its environment and gets the latest reports of the other PCs on its standard input, as a list of `name`, `host` and `report`. Older versions of Cachy Pulse leave this out.

**A page of its own** works on the PC it is installed on. Write `plugin.cpp`, and `install.sh` if it needs parts in the system. `install.sh` runs as root after the user agrees, and `install.sh remove` has to undo it. The interface is in `include/plugin-api.h`, a copy of the file in Cachy Pulse, and `"api"` is 3. Use only public Qt 6.4 API.

`./build.sh` builds everything into `build/`. Try it with `CACHY_PULSE_PLUGINS=$PWD/build cachy-pulse-gui`. `python3 probe-test.py` tests the reports against made-up tools and servers.

## Release

Raise `version` in the `plugin.json` of what changed, then push a tag such as `v1.0.1`. Each release carries all plugins and the list that Cachy Pulse reads.

## License

MIT, see `LICENSE`. The kernel driver in `fan-control/driver` is by its own authors under GPL-2.0-or-later, the one in `cpu-tuning/driver` by its own authors under GPL-2.0. CPU tuning also carries a build of zensmu, MIT.
