# Cachy Pulse plugins

Extras for [Cachy Pulse](https://github.com/coolio986/cachy-pulse) that need particular hardware. They need Cachy Pulse 1.2 or newer.

| Plugin | What it does | Needs |
| --- | --- | --- |
| [Fan control](fan-control/README.md) | Sets the speed of case fans, CPU fans and cooler pumps, fixed or by CPU temperature | An MSI board with a Nuvoton NCT6687D |

## Install

In Cachy Pulse, open **Settings** at the bottom left, then **Plugins**. For a PC without internet access, download the plugin's `.tar.gz` from [Releases](https://github.com/coolio986/cachy-pulse-plugins/releases) and use **Install from file** there. One file works with every package of Cachy Pulse.

Cachy Pulse downloads over HTTPS and compares each file with the checksum in the release's `index.json`. A plugin runs with your rights inside Cachy Pulse, so install only those you trust.

## Write one

Make a folder named after the plugin's id with `plugin.cpp` and `plugin.json`, and `install.sh` if it needs parts in the system. `install.sh` runs as root after the user agrees, and `install.sh remove` has to undo it. The interface is in `include/plugin-api.h`, a copy of the file in Cachy Pulse. Use only public Qt 6.4 API.

`./build.sh` builds everything into `build/`. Try it with `CACHY_PULSE_PLUGINS=$PWD/build cachy-pulse-gui`.

## Release

Raise `version` in the `plugin.json` of what changed, then push a tag such as `v1.0.1`. Each release carries all plugins and the list that Cachy Pulse reads.

## License

MIT, see `LICENSE`. The kernel driver in `fan-control/driver` is by its own authors under GPL-2.0-or-later.
