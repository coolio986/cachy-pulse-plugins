"""Runs the real service against sim-zensmu and a made-up /sys, /proc and /dev. Touches no hardware and needs no root."""
import atexit, contextlib, fcntl, importlib.machinery, importlib.util, json, os, pathlib, re, shutil, signal, socket, subprocess, sys, tempfile, time

here = pathlib.Path(__file__).resolve().parent
app = str(here / "cachy-cpu-tuning")
tmp = pathlib.Path(tempfile.mkdtemp())
atexit.register(shutil.rmtree, tmp, True)
root, sim = tmp / "root", tmp / "sim.json"
me = os.getuid()
SPEED = 15                            # so much faster runs the clock of the service
env = dict(os.environ, TUNING_ZENSMU=str(here / "sim-zensmu"), TUNING_SOCKET=str(tmp / "s"), TUNING_RUN=str(tmp / "run"),
           TUNING_STATE=str(tmp / "state"), TUNING_ROOT=str(root), TUNING_ADMIN_UID=str(me), TUNING_UID=str(me),
           TUNING_SPEED=str(SPEED), SIM_SPEED=str(SPEED), SIM_STATE=str(sim))
BIOS = {"ppt": 175, "tdc": 230, "edc": 560, "tctl": 95, "scalar": 1, "fmax": 5850, "co": [-20] * 16}
FINE = {"codename": "raphael", "temp": 60.0, "fail": [], "ignore": [], "telemetry": "ok", "garbage": False, "bad": {}, "crash": None}
daemon = None


def put(path, value):
    path = root / path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(str(value) + "\n")


def driver(version="0.4.2"):
    if version:
        put("sys/kernel/ryzen_smu_drv/drv_version", version); put("dev/ryzen_smu", "")
    else:
        shutil.rmtree(root / "sys/kernel"); (root / "dev/ryzen_smu").unlink()


