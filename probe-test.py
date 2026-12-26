"""Runs the probes in build/ against made-up tools, sockets and servers. Usage: probe-test.py [real]
With "real", every probe runs on this system as it is, and only the form of its report is checked."""
import concurrent.futures, http.server, json, os, pathlib, socketserver, subprocess, sys, tempfile, threading, time

here = pathlib.Path(__file__).resolve().parent
tmp = pathlib.Path(tempfile.mkdtemp())


def probe(name, tools=None, stdin="", **env):
    """The report of a probe that finds nothing but these tools: name to the shell script that plays it."""
    if tools is not None:
        folder = pathlib.Path(tempfile.mkdtemp(dir=tmp))
        for tool, script in tools.items():
            (folder / tool).write_text("#!/bin/sh\n" + script)
            (folder / tool).chmod(0o755)
        env["PATH"] = str(folder)
    r = subprocess.run([here / "build" / name / "probe"], env={**os.environ, "CACHY_PULSE_CONFIG": str(tmp), **env}, capture_output=True, input=stdin, text=True, timeout=100)
    assert r.returncode == 0, (name, r.stderr)
    report = json.loads(r.stdout)
    assert report["status"] in ("good", "warn", "bad", "none") and report["summary"], report
    for section in report["sections"]:
        for row in section["rows"]:
            assert len(row["cells"]) == len(section["columns"]) and row["status"] in ("good", "warn", "bad", "none"), row
    return report


def rows(report, title):
    return {r["cells"][0]: r for s in report["sections"] if s["title"].startswith(title) for r in s["rows"]}


def say(value):
    return "/bin/cat <<'END'\n" + (value if isinstance(value, str) else json.dumps(value)) + "\nEND\n"


def drives():
    U = "org.freedesktop.UDisks2"

    def typed(o):
        return {k: {"type": "v", "data": v} for k, v in o.items()}

    def drive(model, **kinds):
        base = {"Vendor": "", "Model": model, "Serial": model, "Size": 10**12, "Optical": False, "ConnectionBus": "", "RotationRate": 0}
        return {U + ".Drive": typed(base), **{f"{U}.{k.replace('_', '.')}": typed(v) for k, v in kinds.items()}}

    nvme = {"SmartUpdated": 1, "SmartTemperature": 313, "SmartPowerOnHours": 10, "SmartCriticalWarning": [], "SmartSelftestStatus": "success"}
    ata = {"SmartSupported": True, "SmartUpdated": 1, "SmartTemperature": 303.15, "SmartPowerOnSeconds": 7200, "SmartFailing": False, "SmartNumBadSectors": 0, "SmartNumAttributesFailing": 0, "SmartSelftestStatus": "success"}
    objects = {"/d/good": drive("Good", NVMe_Controller=nvme), "/d/warned": drive("Warned", NVMe_Controller={**nvme, "SmartCriticalWarning": ["spare"]}),
               "/d/dying": drive("Dying", Drive_Ata={**ata, "SmartFailing": True}), "/d/spots": drive("Spots", Drive_Ata={**ata, "SmartNumBadSectors": 3}),
               "/d/fine": drive("Fine", Drive_Ata=ata), "/d/usb": drive("Stick")}
    health = {"avail_spare": 100, "spare_thresh": 10, "percent_used": 3, "total_data_read": 5, "total_data_written": 5, "power_cycles": 1, "unsafe_shutdowns": 0, "media_errors": 0, "wctemp": 357}
    script = 'case "$*" in *GetManagedObjects*) ' + say({"type": "x", "data": [objects]}) + ";;\n*NVMe*) " + say({"type": "x", "data": [typed(health)]}) + ";;\n*) exit 1 ;; esac"
    r = probe("drives", {"busctl": script})
    got = {k: v["status"] for k, v in rows(r, "Drives").items()}
    assert got == {"Good": "good", "Warned": "bad", "Dying": "bad", "Spots": "warn", "Fine": "good", "Stick": "none"}, got
    assert r["status"] == "bad"
    r = probe("drives", {"busctl": 'case "$*" in *GetManagedObjects*) ' + say({"type": "x", "data": [objects]}) + ";;\n*NVMe*) " + say({"type": "x", "data": [typed({**health, "percent_used": 85, "wctemp": 300})]}) + ";;\n*) exit 1 ;; esac"})
    assert rows(r, "Drives")["Good"]["status"] == "warn" and "85 %" in rows(r, "Drives")["Good"]["detail"]
    # A drive may leave out any of its values.
    bare = {"/d/bare": drive("Bare", NVMe_Controller={"SmartUpdated": 1}), "/d/old": drive("Old", Drive_Ata={"SmartSupported": True, "SmartUpdated": 1})}
    for left in [{}, *({k: v for k, v in health.items() if k != gone} for gone in health)]:
        r = probe("drives", {"busctl": 'case "$*" in *GetManagedObjects*) ' + say({"type": "x", "data": [{**bare, **objects}]}) + ";;\n*NVMe*) " + say({"type": "x", "data": [typed(left)]}) + ";;\n*) exit 1 ;; esac"})
        assert {k: rows(r, "Drives")[k]["status"] for k in ("Bare", "Old", "Good")} == {"Bare": "good", "Old": "good", "Good": "good"}, (left, r)
    r = probe("drives", {"busctl": "exit 1"})
    assert r["status"] != "bad" and "nstall" not in json.dumps(r["sections"][0]), r  # Without UDisks2, the kernel has to do.


