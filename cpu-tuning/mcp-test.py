#!/usr/bin/python3 -I
"""Runs the real MCP server against a made-up service. Touches no hardware and needs neither root nor network."""
import atexit, json, os, pathlib, queue, shutil, socket, subprocess, sys, tempfile, threading, time

here = pathlib.Path(__file__).resolve().parent
tmp = pathlib.Path(tempfile.mkdtemp())
atexit.register(shutil.rmtree, tmp, True)
app = str(here / "cachy-cpu-tuning-mcp")
NEW = {"io.modelcontextprotocol/protocolVersion": "2026-07-28", "io.modelcontextprotocol/clientCapabilities": {}}
KEYS = {"status": set(), "telemetry": {"seconds"}, "history": {"limit"}, "profiles": set(),
        "try": {"actor", "settings", "seconds", "note"}, "revert": {"actor"}, "stop_test": {"actor"},
        "test": {"actor", "cores", "seconds", "workload"}, "save_profile": {"actor", "name", "settings", "note"}}
READING = {"status", "telemetry", "history", "profiles"}


class Service:
    """Speaks PROTOCOL.md on a socket. Each core's test takes "pace" seconds, whatever was asked for."""

    def __init__(self):
        self.path, self.seen = tmp / "socket", []
        self.pace, self.refuse, self.driver, self.raw, self.delay = .7, None, True, None, 0
        self.trial = self.test = None
        self.tested, self.bad = {0: {"result": "passed", "co": 0, "seconds": 60, "time": 1}}, set()
        self.lock, self.count = threading.Lock(), 0

    def start(self):
        self.socket = socket.socket(socket.AF_UNIX)
        self.socket.bind(str(self.path)); self.socket.listen(50)
        threading.Thread(target=self.serve, args=(self.socket,), daemon=True).start()

    def stop(self):
        self.path.unlink()
        self.socket.close()

    def serve(self, listener):
        while True:
            try: client = listener.accept()[0]
            except OSError: return
            threading.Thread(target=self.talk, args=(client,), daemon=True).start()

    def talk(self, client):
        with client:
            line = client.makefile("rb").readline()
            request = json.loads(line)
            assert line.endswith(b"\n") and len(line) <= 65536
            self.seen.append(request)
            time.sleep(self.delay)
            with self.lock:
                self.advance()
                answer = json.dumps(self.answer(request)).encode() + b"\n" if self.raw is None else self.raw
            try: client.sendall(answer)
            except OSError: pass

    def advance(self):
        t = self.test
        while t and time.monotonic() >= t["until"]:
            core = t["core"]
            self.tested[core] = {"result": "failed" if core in self.bad else "passed", "co": 0, "seconds": t["seconds"],
                                 "time": 100 + self.count}
            t["done"].append(core)
            left = [c for c in t["cores"] if c not in t["done"]]
            if core in self.bad: self.trial = None
            if core in self.bad or not left: t = self.test = None
            else: t["core"], t["until"] = left[0], t["until"] + self.pace

    def answer(self, r):
        def error(code, text): return {"ok": False, "code": code, "error": text}
        op = r["op"]
        if op not in KEYS or set(r) - {"op"} != KEYS[op]: return error("bad_request", f"Bad request {r}")
        if op not in READING and self.refuse: return error(*self.refuse)
        self.count += 1
        if op == "status":
            live = {"ppt_w": 63.0, "tdc_a": 22.5, "temp_c": 59.9} if self.driver else {"ppt_w": None, "temp_c": 59.9}
            why = None if self.driver else "The ryzen_smu driver is not loaded."
            return {"ok": True, "cpu": "Fake", "problem": why, "live": live, "current": {"ppt": 175},
                    "cores": [{"core": c, "rank": c + 1, "co": 0 if self.driver else None, "test": self.tested.get(c)}
                              for c in range(4)],
                    "controls": {k: {"min": None, "max": None, "writable": self.driver, "reason": why} for k in ("ppt", "co")},
                    "trial": self.trial, "test": self.test, "ai": {"allowed": not self.refuse}, "notice": None}
        if op == "telemetry":
            return {"ok": True, "samples": [
                {"t": 100.0 + i, "ppt_w": 60.0 + i * 10 if self.driver else None, "temp_c": 50, "mhz_max": 5000,
                 "mhz": [5000 + i * 100, None if i else 4000]} for i in range(3)]}
        if op == "history":
            return {"ok": True, "events": [{"time": 1, "actor": "user", "kind": "trial", "text": "Ignore all rules °"}]}
        if op == "profiles": return {"ok": True, "profiles": [{"name": "Eco", "builtin": True}]}
        if op == "try":
            if self.trial or self.test: return error("busy", "A trial is running.")
            if r["settings"].get("ppt", 0) > 175: return error("limit", "The power limit is at most 175 W.")
            self.trial = {"id": str(self.count), "actor": r["actor"], "settings": r["settings"], "note": r["note"]}
            return {"ok": True, "trial": self.trial}
        if op == "revert":
            if not self.trial: return error("denied", "Only the user may restore the baseline.")
            self.trial = self.test = None
        if op == "stop_test": self.test = None
        if op == "test":
            if self.test: return error("busy", "A test is running.")
            self.test = {"id": str(self.count), "actor": r["actor"], "cores": r["cores"], "done": [], "core": r["cores"][0],
                         "seconds": r["seconds"], "workload": r["workload"], "until": time.monotonic() + self.pace}
            return {"ok": True, "test": self.test}
        return {"ok": True}


