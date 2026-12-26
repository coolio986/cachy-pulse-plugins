# CPU tuning

Power, temperature and boost limits and the Curve Optimizer of each core, from a page in Cachy Pulse, with an AI assistant if you want one. For Ryzen 7000 desktop processors.

**Tuning can crash the PC, lose unsaved work and may affect the warranty.** The BIOS is never changed: settings are live only, and a restart brings back what the BIOS set.

## Set up

In Cachy Pulse, open **Settings** at the bottom left, then **Plugins**. Install **CPU tuning**, restart Cachy Pulse when asked, then choose **Set up**. By hand, from this folder: `sudo ./install.sh`, and `sudo ./install.sh remove` to undo it.

Nothing else has to be installed to see clocks and temperature. Tuning needs the `ryzen_smu` driver, which setup builds from the copy in `driver/`. That needs `dkms` and your kernel's headers. If a driver of another version is loaded, for example from the `zensmu` package, it is left alone and tuning stays off.

## Use

- **Try** applies your values for a while and then undoes them, unless you choose **Keep**. Kept settings last until the PC restarts.
- **Stability test** checks one core after another. If the PC freezes, that core is marked after the restart.
- **Apply at start** is possible for a profile whose cores all passed 10 minutes at its margins.
- A control is only offered if the value that the BIOS set can be written back. The page says why if not.

## AI

    claude mcp add --scope user cpu-tuning -- /usr/local/bin/cachy-cpu-tuning mcp

AI can always read. While **Allow AI tuning** is on, it can also run timed trials and tests and save drafts, within your limits. It has no way to keep settings, change the limits or choose what is applied at start. The MCP server is a local program without network access of its own. What it reads goes to the AI service that you connect.

This separates roles. It does not hold back another program that runs as your user, which is why limits and the start profile need the administrator password.

## Parts

[PROTOCOL.md](PROTOCOL.md) describes how the parts talk and what the service promises. `python3 test.py` and `python3 mcp-test.py` test them on a simulated processor. `zensmu/` builds an unchanged [zensmu](https://github.com/brauliobo/zensmu) 0.13.17 by Braulio Oliveira, MIT. `driver/` is [ryzen_smu](https://github.com/brauliobo/ryzen_smu) 0.4.2 by its own authors, GPL-2.0. AMD has no part in this plugin.
