"""Runs the real service against a made-up hwmon tree. Touches no hardware.
Usage: test.py [cachy-pulse's gui-test]   With it, the page is rendered too."""
import atexit, json, os, pathlib, signal, subprocess, sys, tempfile, time

here = pathlib.Path(__file__).resolve().parent
tmp = pathlib.Path(tempfile.mkdtemp())
fan, cpu = tmp / "hwmon0", tmp / "hwmon1"
fan.mkdir(); cpu.mkdir()
(cpu / "name").write_text("k10temp"); (cpu / "temp1_input").write_text("50000")
(fan / "name").write_text("nct6687")
for n, label in enumerate(["CPU Fan", "Pump Fan"] + [f"System Fan #{i}" for i in range(1, 6)], 1):
    (fan / f"fan{n}_label").write_text(label); (fan / f"fan{n}_input").write_text("1500" if n < 5 else "0")
    (fan / f"pwm{n}").write_text("77"); (fan / f"pwm{n}_enable").write_text("2")
env = dict(os.environ, FAN_SYSFS=str(tmp), FAN_SOCKET=str(tmp / "s"), FAN_STATE=str(tmp / "c.json"), QT_QPA_PLATFORM="offscreen")
app = str(here / "cachy-fan-control")


def start():
    p = subprocess.Popen([app, "daemon"], env=env, stderr=subprocess.DEVNULL)
    atexit.register(p.kill)
    for _ in range(50):
        if (tmp / "s").exists(): break
        time.sleep(.05)
    time.sleep(.2)
    return p


def run(*args, ok=True):
    r = subprocess.run([app, *args], env=env, capture_output=True, text=True)
    assert (r.returncode == 0) == ok, (args, r)
    return r.stdout + r.stderr


def get(name): return (fan / name).read_text()
def put(name, value): (fan / name).write_text(value)
def manual(*which):  # The made-up files do not switch by themselves as the driver does.
    for n in which: put(f"pwm{n}_enable", "1")
def heat(c): (cpu / "temp1_input").write_text(str(int(c * 1000))); time.sleep(1.3)


p = start()
assert "without fan control" in run(ok=False)                     # read-only driver is recognised
put("fan_control_watchdog", "0"); time.sleep(1.3)
assert run().count("BIOS") == 7
assert get("pwm2") == "77", "the default must not write"

run("2", "fixed", "60"); manual(2)
assert get("pwm2") == "153" and get("fan_control_watchdog") == "15" and get("pwm1") == "77"
run("3", "fixed", "40"); manual(3)
assert get("pwm3") == "102" and get("pwm2") == "153"
assert "from 30 to 100" in run("2", "fixed", "10", ok=False)
assert "does not exist" in run("8", "fixed", "50", ok=False)
assert "must rise" in run("2", "curve", "60:80", "50:90", ok=False)
assert "Usage" in run("2", "faster", ok=False)

heat(93); assert get("pwm2") == get("pwm3") == "255"              # overheat override
heat(88); assert get("pwm2") == "255"                             # holds until 85
heat(80); assert get("pwm2") == "153" and get("pwm3") == "102"
(cpu / "temp1_input").write_text("junk"); time.sleep(1.3)
assert get("pwm2") == "255"                                       # sensor lost
heat(50); assert get("pwm2") == "153"
put("fan2_input", "0"); time.sleep(6.5)
assert get("pwm2") == "255" and get("pwm3") == "102"              # only the stalled one
put("fan2_input", "1500"); time.sleep(1.3)

if os.getuid():                                                   # root ignores file permissions
    # One header fails: it goes back to the BIOS, the other stays under control and leased.
    (fan / "pwm2").chmod(0o444)
    assert "cannot be set" in run("2", "fixed", "70")
    assert get("pwm2_enable") == "2" and get("pwm3") == "102"
    put("fan_control_watchdog", "9"); time.sleep(1.3)
    assert get("fan_control_watchdog") == "15"
    # It cannot even be handed back: nothing refreshes the lease, so the driver takes over.
    (fan / "pwm2").chmod(0o644); run("2", "fixed", "70"); manual(2)
    (fan / "pwm2_enable").chmod(0o444); run("2", "auto", ok=False)
    put("fan_control_watchdog", "9"); time.sleep(2.5)
    assert get("fan_control_watchdog") == "9"
    (fan / "pwm2_enable").chmod(0o644); time.sleep(1.3)
    assert get("fan_control_watchdog") == "15" and get("pwm2_enable") == "2"

run("2", "curve", "40:50", "60:70", "80:100"); manual(2)
assert get("pwm2") == "153"
heat(70); assert get("pwm2") == str(round(85 * 2.55)), get("pwm2")
heat(40); assert int(get("pwm2")) > 200                           # falls gradually

if len(sys.argv) > 1:                                             # Cachy Pulse's page test, with this service behind it
    build = here.parent / "build"
    subprocess.run([str(pathlib.Path(sys.argv[1]).resolve())], env=dict(env, CACHY_PULSE_PLUGINS=str(build)), check=True, timeout=90,
                   cwd=pathlib.Path(sys.argv[1]).resolve().parent)
    saved = json.loads((tmp / "c.json").read_text())["headers"]
    assert saved["2"]["mode"] == "curve" and saved["3"]["mode"] == "fixed" and "1" not in saved, "opening the page changed settings"

run("3", "auto")
assert get("pwm3_enable") == "2" and get("fan_control_watchdog") == "15"
manual(2)
p.send_signal(signal.SIGTERM); assert p.wait(5) == 0
assert get("pwm2_enable") == "2" and get("fan_control_watchdog") == "0" and not (tmp / "s").exists()
p = start()
assert "curve 40:50" in run()                                     # settings survive a restart
p.terminate(); p.wait(5)
print("PASS fan-control")