for n in range(32):
    cpu = f"sys/devices/system/cpu/cpu{n}"
    put(cpu + "/topology/thread_siblings_list", f"{n % 16},{n % 16 + 16}")
    put(cpu + "/cache/index3/id", n % 16 // 8); put(cpu + "/cpufreq/scaling_cur_freq", 4000000 + n * 1000)
for n, label, value in ((1, "Tctl", 61500), (3, "Tccd1", 55000), (4, "Tccd2", 33000)):
    put(f"sys/class/hwmon/hwmon2/temp{n}_label", label); put(f"sys/class/hwmon/hwmon2/temp{n}_input", value)
put("sys/class/hwmon/hwmon2/name", "k10temp")
CPUINFO = "processor\t: 0\nvendor_id\t: AuthenticAMD\ncpu family\t: 25\nmodel\t\t: 97\nmodel name\t: AMD Ryzen 9 7950X 16-Core Processor\n\nprocessor\t: 1\n"
put("proc/cpuinfo", CPUINFO)


def reboot():
    """Another boot: the processor and /run start afresh."""
    reboot.n = getattr(reboot, "n", 0) + 1
    put("proc/sys/kernel/random/boot_id", f"boot-{reboot.n}")
    shutil.rmtree(tmp / "run", True)
    sim.write_text(json.dumps({**BIOS, **FINE}))


def fake(**changes):
    with open(str(sim) + ".lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        state = {**json.loads(sim.read_text()), **changes}
        new = tmp / "sim.new"
        new.write_text(json.dumps(state)); new.replace(sim)


def cpu(key=None):
    state = json.loads(sim.read_text())
    return state[key] if key else {k: state[k] for k in BIOS}


def log():
    path = pathlib.Path(str(sim) + ".log")
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def raw(data):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        s.settimeout(20); s.connect(str(tmp / "s"))
        with contextlib.suppress(BrokenPipeError):
            s.sendall(data)
        with s.makefile() as f:
            return json.loads(f.readline())


def ask(op, **fields):
    return raw(json.dumps({"op": op, **fields}).encode() + b"\n")


def do(op, who="user", **fields):
    r = ask(op, actor=who, **fields)
    assert r["ok"], (op, fields, r)
    return r


def no(code, op, who="user", **fields):
    r = ask(op, actor=who, **fields)
    assert not r["ok"] and r["code"] == code and r["error"], (code, op, fields, r)
    return r["error"]


def status(): return do_read("status")
def do_read(op, **fields):
    r = ask(op, **fields)
    assert r["ok"], r
    return r


def until(what, seconds=10):
    """Waits in real time for a condition on the status."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        s = status()
        if what(s):
            return s
        time.sleep(.02)
    raise AssertionError(("timed out", {k: v for k, v in s.items() if k not in ("cores", "controls")}))


def start(**more):
    global daemon
    daemon = subprocess.Popen([app, "daemon"], env={**env, **{k: str(v) for k, v in more.items()}}, stderr=open(tmp / "err", "a"))
    atexit.register(daemon.kill)
    for _ in range(400):
        with contextlib.suppress(OSError):
            socket.socket(socket.AF_UNIX).connect(str(tmp / "s"))
            return
        assert daemon.poll() is None, (tmp / "err").read_text()
        time.sleep(.02)
    raise AssertionError("the service does not start")


def stop():
    daemon.send_signal(signal.SIGTERM)
    assert daemon.wait(20) == 0, (tmp / "err").read_text()


def crash():
    daemon.kill(); daemon.wait()
    (tmp / "s").unlink()               # a zensmu that was just being started may hold the old socket open for a moment


def config(): return json.loads((tmp / "state/config.json").read_text())
def edit_state(name, change):
    path = tmp / "state" / name
    value = json.loads(path.read_text()); change(value); path.write_text(json.dumps(value))


done = []
def section(name):
    done.append(name); print(f"{time.monotonic() - began:5.1f} s  {name}", flush=True)


began = time.monotonic()

section("only the allowed zensmu commands can be run")
os.environ.update(env)
loader = importlib.machinery.SourceFileLoader("tuning", app)
sys.dont_write_bytecode = True
tuning = importlib.util.module_from_spec(importlib.util.spec_from_loader("tuning", loader))
loader.exec_module(tuning)
reboot(); driver()
ALLOWED = {("info",), ("telemetry",), ("status",), ("co", "get"), ("co", "set"), ("pbo", "get"), ("pbo", "set"), ("test",)}
assert set(tuning.COMMANDS) == ALLOWED
for words in (("memory", "set"), ("mem", "set"), ("memory",), ("persist", "save"), ("reset",), ("reset", "--stock"), ("debug", "smn"), ("driver", "install"),
              ("pbo", "reset"), ("co", "reset"), ("pbo set",), ("co", "set", "--allow-extreme"), ()):
    try:
        tuning.zensmu(*words)
        raise AssertionError(words)
    except tuning.Broken as e:
        assert "not allowed" in str(e)
for options in ({"allow-extreme": 1}, {"ppt": "--allow-extreme"}, {"ppt": "88 --x"}, {"ppt": -5}, {"rollback-on-fail": 1}, {"sysfs-path": "a"}):
    try:
        tuning.zensmu("pbo", "set", **options)
        raise AssertionError(options)
    except tuning.Broken as e:
        assert "not allowed" in str(e)
assert not log(), "a forbidden command reached zensmu"
source = (here / "cachy-cpu-tuning").read_text()
assert source.count("subprocess.Popen(") == 1 and not re.search(r"os\.(system|popen|spawn|posix_spawn)|subprocess\.(run|call|check)", source)
unit = (here / "cachy-cpu-tuning.service.in").read_text()
for line in ("ProtectKernelTunables=yes", "InaccessiblePaths=-/sys/firmware/efi/efivars", "RuntimeDirectoryPreserve=yes", "Restart=always", "ProtectSystem=strict"):
    assert line in unit, line

section("reading")
start()
s = status()
assert s["supported"] and s["problem"] is None and s["cpu"].startswith("AMD Ryzen 9") and s["notice"] is None
assert set(s) - {"ok"} == {"cpu", "supported", "problem", "live", "cores", "current", "baseline", "controls", "trial", "test", "ai", "boot_profile", "notice"}
assert s["current"] == s["baseline"] == {**BIOS, "co": {str(n): -20 for n in range(16)}}
assert set(s["live"]) == {"ppt_w", "tdc_a", "edc_a", "temp_c", "ccd_temps_c", "soc_v", "fclk_mhz", "mclk_mhz", "age_s"}
assert s["live"]["ccd_temps_c"] == [53.4, 31.1] and s["live"]["soc_v"] == 1.25 and s["live"]["fclk_mhz"] == 2000
assert s["cores"][9] == {"core": 9, "ccd": 1, "cpus": [9, 25], "mhz": 4025, "rank": 7, "co": -20, "test": None}
c = s["controls"]
assert {k for k in c if c[k]["writable"]} == {"ppt", "tctl", "scalar", "fmax", "co"} and set(c) == set(s["current"])
assert "560" in c["edc"]["reason"] and c["edc"]["min"] is None and "230" in c["tdc"]["reason"]
assert [(c[k]["min"], c[k]["max"]) for k in ("ppt", "tctl", "fmax", "scalar", "co")] == [(45, 175), (60, 95), (4000, 5850), (1, 1), (-30, 0)]
assert s["ai"] == {"allowed": False, "expires_in_s": None}
until(lambda s: len(do_read("telemetry", seconds=60)["samples"]) > 5)
x = do_read("telemetry", seconds=600)["samples"][0]
assert set(x) == {"t", "ppt_w", "tdc_a", "edc_a", "temp_c", "mhz_max", "mhz_avg", "mhz"} and len(x["mhz"]) == 16 and x["mhz_max"] == 4031
assert ask("history", actor="ai")["events"] == []
p = {p["name"]: p for p in do_read("profiles")["profiles"]}
assert p["Eco"]["settings"] == {"ppt": 88} and set(p["Stock curve"]["settings"]["co"].values()) == {0} and p["BIOS"]["settings"] == s["baseline"]
assert set(p["BIOS"]) == {"name", "builtin", "draft", "actor", "note", "settings", "tested"} and not p["BIOS"]["tested"]
assert "7950X" in subprocess.run([app], env=env, capture_output=True, text=True, check=True).stdout
r = subprocess.run([app, "admin", '{"op": "status", "x": 1}'], env=env, capture_output=True, text=True)
assert r.returncode == 1 and json.loads(r.stdout)["code"] == "bad_request"
assert "Usage" in subprocess.run([app, "faster"], env=env, capture_output=True, text=True).stderr

section("malformed requests")
for data in (b"\n", b"{\n", b"[]\n", b"null\n", b"{}\n", b'{"op": 5}\n', b'{"op": ["try"]}\n', b'{"op": "reboot"}\n', b"\xff\xfe\n", b"[" * 60000 + b"\n",
             b'{"op": "status"' + b" " * 70000 + b"}\n", b'{"op": "status", "verbose": true}\n', b'{"op": "status", "actor": "root"}\n',
             b'{"op": "history", "limit": 0}\n', b'{"op": "telemetry", "seconds": 601}\n', b'{"op": "revert"}\n', b'{"op": "revert", "actor": "root"}\n',
             b'{"op": "try", "actor": "user", "settings": {"ppt": NaN}}\n'):
    r = raw(data)
    assert r["ok"] is False and r["code"] == "bad_request", (data[:60], r)
with socket.socket(socket.AF_UNIX) as silent:                      # someone who says nothing holds nobody up for long
    silent.connect(str(tmp / "s"))
    assert status()["ok"]
BAD = [{}, [], None, "x", {"ppt": 100.0}, {"ppt": True}, {"ppt": "100"}, {"ppt": None}, {"power": 1}, {"co": {}}, {"co": [-20]}, {"co": -20},
       {"co": {"0": 1.5}}, {"co": {"16": -20, "0": -10}}, {"co": {"-1": 0}}, {"co": {"01": 0}}, {"co": {"0=1,1": 0}}, {"co": {"all": 0}}]
for bad in BAD:
    no("bad_request", "try", settings=bad)
    no("bad_request", "save_profile", name="x", settings=bad)
for bad in (9, 601, 60.0, "60", True, None):
    no("bad_request", "try", settings={"ppt": 100}, seconds=bad)
for bad in ("", " x", "x" * 41, "a\nb", 5, None, "\x1b[1m"):
    no("bad_request", "save_profile", name=bad, settings={"ppt": 100})
for bad in ([], [0, 0], [16], [-1], ["0"], [True], 0, None, [[0]]):
    no("bad_request", "test", cores=bad)
no("bad_request", "test", cores=[0], seconds=4); no("bad_request", "test", cores=[0], seconds=3601)
no("bad_request", "test", cores=[0], workload="--allow-extreme")
no("bad_request", "try", settings={"ppt": 100}, note="x" * 1001); no("bad_request", "try"); no("bad_request", "keep", id=7)
assert not any("set" in line for line in log())

section("limits")
for bad in ({"ppt": 44}, {"ppt": 176}, {"ppt": 10**9}, {"ppt": -1}, {"tctl": 59}, {"tctl": 96}, {"fmax": 3999}, {"fmax": 5851}, {"scalar": 2},
            {"co": {"3": -31}}, {"co": {"3": 1}}, {"tdc": 100}, {"edc": 200}, {"ppt": 100, "edc": 240}):
    no("limit", "try", settings=bad); no("limit", "save_profile", name="x", settings=bad)
assert "restart" in no("limit", "try", settings={"edc": 200})
assert cpu() == BIOS and not any("set" in line for line in log()), "something refused was written"

section("a trial runs out, whether or not the client is still there")
t = do("try", settings={"ppt": 120, "fmax": 4500, "co": {"0": -25, "15": -10}}, seconds=10, note="less heat")["trial"]
assert t["id"] and t["actor"] == "user" and t["total_s"] == 10 and 8 <= t["remaining_s"] <= 10 and t["note"] == "less heat"
assert cpu("ppt") == 120 and cpu("fmax") == 4500 and cpu("co") == [-25] + [-20] * 14 + [-10]
s = status()
assert s["current"]["ppt"] == 120 and s["baseline"]["ppt"] == 175 and s["baseline"]["co"]["0"] == -20 and s["trial"]["settings"]["ppt"] == 120
no("busy", "try", settings={"ppt": 100})
s = until(lambda s: not s["trial"])
assert cpu() == BIOS and "Nobody kept" in s["notice"], (cpu(), s["notice"])          # fmax went up in steps of 200, or zensmu would refuse
do("dismiss_notice"); assert status()["notice"] is None

section("keep, and revert to what was before and to the baseline")
t = do("try", settings={"ppt": 150}, seconds=600)["trial"]
no("not_found", "keep", id="999"); do("keep", id=t["id"]); no("not_found", "keep", id=t["id"])
assert status()["trial"] is None and cpu("ppt") == 150
do("try", settings={"ppt": 90, "tctl": 80}); do("revert")
assert cpu() == {**BIOS, "ppt": 150} and status()["notice"] is None
stop(); start()                                                    # kept settings outlive the service, and are not the baseline
assert status()["current"]["ppt"] == 150 and status()["baseline"]["ppt"] == 175 and cpu("ppt") == 150
do("revert"); assert cpu() == BIOS
do("try", settings=p["BIOS"]["settings"]); do("revert")            # the baseline itself is always allowed, also where not writable
assert do_read("history", limit=2)["events"][0]["kind"] == "revert" and len(do_read("history", limit=2)["events"]) == 2

section("who may do what")
for op, fields in {"try": {"settings": {"ppt": 100}}, "revert": {}, "test": {"cores": [0]}, "stop_test": {}, "save_profile": {"name": "x", "settings": {"ppt": 100}},
                   "keep": {"id": "1"}, "delete_profile": {"name": "x"}, "allow_ai": {"minutes": 60}, "dismiss_notice": {},
                   "set_limits": {"limits": {"ppt": [45, 230]}}, "set_boot_profile": {"name": None}}.items():
    no("ai_off", op, "ai", **fields)
for bad in (-1, 481, 1.5, True, None):
    no("bad_request", "allow_ai", minutes=bad)
do("allow_ai", minutes=480)
assert status()["ai"]["allowed"] and 28700 < status()["ai"]["expires_in_s"] <= 28800
for op, fields in {"keep": {"id": "1"}, "delete_profile": {"name": "x"}, "allow_ai": {"minutes": 60}, "dismiss_notice": {},
                   "set_limits": {"limits": {"ppt": [45, 230]}}, "set_boot_profile": {"name": None}, "revert": {}}.items():
    no("denied", op, "ai", **fields)
no("limit", "try", "ai", settings={"ppt": 200})
t = do("try", "ai", settings={"ppt": 100}, seconds=600)["trial"]
no("denied", "keep", "ai", id=t["id"]); do("revert", "ai"); assert cpu() == BIOS
do("save_profile", "ai", name="Cool", settings={"ppt": 100}); do("save_profile", "ai", name="Cool", settings={"ppt": 90})
do("save_profile", name="Daily", settings={"co": {"0": -25}})
no("denied", "save_profile", "ai", name="Daily", settings={"ppt": 100}); no("denied", "save_profile", name="bios", settings={"ppt": 100})
p = {p["name"]: p for p in do_read("profiles")["profiles"]}
assert p["Cool"]["draft"] and p["Cool"]["settings"] == {"ppt": 90} and p["Cool"]["actor"] == "ai" and not p["Daily"]["draft"]
do("save_profile", name="Cool", settings={"ppt": 90}); no("denied", "save_profile", "ai", name="Cool", settings={"ppt": 80})
do("delete_profile", name="Cool"); no("not_found", "delete_profile", name="Cool"); no("denied", "delete_profile", name="Eco")
do("try", "ai", settings={"ppt": 100}, seconds=600); do("allow_ai", minutes=0)
assert cpu() == BIOS and not status()["trial"], "turning AI off undoes its trial"
no("ai_off", "revert", "ai")
do("allow_ai", minutes=60); stop()
start(TUNING_ADMIN_UID=me + 1)                                     # now this is the user and not root
assert not status()["ai"]["allowed"], "the permission must not outlive the service"
no("denied", "set_limits", limits={"ppt": [45, 200]}); no("denied", "set_boot_profile", name=None)
do("try", settings={"ppt": 100}); do("revert"); stop()
start(TUNING_ADMIN_UID=me + 1, TUNING_UID=me + 2)                  # and now a stranger
assert ask("status")["code"] == ask("revert", actor="user")["code"] == "denied"
stop(); start()

section("limits of the user")
for bad in ({}, [], {"ppt": 100}, {"ppt": [45]}, {"ppt": [45, 100.0]}, {"power": [1, 2]}, {"ppt": [200, 100]}):
    no("bad_request", "set_limits", limits=bad)
for bad in ({"ppt": [45, 231]}, {"ppt": [9, 100]}, {"co": [-36, 0]}, {"scalar": [1, 5]}, {"tctl": [60, 96]}, {"fmax": [4000, 6201]}, {"edc": [100, 241]}):
    no("limit", "set_limits", limits=bad)
do("set_limits", limits={"ppt": [45, 200], "co": [-35, 0], "edc": [100, 240]})
c = status()["controls"]
assert (c["ppt"]["max"], c["co"]["min"], c["edc"]["writable"]) == (200, -35, False)
do("try", settings={"ppt": 200, "co": {"0": -35}}); assert cpu("ppt") == 200; do("revert"); assert cpu() == BIOS
do("set_limits", limits={"co": [-10, 0]})
no("limit", "try", settings={"co": {"0": -15}}); do("try", settings={"co": {"0": -20}}); do("revert")   # the baseline is always fine
do("set_limits", limits={"co": [-30, 0], "ppt": [45, 175]})

section("kill -9 during a trial")
do("try", settings={"ppt": 100, "fmax": 4000, "co": {"1": -30}}, seconds=600)
crash(); assert cpu("ppt") == 100
start()
s = status()
assert cpu() == BIOS and not s["trial"] and "service stopped during a trial" in s["notice"] and s["baseline"]["ppt"] == 175, s["notice"]
do("dismiss_notice")
t = do("try", settings={"ppt": 150})["trial"]; do("keep", id=t["id"])
do("try", settings={"ppt": 100}); crash(); start(); assert cpu() == {**BIOS, "ppt": 150}, "back to what was kept, not to the baseline"
do("try", settings={"ppt": 100}); crash(); (tmp / "run/state.json").write_text("{broken"); start()
assert cpu() == BIOS and status()["baseline"]["ppt"] == 175, "with its notes gone it goes back to the baseline"
do("try", settings={"ppt": 100}, seconds=600); stop(); assert cpu() == BIOS, "a clean stop undoes it at once"
start()

section("overheating and missing readings undo a trial")
do("try", settings={"tctl": 80}, seconds=600); fake(temp=81.9); time.sleep(.6)
assert status()["trial"], "within 2 degrees is fine"
fake(temp=82.5); s = until(lambda s: not s["trial"]); assert cpu() == BIOS and "above its limit of 80" in s["notice"]
fake(temp=60.0)
do("try", settings={"ppt": 100}, seconds=600); fake(telemetry="error")
s = until(lambda s: not s["trial"]); assert cpu() == BIOS and "could not be read" in s["notice"] and s["live"] is None and "cannot be read" in s["problem"]
no("hardware", "try", settings={"ppt": 100})
fake(telemetry="garbage"); time.sleep(.3); assert status()["live"] is None
fake(telemetry="ok"); s = until(lambda s: s["live"]); assert s["problem"] is None

section("writes that fail or do not stick")
for wrong in ({"fail": ["ppt"]}, {"ignore": ["ppt"]}, {"fail": ["co"]}, {"ignore": ["co"]}):
    fake(**wrong)
    assert "earlier ones are back" in no("hardware", "try", settings={"ppt": 100, "tctl": 90, "co": {"2": -22}})
    assert cpu() == BIOS and status()["problem"] is None and not status()["trial"]
    fake(fail=[], ignore=[])

section("undoing fails")
do("try", settings={"ppt": 100, "co": {"4": -28}}, seconds=10); fake(fail=["ppt"])
s = until(lambda s: s["problem"]); assert "could not be restored" in s["problem"] and cpu("ppt") == 100 and cpu("co")[4] == -20, "the rest is restored"
no("hardware", "try", settings={"ppt": 90}); no("hardware", "test", cores=[0]); no("hardware", "revert")
crash(); start(); assert "could not be restored" in status()["problem"], "it does not forget"
fake(fail=[]); do("revert"); assert cpu() == BIOS and status()["problem"] is None
do("try", settings={"ppt": 100}, seconds=10); fake(ignore=["ppt"]); until(lambda s: s["problem"]); fake(ignore=[])
until(lambda s: not s["problem"]); assert cpu() == BIOS, "it tries again by itself"

section("tests")
do("dismiss_notice")
t = do("test", cores=[0, 1], seconds=5)["test"]
assert t == {"id": t["id"], "actor": "user", "cores": [0, 1], "done": [], "core": 0, "seconds": 5, "workload": "mixed", "remaining_s": 10}, t
mark = json.loads((tmp / "state/testing.json").read_text()); assert mark["core"] == 0 and mark["co"] == -20
no("busy", "test", cores=[0]); no("busy", "try", settings={"ppt": 100})
s = until(lambda s: not s["test"])
assert s["cores"][0]["test"]["result"] == s["cores"][1]["test"]["result"] == "passed" and s["cores"][0]["test"]["seconds"] == 5
assert not (tmp / "state/testing.json").exists() and s["notice"] is None
t = do("try", settings={"co": {"0": -30, "1": -25}}, seconds=60)["trial"]                                    # the timer waits for a test
assert status()["cores"][0]["test"]["stale"] is True and status()["cores"][2]["test"] is None
time.sleep(.5); do("test", cores=[1], seconds=30); time.sleep(.8); assert status()["trial"]["remaining_s"] == 60
no("busy", "keep", id=t["id"])
s = until(lambda s: not s["test"]); assert s["trial"]["remaining_s"] >= 50 and s["cores"][1]["test"]["co"] == -25
fake(bad={"0": -28}); do("test", cores=[1, 0, 2], seconds=5)                                                # a failure undoes it
s = until(lambda s: not s["test"]); assert not s["trial"] and cpu() == BIOS and "Core 0 failed" in s["notice"]
assert s["cores"][0]["test"]["result"] == "failed" and s["cores"][0]["test"]["co"] == -30 and s["cores"][2]["test"] is None
fake(bad={}, crash=3); do("try", settings={"ppt": 100}, seconds=600); do("test", cores=[3], seconds=5)       # the test program dies
s = until(lambda s: not s["test"]); assert s["cores"][3]["test"]["result"] == "failed" and cpu() == BIOS
fake(crash=None); do("test", cores=[5], seconds=3600); do("stop_test"); no("not_found", "stop_test")
assert status()["cores"][5]["test"] is None
do("try", settings={"ppt": 100}, seconds=600); do("test", cores=[5], seconds=3600); do("revert")
assert cpu() == BIOS and not status()["test"] and not status()["trial"]
do("allow_ai", minutes=60); t = do("try", settings={"ppt": 150})["trial"]; do("keep", id=t["id"])
for who in ("ai", "user"):                                         # without a trial it only stops the test
    do("test", who, cores=[5], seconds=3600); do("revert", who); assert not status()["test"] and cpu("ppt") == 150
do("revert"); assert cpu() == BIOS
do("test", cores=[5], seconds=3600); fake(temp=99.0); s = until(lambda s: not s["test"]); assert "above its limit" in s["notice"]; fake(temp=60.0)

section("the PC freezes during a test")
do("try", settings={"co": {"6": -30}}, seconds=600); do("test", cores=[6], seconds=600); crash(); reboot(); start()
s = status()
assert s["cores"][6]["test"]["result"] == "froze" and s["cores"][6]["test"]["co"] == -30 and "froze" in s["notice"] and cpu() == BIOS
assert not s["trial"] and s["baseline"]["ppt"] == 175
do("dismiss_notice"); do("test", cores=[7], seconds=600); crash(); start()                                   # only the service died
s = status(); assert s["cores"][7]["test"] is None and s["notice"] is None

section("the boot profile")
do("save_profile", name="Daily", settings={"ppt": 140, "co": {"0": -25}}); do("save_profile", name="Other", settings={"ppt": 130})
no("denied", "set_boot_profile", name="Daily"); no("not_found", "set_boot_profile", name="None"); no("bad_request", "set_boot_profile")
stop()
def passed(seconds, core0=-25):
    return lambda r: (r.clear(), r.update({str(n): {"passed": {"-20" if n else str(core0): seconds}, "latest": {"result": "passed", "co": -20 if n else core0, "seconds": seconds, "time": 1}} for n in range(16)}))
edit_state("tests.json", passed(599)); start(); no("denied", "set_boot_profile", name="Daily"); stop()
edit_state("tests.json", passed(600)); start()
do("allow_ai", minutes=60); do("save_profile", "ai", name="Draft", settings={"ppt": 140, "co": {"0": -25}})
assert "draft" in no("denied", "set_boot_profile", name="Draft")
assert {p["name"]: p["tested"] for p in do_read("profiles")["profiles"]} == {"Daily": True, "Other": False, "Draft": True, "BIOS": False, "Stock curve": False, "Eco": False}
do("set_boot_profile", name="Daily"); assert cpu() == BIOS and status()["boot_profile"] == "Daily"
stop(); start(); assert cpu() == BIOS, "a restart of the service is not a boot"
stop(); reboot(); start()
s = status(); assert cpu("ppt") == 140 and cpu("co")[0] == -25 and s["baseline"]["ppt"] == 175 and not s["trial"] and s["notice"] is None
assert (tmp / "state/booting.json").exists(); crash(); start(); assert cpu("ppt") == 140, "a crash of the service leaves it"
crash(); reboot(); start()                                                                                    # 60 s were not over
s = status(); assert cpu() == BIOS and s["boot_profile"] is None and "did not stay up" in s["notice"]
do("dismiss_notice"); do("set_boot_profile", name="Daily"); stop(); reboot(); start(TUNING_SPEED=60)
time.sleep(1.6); assert not (tmp / "state/booting.json").exists(), "it has proven itself"
crash(); reboot(); start(); assert cpu("ppt") == 140 and status()["notice"] is None
do("save_profile", name="Daily", settings={"ppt": 175, "co": {"0": -25}})
s = status(); assert s["boot_profile"] is None and "no longer applied" in s["notice"], "a user must not change what an administrator chose"
do("set_boot_profile", name="Daily"); do("delete_profile", name="Daily"); assert status()["boot_profile"] is None
do("save_profile", name="Daily", settings={"ppt": 140, "co": {"0": -25}}); do("set_boot_profile", name="Daily"); stop(); reboot()
edit_state("tests.json", passed(10)); start()                                                                 # a core failed since
s = status(); assert cpu() == BIOS and s["boot_profile"] is None and "left out" in s["notice"]
stop(); edit_state("tests.json", passed(600)); start(); do("set_boot_profile", name="Daily"); do("dismiss_notice"); stop(); reboot(); fake(fail=["ppt"]); start()
s = status(); assert cpu() == BIOS and s["boot_profile"] is None and "left out" in s["notice"] and s["problem"] is None
stop(); reboot(); start(); do("dismiss_notice")

section("without the driver, with another version, with a broken zensmu")
def crippled(why):
    s = until(lambda s: s["controls"]["ppt"]["reason"] and why in s["controls"]["ppt"]["reason"])
    assert s["problem"] is None and s["notice"] is None and s["supported"] and not any(c["writable"] for c in s["controls"].values())
    assert s["live"]["temp_c"] == 61.5 and s["live"]["ccd_temps_c"] == [55.0, 33.0] and s["live"]["ppt_w"] is None
    assert len(s["cores"]) == 16 and s["cores"][9]["mhz"] == 4025 and s["cores"][9]["ccd"] == 1 and s["cores"][9]["cpus"] == [9, 25]
    assert why in no("hardware", "try", settings={"ppt": 100}); no("hardware", "test", cores=[0]); do("revert")
    subprocess.run([app], env=env, capture_output=True, check=True)
stop(); reboot(); driver(None)
start(); crippled("not loaded")
driver("0.5.0"); crippled("version 0.5.0")
driver(); s = until(lambda s: s["controls"]["ppt"]["writable"]); assert s["live"]["ppt_w"] == 63.0 and s["baseline"]["ppt"] == 175     # it starts to work by itself
driver(None); until(lambda s: s["live"] and s["live"]["temp_c"] == 61.5); driver(); until(lambda s: s["controls"]["ppt"]["writable"])
stop(); reboot(); fake(garbage=True); start(); crippled("no usable answer"); fake(garbage=False); until(lambda s: s["controls"]["ppt"]["writable"])
stop(); reboot(); start(TUNING_ZENSMU=tmp / "nothing"); crippled("zensmu is missing"); stop()
junk = tmp / "junk"; junk.write_bytes(b"\x7fELF nonsense"); junk.chmod(0o755); start(TUNING_ZENSMU=junk); crippled("cannot be started"); stop()
junk.write_text("#!/bin/sh\necho '{\"codename\": \"raphael\", \"topology\": 5, \"cores\": [3]}'\n"); start(TUNING_ZENSMU=junk); crippled("does not answer as expected"); stop()
put("proc/cpuinfo", CPUINFO.replace("97", "68").replace("7950X", "5950X")); start()
s = status(); assert not s["supported"] and s["problem"] is None and "Ryzen 7000" in s["controls"]["ppt"]["reason"] and s["live"]["temp_c"] == 61.5
put("proc/cpuinfo", CPUINFO); stop()

section("sleep puts the processor back to the BIOS settings")
reboot(); driver()
sys.stderr = open(tmp / "err", "a")
loop = tuning.Service(); os.makedirs(tmp / "run/zensmu", exist_ok=True); loop.tick(); assert loop.ready
loop.op_try({"ppt": 100}, 600, "", "user"); loop.op_test([0], 600, "mixed", "user"); fake(**BIOS)
loop.asleep -= 1000; loop.tick()
assert not loop.run["trial"] and not loop.test and "slept" in loop.config["notice"] and cpu() == BIOS
loop.op_try({"ppt": 100}, 600, "", "user"); loop.op_keep(loop.run["trial"]["id"], "user"); fake(**BIOS)
loop.config["notice"] = None; loop.asleep -= 1000; loop.tick(); assert "Apply yours again" in loop.config["notice"]
loop.op_allow_ai(1, "user"); request = {"op": "stop_test", "actor": "ai"}
for later, code in ((0, "not_found"), (59, "not_found"), (61, "ai_off")):                  # the permission runs out, also while the PC sleeps
    tuning.awake = lambda at=tuning.time.clock_gettime(time.CLOCK_BOOTTIME) * SPEED + later: at
    assert loop.answer(json.dumps(request).encode() + b"\n", me)["code"] == code, later
sys.stderr = sys.__stderr__

section("what zensmu was asked to do")
for line in log():
    words = line[6:]                                               # after --json --yes --state-dir X --guard-path X
    assert line[:3] == ["--json", "--yes", "--state-dir"] and line[4] == "--guard-path"
    end = next((i for i, w in enumerate(words) if w.startswith("--")), len(words))
    assert tuple(words[:end]) in ALLOWED and "--allow-extreme" not in line, line
assert not any("--edc" in line or "--tdc" in line for line in log()), "a control that cannot be restored was written"
if "Traceback" in (tmp / "err").read_text():
    sys.exit((tmp / "err").read_text()[-3000:])
print(f"ok: {len(done)} sections, {len(log())} zensmu calls, {time.monotonic() - began:.1f} s")