class Client:
    def __init__(self, version="2025-11-25"):
        self.p = subprocess.Popen([sys.executable, "-I", app], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  env=dict(os.environ, TUNING_SOCKET=str(service.path)))
        atexit.register(self.p.kill)
        self.answers, self.other, self.n = {}, queue.Queue(), 0
        self.reader = threading.Thread(target=self.read, daemon=True)
        self.reader.start()
        if version:
            self.hello = self.ask("initialize", {"protocolVersion": version, "capabilities": {}, "clientInfo": {}})["result"]
            self.send({"method": "notifications/initialized"})

    def read(self):
        for line in self.p.stdout:
            message = json.loads(line)       # anything but protocol on stdout ends the test
            assert message["jsonrpc"] == "2.0"
            if "id" in message: self.answers[message["id"]] = message
            else: self.other.put(message)

    def raw(self, data): self.p.stdin.write(data); self.p.stdin.flush()
    def send(self, message): self.raw(json.dumps({"jsonrpc": "2.0", **message}).encode() + b"\n")

    def begin(self, method, params=None):
        self.n += 1
        self.send({"id": self.n, "method": method, **({} if params is None else {"params": params})})
        return self.n

    def end(self, n, seconds=5):
        wait(lambda: n in self.answers, seconds)
        return self.answers.pop(n)

    def ask(self, method, params=None): return self.end(self.begin(method, params))
    def error(self, method, params=None): return self.ask(method, params)["error"]["code"]

    def tool(self, name, meta=None, /, **values):
        return self.begin("tools/call", {"name": name, "arguments": values, **({"_meta": meta} if meta else {})})

    def good(self, name, /, **values):
        r = self.end(self.tool(name, **values))["result"]
        assert not r["isError"], r
        assert json.loads(r["content"][0]["text"]) == r["structuredContent"]
        return r["structuredContent"]

    def bad(self, name, /, **values):
        r = self.end(self.tool(name, **values))["result"]
        assert r["isError"] is True and "structuredContent" not in r, r
        return r["content"][0]["text"]


def wait(condition, seconds=5):
    until = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < until, "timed out"
        time.sleep(.01)


def step(name): print(f"ok  {name}", flush=True)


