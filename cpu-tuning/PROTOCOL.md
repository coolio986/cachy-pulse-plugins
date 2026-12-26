# How the parts of CPU tuning talk

`cachy-cpu-tuning daemon` runs as root and is the only part that changes settings, through the `zensmu` program.
The page (`plugin.cpp`), the command line and the MCP server (`cachy-cpu-tuning-mcp`) are its clients.

Unix socket `/run/cachy-cpu-tuning/socket` (`TUNING_SOCKET` overrides it). One connection per request: send one JSON
object and a newline, read one JSON object and a newline, close. Success is `{"ok": true, ...}`, failure is
`{"ok": false, "error": "One sentence for a person", "code": "..."}`. Codes: `bad_request`, `denied`, `limit`, `busy`,
`ai_off`, `hardware`, `not_found`. Requests are at most 64 KiB. Unknown keys in a request are refused.

Who may ask: the kernel's peer credentials must be root or the user who ran setup. Every request that acts carries
`"actor": "user"` or `"actor": "ai"`. The MCP server always sends `ai`. This separates roles, it is not a security
boundary against programs of the same user. Operations marked *root* need peer uid 0: the page runs them with
`pkexec /usr/local/bin/cachy-cpu-tuning admin JSON`, where JSON is the request.

## Settings

A settings object holds any of these; what is left out stays as it is.

    {"ppt": 150, "tctl": 85, "scalar": 1, "fmax": 5850, "co": {"0": -20, "15": -25}}

Watts, Celsius, a whole number, MHz, and Curve Optimizer steps by physical core. All are integers. `tdc` and `edc`
(amperes) are valid keys too, but only where `controls` says `writable`.

The *baseline* is what the BIOS set, read before the first change since the PC started. A control is writable only if
its baseline can be written back within zensmu's normal bounds, without `--allow-extreme`, which is never used. The
others are shown with a reason, because changing them could only be undone by a restart.

## Reading (no actor)

`{"op": "status"}` returns, besides `ok`:

    {
     "cpu": "AMD Ryzen 9 7950X 16-Core Processor", "supported": true, "problem": null,
     "live": {"ppt_w": 63.0, "tdc_a": 22.5, "edc_a": 89.5, "temp_c": 59.9, "ccd_temps_c": [53.4, 31.1],
              "soc_v": 1.25, "fclk_mhz": 2000, "mclk_mhz": 3000, "age_s": 0.4},
     "cores": [{"core": 0, "ccd": 0, "cpus": [0, 16], "mhz": 5463, "rank": 1, "co": -20,
                "test": null}],
     "current":  {"ppt": 175, "tdc": 230, "edc": 560, "tctl": 95, "scalar": 1, "fmax": 5850, "co": {"0": -20}},
     "baseline": {"...": "same shape as current"},
     "controls": {"ppt": {"min": 45, "max": 175, "writable": true, "reason": null, "unit": "W"},
                  "edc": {"min": null, "max": null, "writable": false, "reason": "One sentence", "unit": "A"},
                  "co": {"min": -30, "max": 0, "writable": true, "reason": null, "unit": ""}},
     "trial": null,
     "test": null,
     "ai": {"allowed": false, "expires_in_s": null},
     "boot_profile": null,
     "notice": null
    }

- `live` values may be null. `live` is null, and `problem` says why, when readings fail.
- A core's `test` is null or `{"result": "passed|failed|froze", "co": -20, "seconds": 60, "time": 1766786400}`: its latest
  test. `stale` is true in it when the core's margin has changed since.
- `trial` is `{"id": "7", "actor": "ai", "settings": {...}, "remaining_s": 41, "total_s": 60, "note": "..."}`.
- `test` is `{"id": "3", "actor": "user", "cores": [0, 1], "done": [0], "core": 1, "seconds": 30, "workload": "mixed",
  "remaining_s": 25}`.
  `remaining_s` is for the whole test, `seconds` for each core.
- `notice` is a sentence that the user should see, such as why a trial was undone, or null.

`{"op": "telemetry", "seconds": 60}` returns `{"samples": [{"t": 1766786400.0, "ppt_w": 63.0, "tdc_a": 22.5, "edc_a": 89.5,
"temp_c": 59.9, "mhz_max": 5463, "mhz_avg": 4100, "mhz": [5463, 5100]}]}`, about one a second, at most 600 s back.