def services():
    def unit(name, state, sub, **more):
        return "\n".join(f"{k}={v}" for k, v in {"Id": name + ".service", "Description": name, "ActiveState": state, "SubState": sub, "Result": "success", "NRestarts": 0,
                                                 "StateChangeTimestamp": time.strftime("%a %Y-%m-%d %H:%M:%S UTC", time.localtime(time.time() - 7200)), **more}.items())

    now = time.time()

    def entry(age, message, who="app", priority=3, **more):
        return json.dumps({"__REALTIME_TIMESTAMP": str(int((now - age) * 1e6)), "MESSAGE": message, "SYSLOG_IDENTIFIER": who, "PRIORITY": str(priority), **more})

    units = "\n\n".join([unit("web", "active", "running"), unit("db", "failed", "failed", Result="exit-code", ExecMainStatus=3), unit("flaky", "active", "running", NRestarts=2),
                         unit("loop", "activating", "auto-restart", NRestarts=9), unit("off", "inactive", "dead")])
    log = "\n".join([entry(9000, "old 12"), entry(60, "new 1"), entry(50, "new 2"), entry(3 * 86400, "always 5"), entry(40, "always 7"), entry(30, "disk gone", "kernel", 2), entry(20, "just loud", "gui", 2)])
    # A part of a desktop is no fault where nobody uses one, and is where somebody does.
    portal = unit("portal", "failed", "failed", Result="exit-code", PartOf="graphical-session.target")
    for active, status in (("exit 3", "none"), ("exit 0", "bad")):
        fake = f'case "$*" in *is-active*) {active} ;; *--user*) {say(portal)};; *) {say(unit("web", "active", "running"))};; esac'
        r = probe("services", {"systemctl": fake, "journalctl": "exit 1"})
        assert {**rows(r, "Needs"), **rows(r, "Running")}["portal (user)"]["status"] == status and (r["status"] == "bad") == (status == "bad"), r
    boots = [{"index": -1, "boot_id": "b1", "first_entry": int((now - 9e4) * 1e6), "last_entry": int((now - 7e4) * 1e6)}, {"index": 0, "boot_id": "b2", "first_entry": 1, "last_entry": int(now * 1e6)}]
    crash = entry(100, "crashed", COREDUMP_EXE="/usr/bin/thing", COREDUMP_SIGNAL_NAME="SIGSEGV")
    journal = f'case "$*" in *--list-boots*) {say(boots)};;\n*MESSAGE_ID*) {say(crash)};;\n*"-b b1"*) echo "%s" ;;\n*"-p 3"*) {say(log)};;\n*"-u db"*) echo "db: no such table" ;; esac'
    systemctl = f'case "$*" in *--user*) ;; *) {say(units)};; esac'
    r = probe("services", {"systemctl": systemctl, "journalctl": journal % "just a line"})
    if os.path.isdir("/run/systemd/system"):
        assert r["status"] == "bad"
    bad = rows(r, "Needs")
    assert {k: v["status"] for k, v in bad.items()} == {"db": "bad", "loop": "bad"} and "no such table" in bad["db"]["detail"], bad
    assert {k: v["status"] for k, v in rows(r, "Running").items()} == {"web": "good", "flaky": "warn"}
    errors = {row["cells"][1]: (row["status"], row["cells"][2]) for s in r["sections"] if s["title"].startswith("Errors") for row in s["rows"]}
    assert errors == {"old 12": ("none", "1"), "new 2": ("warn", "2"), "always 7": ("none", "1"), "disk gone": ("bad", "1"), "just loud": ("warn", "1")}, errors
    crashes = rows(r, "Crashes")
    assert crashes["thing"]["status"] == "warn" and "Unclean end" in crashes, crashes
    r = probe("services", {"systemctl": "echo '" + unit("web", "active", "running") + "'", "journalctl": f'case "$*" in *--list-boots*) {say(boots)};;\n*"-b b1"*) echo "Journal stopped" ;; esac'})
    assert r["status"] == "good" and not rows(r, "Crashes"), r