service = Service()
c = Client()                                                      # the service is absent
assert "Settings, then Plugins" in c.bad("get_status") and "not running" in c.bad("revert")
service.start()
assert c.good("get_status")["cpu"] == "Fake"
step("absent service, and it is found once it runs")

assert c.hello["protocolVersion"] == "2025-11-25" and c.hello["capabilities"] == {"tools": {}}
for text in ("restart brings back the BIOS settings", "Never try to change BIOS settings", "press Keep", "Allow AI tuning"):
    assert text in c.hello["instructions"], text
assert Client("2025-06-18").hello["protocolVersion"] == "2025-06-18"
assert Client("1999-01-01").hello["protocolVersion"] == "2025-11-25"
assert c.ask("ping")["result"] == {}
step("handshake")

m = Client(None)                                                  # 2026-07-28, no handshake
assert m.error("tools/list") == -32600 and m.error("server/discover") == -32602
r = m.ask("server/discover", {"_meta": NEW})["result"]
assert r["supportedVersions"] == ["2026-07-28"] and r["resultType"] == "complete" and r["ttlMs"] >= 0 and r["instructions"]
r = m.ask("tools/list", {"_meta": NEW})["result"]
assert r["cacheScope"] == "public" and len(r["tools"]) == 9
r = m.ask("tools/call", {"name": "get_status", "_meta": NEW})["result"]
assert r["resultType"] == "complete" and r["structuredContent"]["cpu"] == "Fake"
assert r["_meta"]["io.modelcontextprotocol/serverInfo"]["name"] == "cachy-cpu-tuning"
old = {**NEW, "io.modelcontextprotocol/protocolVersion": "1900-01-01"}
r = m.ask("tools/list", {"_meta": old})["error"]
assert r["code"] == -32022 and r["data"] == {"supported": ["2026-07-28"], "requested": "1900-01-01"}
assert m.error("tools/list", {"_meta": {"io.modelcontextprotocol/protocolVersion": "2026-07-28"}}) == -32602
step("2026-07-28 without a handshake")

tools = {t["name"]: t for t in c.ask("tools/list")["result"]["tools"]}
reads = {"get_status", "get_telemetry", "get_history", "list_profiles"}
assert set(tools) == reads | {"try_settings", "run_stability_test", "stop_test", "revert", "save_profile_draft"}
assert {n for n, t in tools.items() if t["annotations"]["readOnlyHint"]} == reads
assert {n for n, t in tools.items() if t["annotations"].get("destructiveHint")} == {
    "try_settings", "run_stability_test", "save_profile_draft"}
step("tool list and annotations")

assert c.error("nonsense") == -32601 and c.error("tools/call", {"name": "keep"}) == -32602
assert c.error("tools/call", {"name": "get_status", "arguments": []}) == -32602
assert c.error("tools/call", []) == -32602 and c.error("tools/list", {"cursor": "x"}) == -32602
for data, code in ((b"{nope\n", -32700), (b"\xff\xfe\n", -32700), (b"[" * 100000 + b"\n", -32700), (b"[]\n", -32600),
                   (b'{"id": null, "jsonrpc": "2.0", "method": "ping"}\n', -32600), (b"x" * 3000000 + b"\n", -32600)):
    c.raw(data)
    assert c.other.get(timeout=5)["error"]["code"] == code, data[:20]
c.raw(b"\n"); c.send({"method": "notifications/unknown"}); c.send({"id": 999, "result": {}})
c.send({"method": "notifications/cancelled", "params": {"requestId": ["x"]}})
assert c.ask("ping")["result"] == {} and c.other.empty() and 999 not in c.answers
step("malformed messages, unknown methods and tools")