`{"op": "history", "limit": 50}` returns `{"events": [{"time": 1766786400, "actor": "user|ai|service", "kind": "trial|keep|
revert|test|profile|limits|ai|boot|error", "text": "One sentence", "settings": {...} or null}]}`, newest first.

`{"op": "profiles"}` returns `{"profiles": [{"name": "Eco", "builtin": true, "draft": false, "actor": "user", "note": "...",
"settings": {...}, "tested": false}]}`. Built in: `BIOS` (the baseline), `Stock curve` (every core at 0, the rest from
the baseline) and `Eco` (88 W, or less if the baseline is lower). `tested` is true if every core passed a test of at
least 600 s at the profile's margins.

## Acting (actor needed)

| Request | Who | What it does |
| --- | --- | --- |
| `{"op": "try", "settings": {...}, "seconds": 60, "note": ""}` | user, ai | Applies, starts the timer (10 to 600 s), returns `trial`. `busy` if a trial or test runs. |
| `{"op": "keep", "id": "7"}` | user | Ends the timer and keeps the settings until the PC restarts. |
| `{"op": "revert"}` | user, ai | Stops a test and undoes a trial. Without a trial it restores the baseline, which only the user may do. |
| `{"op": "test", "cores": [0], "seconds": 30, "workload": "mixed"}` | user, ai | Tests cores in turn. 5 to 3600 s each. Workloads: mixed, integer, fp, cache, memory, transient. A trial's timer waits meanwhile and starts again in full after it. |
| `{"op": "stop_test"}` | user, ai | |
| `{"op": "save_profile", "name": "Daily", "settings": {...}, "note": ""}` | user, ai | From `ai` it is always a draft, and cannot replace a profile that is not a draft. Names have 1 to 40 characters. |
| `{"op": "delete_profile", "name": "Daily"}` | user | |
| `{"op": "allow_ai", "minutes": 60}` | user | 0 turns it off, which also undoes a trial by AI. At most 480. |
| `{"op": "dismiss_notice"}` | user | |
| `{"op": "set_limits", "limits": {"ppt": [45, 200], "co": [-35, 0]}}` | root | Within zensmu's normal bounds. |
| `{"op": "set_boot_profile", "name": "Daily"}` | root | null turns it off. Refused unless the profile is no draft and `tested`. |

`test` returns `test`. `revert` while a test runs without a trial only stops the test. A `note` has at most 1000 characters,
`limit` is at most 500, and `mhz` in a telemetry sample is ordered by physical core.

`keep` is refused with `busy` while a test runs. `admin JSON` prints the reply as JSON on standard output.

Everything that `ai` asks for in this table fails with `ai_off` unless the user allowed it. Reading always works.

## What the service promises

- A trial that nobody keeps goes back to what was set before it, also when a client disappears. If the service is
  stopped or crashes, the next start, which systemd does at once, undoes it. The state for that is in `/run`.
- It undoes a trial when the CPU stays 2 °C above its temperature limit for 3 seconds, when readings stop for 5 seconds
  or when a test fails.
- Every write is read back where zensmu can. If undoing fails, it says so in `problem` and refuses further changes.
- The core under test is on disk, synced, before the test starts. If the PC froze, the next start records `froze`.
- The boot profile is applied behind the same kind of mark: if the PC did not stay up for 60 s after it, the next start
  leaves it out, turns it off and says so in `notice`.
- It never writes BIOS settings or firmware variables. It only sends live settings to the processor, which a restart
  clears. Of zensmu it runs only `info`, `telemetry`, `status`, `co get`, `co set`, `pbo get`, `pbo set` and `test`.

## What it depends on

Nothing that has to be installed and could change underneath it. The plugin carries its own zensmu, a fixed version, and
never runs one that the system has. The service and the MCP server use only Python's standard library. The `ryzen_smu`
driver is carried as source; one that is already loaded is used if it answers as expected. Building it needs DKMS and
the kernel headers. Without them, or if the driver does not build for a new kernel, the service still runs: `status` gives
clocks and temperature from the kernel itself, every control is not writable with the reason, and nothing shows an error.