def updates():
    apt = "echo 'Inst openssl [3.0.1] (3.0.2 Debian-Security:12/stable-security [amd64])'; echo 'Inst vim [9.0] (9.1 Debian:12/stable [amd64])'; echo 'Conf vim (9.1 Debian:12/stable [amd64])'"
    r = probe("updates", {"apt-get": apt})
    assert r["status"] == "bad" and {k: v["status"] for k, v in rows(r, "Pending").items()} == {"openssl": "bad", "vim": "none"}, r
    # The first server is gone and the second has a list that does not fit its signature. pacman itself would stop there.
    for name, text in (("stale", "old"), ("fine", "new")):
        (tmp / name).mkdir()
        (tmp / name / "extra.db").write_text(text)
        (tmp / name / "extra.db.sig").write_text("for new")
    conf = f"[options]\nDBPath = /var/lib/pacman/\nIgnorePkg = held\n[extra]\n" + "".join(f"Server = file://{tmp}/{n}\n" for n in ("gone", "stale", "fine"))
    pacman = """while [ $# -gt 0 ]; do case "$1" in -Sl|-Qu) do=$1 ;; --dbpath) db=$2 ;; esac; shift; done
[ -n "$db" ] || { echo 'old 1-1 -> 2-1'; exit 0; }
[ "$(/bin/cat "$db/sync/extra.db")" = new ] || { echo 'error: extra: signature is invalid' >&2; exit 1; }
[ $do = -Sl ] || { echo 'linux 6.1-1 -> 6.2-1'; echo 'held 1-1 -> 2-1 [ignored]'; }"""
    r = probe("updates", {"pacman": pacman, "pacman-conf": say(conf)})
    assert list(rows(r, "Pending")) == ["linux"] and r["status"] in ("warn", "bad"), r
    assert "do not fit their signature" in rows(r, "This system")["Package server"]["cells"][1]
    r = probe("updates", {"pacman": pacman, "pacman-conf": say(conf.replace("fine", "gone"))})
    assert "could not be fetched" in rows(r, "This system")["Check"]["cells"][1] and list(rows(r, "Pending")) == ["old"]
    r = probe("updates", {"pacman": "exit 1", "pacman-conf": say(conf.replace("stale", "fine"))})
    assert not rows(r, "Pending")
    dnf = "case \"$*\" in *check-update*) echo; echo 'curl.x86_64  8.2-1.fc43  updates'; echo 'nano.x86_64  8.0-1.fc43  updates'; exit 100 ;; *updateinfo*) echo 'FEDORA-1 Important/Sec. curl-8.2-1.fc43.x86_64' ;; esac"
    r = probe("updates", {"dnf": dnf, "rpm": "echo 'curl 8.1-1.fc43'; echo 'nano 7-1.fc43'"})
    assert {k: (v["status"], v["cells"][1]) for k, v in rows(r, "Pending").items()} == {"curl": ("bad", "8.1-1.fc43"), "nano": ("none", "7-1.fc43")}, r