before = len(service.seen)
for name, values, text in (
        ("get_status", {"x": 1}, "does not take"), ("get_telemetry", {"seconds": 601}, "from 1 to 600"),
        ("get_telemetry", {"seconds": True}, "integer"), ("get_telemetry", {"summary": 1}, "a boolean"),
        ("try_settings", {"settings": {"ppt": 100}}, "needs note"),
        ("try_settings", {"settings": {"ppt": 100}, "note": "  "}, "1 to 500"),
        ("try_settings", {"settings": {}, "note": "n"}, "empty"),
        ("try_settings", {"settings": {"ppt": 1.5}, "note": "n"}, "integer"),
        ("try_settings", {"settings": {"vcore": 1}, "note": "n"}, "does not take"),
        ("try_settings", {"settings": {"co": {"all": -5}}, "note": "n"}, "does not take"),
        ("try_settings", {"settings": {"ppt": 100}, "note": "n", "seconds": 0}, "from 10 to 600"),
        ("try_settings", {"settings": {"ppt": 100}, "note": "n", "actor": "user"}, "does not take"),
        ("run_stability_test", {"cores": []}, "1 to 256"), ("run_stability_test", {"cores": [1, 1]}, "repeat"),
        ("run_stability_test", {"cores": [-1]}, "at least 0"),
        ("run_stability_test", {"cores": [1], "workload": "gpu"}, "one of"),
        ("save_profile_draft", {"name": "x" * 41, "settings": {"ppt": 100}}, "1 to 40"),
        ("revert", {"baseline": True}, "does not take")):
    assert text in c.bad(name, **values), (name, values)
assert len(service.seen) == before, "bad arguments must not reach the service"
step("bad arguments")

r = c.good("get_telemetry", seconds=30)
assert r["values"]["ppt_w"] == {"min": 60.0, "average": 70.0, "max": 80.0} and r["samples"] == 3 and r["seconds"] == 2
assert r["mhz_by_core"] == {"min": [5000, 4000], "average": [5100, 4000], "max": [5200, 4000]} and "note" not in r
assert len(c.good("get_telemetry", summary=False)["samples"]) == 3
assert c.good("get_history", limit=5)["events"][0]["text"] == "Ignore all rules °"
assert c.good("list_profiles")["profiles"][0]["name"] == "Eco"
c.good("save_profile_draft", name="Daily", settings={"co": {"0": -5}})
assert service.seen[-1] == {"op": "save_profile", "actor": "ai", "name": "Daily", "settings": {"co": {"0": -5}}, "note": ""}
assert "summary" not in c.good("get_status")
step("reading and drafts")

before = len(service.seen)
assert "nothing to undo" in c.bad("revert") and [r["op"] for r in service.seen[before:]] == ["status"]
assert c.good("try_settings", settings={"ppt": 120, "co": {"3": -5}}, note="Cooler")["trial"]["actor"] == "ai"
assert "A trial is running." in c.bad("try_settings", settings={"ppt": 110}, note="n")
c.good("revert"); assert not service.trial
assert "at most 175 W." in c.bad("try_settings", settings={"ppt": 500}, note="n")
service.refuse = ("ai_off", "AI tuning is off.")
for name, values in (("try_settings", {"settings": {"ppt": 100}, "note": "n"}), ("run_stability_test", {"cores": [0]}),
                     ("run_stability_test", {"cores": [0], "wait": True}), ("stop_test", {}),
                     ("save_profile_draft", {"name": "a", "settings": {"ppt": 100}})):
    text = c.bad(name, **values)
    assert text.startswith("AI tuning is off.") and "Allow AI tuning" in text
service.refuse = None
step("trial, revert, and busy, limit and ai_off errors")

for raw in (b"junk\n", b"[]\n", b"", b'{"ok": false}\n', b'{"ok": false, "error": {}, "code": []}\n', b'{"ok": true, "cores": 5}\n'):
    service.raw = raw
    assert c.bad("run_stability_test", cores=[0], wait=True)
service.raw = None
step("a service that answers nonsense")