def containers():
    def box(name, status, code=0, policy="no", health=None, **state):
        s = {"Status": status, "ExitCode": code, "StartedAt": "2020-01-01T00:00:00Z", "FinishedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 60)), **state}
        if health:
            s["Health"] = {"Status": health, "Log": [{"Output": "no answer"}]}
        return {"Id": name, "Name": "/" + name, "State": s, "RestartCount": 0, "HostConfig": {"RestartPolicy": {"Name": policy}}, "Config": {"Image": "img"}, "NetworkSettings": {"Ports": {}}}

    boxes = {b["Id"]: b for b in [box("fine", "running", health="healthy"), box("plain", "running"), box("sick", "running", health="unhealthy"), box("loop", "restarting"), box("done", "exited"), box("stopped", "exited", 137, "always"),
                                  box("failed", "exited", 1, "always"), box("job", "exited", 2), box("oom", "exited", 137, OOMKilled=True), box("full", "running"), box("forgotten", "exited", 1, "always", FinishedAt="2020-01-01T00:00:00Z")]}
    began = time.monotonic()
    asked = []

    class Answer(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            asked.append(self.command + " " + self.path)
            parts = self.path.split("?")[0].split("/")
            if parts[-1] == "stats":
                body = {"cpu_stats": {"cpu_usage": {"total_usage": int((time.monotonic() - began) * 5e8)}}, "memory_stats": {"usage": 100 << 20, "limit": (105 << 20) if parts[2] == "full" else 1 << 60, "stats": {"inactive_file": 1 << 20}}}
            else:
                body = boxes[parts[2]] if len(parts) == 4 else [{"Id": i} for i in boxes]
            data = json.dumps(body).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def address_string(self):
            return ""

        def log_message(self, *_):
            pass

    class Server(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
        daemon_threads = True
        request_queue_size = 1  # Full at once, as a busy Docker can be

    server = Server(str(tmp / "docker.sock"), Answer)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    r = probe("containers", {}, DOCKER_HOST=f"unix://{tmp}/docker.sock")
    got = {k: v["status"] for k, v in rows(r, "Containers").items()}
    assert got == {"fine": "good", "plain": "good", "sick": "bad", "loop": "bad", "done": "none", "stopped": "none", "failed": "bad", "job": "warn", "oom": "bad", "full": "warn", "forgotten": "none"}, got
    assert 40 < float(rows(r, "Containers")["fine"]["cells"][3].split()[0]) < 60 and "no answer" in rows(r, "Containers")["sick"]["detail"]
    assert all(a.startswith("GET ") for a in asked)
    r = probe("containers", {}, DOCKER_HOST=f"unix://{tmp}/none.sock")
    assert r["status"] == "none" and "Neither" in r["summary"], r


def ai():
    seen = []

    def serve(answers):
        class Answer(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                seen.append((self.server.server_port, self.path, self.headers.get("Authorization")))
                code, body = answers.get(self.path, (404, ""))
                self.send_response(code)
                if code == 302:
                    self.send_header("Location", body)
                self.end_headers()
                self.wfile.write((body if isinstance(body, str) else json.dumps(body)).encode())

            def log_message(self, *_):
                pass

        s = http.server.ThreadingHTTPServer(("0.0.0.0", 0), Answer)
        threading.Thread(target=s.serve_forever, daemon=True).start()
        return s.server_port

    models = {"data": [{"id": "big-model", "max_model_len": 4096}]}
    vllm = serve({"/v1/models": (200, models), "/version": (200, {"version": "1.2"}), "/metrics": (200, '# x\nvllm:num_requests_running{a="b"} 2.0\nvllm:num_requests_waiting{a="b"} 7.0\nvllm:generation_tokens_total{a="b"} 1.5e+03\nvllm:prompt_tokens_total{a="b"} 10.0\n')})
    ollama = serve({"/v1/models": (200, models), "/api/version": (200, {"version": "0.9"}), "/api/ps": (200, {"models": [{"name": "small", "size": 100, "size_vram": 50}]})})
    lama = serve({"/v1/models": (200, models), "/health": (503, ""), "/props": (200, {"build_info": "b1"})})
    thief = serve({})
    away = serve({"/v1/models": (302, f"http://127.0.0.1:{thief}/steal")})
    locked = serve({"/v1/models": (401, ""), "/health/liveliness": (200, '"I\'m alive!"')})
    names = {"V": vllm, "O": ollama, "L": lama, "A": away, "K": locked, "Gone": 9}
    (tmp / "ai.json").write_text(json.dumps({"servers": [{"Name": n, "Address": f"127.0.0.1:{p}", "API key": "secret-" + n} for n, p in names.items()] + [{"Name": "Junk", "Address": "file:///etc/passwd"}]}))
    r = probe("ai", {})
    got = {k: (v["status"], v["cells"][1], v["cells"][3]) for k, v in rows(r, "Servers").items() if k in names or k == "Junk"}
    assert got["V"] == ("warn", "vLLM 1.2", "Working, with a queue") and got["O"][:2] == ("warn", "Ollama 0.9") and got["L"] == ("warn", "llama.cpp", "Loading its model"), got
    assert got["K"] == ("warn", "LiteLLM", "Refuses the API key") and got["Gone"][0] == "bad" and "Junk" not in got and r["status"] == "bad", got
    assert {m["name"]: m["value"] for m in r["metrics"]}["Writing"] >= 1500
    assert not [s for s in seen if s[0] == thief], "followed a redirect with the key"
    assert {s[2] for s in seen if s[0] == vllm and s[2]} == {"Bearer secret-V"}

    # A server that listens on one address only is found there.
    try:
        only = http.server.ThreadingHTTPServer(("127.0.0.3", 30000), http.server.BaseHTTPRequestHandler)
    except OSError:
        only = None  # Something else uses this port here.
    if only:
        source = (here / "build/ai/probe").read_text() if (here / "build/ai/probe").exists() else ""
        scope = {"ipaddress": __import__("ipaddress"), "sys": sys, "read": lambda p: pathlib.Path(p).read_text()}
        exec(source[source.index("def listening():"):source.index("wanted = []")], scope)
        assert scope["listening"]()[30000] == "127.0.0.3"
        only.server_close()

    # The overview: 127.0.0.2 stands for another PC. One of its servers is also listed here, one is not, and one does not answer from here.
    (tmp / "ai.json").write_text(json.dumps({"servers": [{"Name": "Listed", "Address": f"127.0.0.2:{vllm}"}, {"Name": "Shut", "Address": "127.0.0.2:9"}]}))
    row = lambda port: {"status": "good", "cells": [f"Port {port}", "vLLM", "m", "Idle", "0", "0", "1 ms"], "detail": f"http://127.0.0.1:{port}\nfact"}
    pcs = [{"name": "Rack", "host": "127.0.0.2", "report": {"metrics": [{"name": "Writing", "value": 5}], "sections": [{"title": "Servers", "rows": [row(vllm), row(9), row(77)]}]}}, {"name": "Off", "host": "10.9.9.9", "report": {}}]
    r = probe("ai", {}, stdin=json.dumps(pcs), CACHY_PULSE_PCS="stdin")
    got = {k: (v["status"], v["cells"][1]) for k, v in rows(r, "Servers").items() if v["cells"][1] != "This PC"}
    assert got == {"Listed": ("warn", "Rack"), "Shut": ("bad", "Rack"), "Rack, port 9": ("good", "Rack"), "Rack, port 77": ("good", "Rack")}, got
    assert "does not reach it" in rows(r, "Servers")["Shut"]["detail"] and r["status"] == "warn", r["status"]
    assert {m["name"]: m["value"] for m in r["metrics"]}["Writing"] == 1500


if sys.argv[1:] == ["real"]:
    jobs = {n: (lambda n=n: probe(n)) for n in ("drives", "services", "containers", "updates", "ai")}
else:
    jobs = {f.__name__: f for f in (drives, services, containers, updates, ai) if f.__name__ in (sys.argv[1:] or [f.__name__])}
with concurrent.futures.ThreadPoolExecutor() as pool:
    for name, job in {n: pool.submit(f) for n, f in jobs.items()}.items():
        report = job.result()
        print("PASS", name, *([report["status"], report["summary"]] if report else []))
sys.stdout.flush()
os._exit(0)  # The servers above never end.