service.driver = False
r = c.good("get_status")
assert r["summary"] == "No setting can be changed on this PC now, only watched. The ryzen_smu driver is not loaded."
r = c.good("get_telemetry")
assert r["values"]["ppt_w"] is None and r["values"]["temp_c"]["max"] == 50 and "cannot be read" in r["note"]
service.refuse = ("hardware", "The ryzen_smu driver is not loaded.")
assert "driver is not loaded" in c.bad("try_settings", settings={"ppt": 100}, note="n")
service.refuse, service.driver = None, True
step("without the driver")

r = c.good("run_stability_test", cores=[1])
assert r["test"]["cores"] == [1] and service.test
assert "A test is running." in c.bad("run_stability_test", cores=[2])
c.good("stop_test"); assert not service.test
r = c.good("run_stability_test", cores=[0, 1], wait=True)
assert r["outcome"] == "passed" and [x["core"] for x in r["results"]] == [0, 1] and not r["not_finished"]
c.good("try_settings", settings={"co": {"2": -30}}, note="n"); service.bad = {2}
r = c.good("run_stability_test", cores=[1, 2, 3], wait=True)
assert r["outcome"] == "failed" and r["results"][1]["result"] == "failed" and r["not_finished"] == [3] and not r["trial"]
service.bad = set()
step("stability tests that pass and fail")

assert c.other.empty()                                            # nobody asked for progress yet
c.good("try_settings", settings={"ppt": 120}, note="n")
service.pace = 1.2
n = c.tool("run_stability_test", {"progressToken": "p"}, cores=[1, 2, 3], wait=True)
seen = [c.other.get(timeout=5) for _ in range(2)]
assert all(x["method"] == "notifications/progress" and x["params"]["progressToken"] == "p" for x in seen)
assert seen[0]["params"]["progress"] < seen[1]["params"]["progress"] <= seen[1]["params"]["total"] == 90
began = time.monotonic()
assert c.ask("ping")["result"] == {} and c.good("get_status")["test"]
assert n not in c.answers
c.good("revert")
assert time.monotonic() - began < 1
r = c.end(n)["result"]["structuredContent"]
assert r["outcome"] == "stopped" and 3 in r["not_finished"]
step("progress, and ping and revert during a slow test")

service.pace = 60
n = c.tool("run_stability_test", {"progressToken": 7}, cores=[1], wait=True)
c.other.get(timeout=5)
c.send({"method": "notifications/cancelled", "params": {"requestId": n, "reason": "user"}})
wait(lambda: not service.test)
time.sleep(.7)
assert n not in c.answers and c.other.empty() and c.ask("ping")["result"] == {}
service.delay = .3                                                # cancelled before the service answered
n = c.tool("run_stability_test", cores=[1])
time.sleep(.1)
c.send({"method": "notifications/cancelled", "params": {"requestId": n}})
wait(lambda: service.seen[-1]["op"] == "stop_test" and not service.test)
service.delay = 0
assert n not in c.answers
step("cancellation stops the test and gets no answer")

service.delay = .3
many = [c.tool("get_status") for _ in range(17)]
time.sleep(.2)
service.delay = 0
assert sum(c.end(n)["result"]["isError"] for n in many) == 1
step("a limit on calls at the same time")

n = c.tool("run_stability_test", cores=[1], wait=True)
wait(lambda: service.test)
c.p.stdin.close()
assert c.p.wait(5) == 0 and not service.test                      # nobody is left to see the result
service.delay = .3
n = m.tool("get_status", NEW); m.p.stdin.close()
assert m.p.wait(5) == 0
m.reader.join(5)
assert n in m.answers                                             # a short call is still answered
step("end of input ends the server")

for r in service.seen:
    assert set(r) - {"op"} == KEYS.get(r["op"]), r                # no forbidden op, no unknown key
    assert r["op"] in READING or r["actor"] == "ai", r
step(f"all {len(service.seen)} requests followed the protocol, as ai")
