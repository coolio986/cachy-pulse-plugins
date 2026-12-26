# Containers of Docker, asked over its socket, and of Podman, asked through its program. Only reads.
import http.client, socket

report = Report()
section = report.section("Containers", "Container", "*Image", "State", ">CPU", ">Memory", ">Restarts", ">Since", note="Choose a container for details.", empty="There are no containers.")


class Docker(http.client.HTTPConnection):
    def __init__(self, path):
        super().__init__("docker", timeout=15)
        self.path = path

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.settimeout(self.timeout)
        for attempt in range(100):
            try:
                return self.sock.connect(self.path)
            except BlockingIOError:  # Its queue is full for a moment.
                time.sleep(0.05)
        raise OSError("too busy")


def docker(path, what):
    c = Docker(path)
    try:
        c.request("GET", what)
        r = c.getresponse()
        body = r.read()
        return json.loads(body) if r.status == 200 else None
    finally:
        c.close()


def usage(path, i):
    try:
        s = docker(path, f"/containers/{i}/stats?stream=false&one-shot=true")
        memory = s["memory_stats"]
        cache = memory.get("stats", {}).get("inactive_file", memory.get("stats", {}).get("total_inactive_file", 0))
        return time.monotonic(), s["cpu_stats"]["cpu_usage"]["total_usage"], max(0, memory["usage"] - cache), memory.get("limit", 0)
    except (OSError, ValueError, KeyError, TypeError, http.client.HTTPException):
        return None


def when(text):
    try:
        return time.time() - (time.mktime(time.strptime(text[:19], "%Y-%m-%dT%H:%M:%S")) - time.timezone)
    except (ValueError, TypeError):
        return None


def show(info, cpu, memory, limit, engine):
    state = info["State"]
    health = (state.get("Health") or state.get("Healthcheck") or {})
    name, what, code = info["Name"].lstrip("/"), state.get("Status", ""), state.get("ExitCode", 0)
    restarts, policy = info.get("RestartCount", 0), (info.get("HostConfig", {}).get("RestartPolicy") or {}).get("Name") or "no"
    level, said, detail = GOOD, "Running", []
    healthy = health.get("Status") or "none"
    if state.get("OOMKilled"):
        level, said = BAD, "Ran out of memory"
    elif what == "restarting":
        level, said = BAD, "Starting again and again"
    elif what == "paused":
        level, said = WARN, "Paused"
    elif what == "running":
        if healthy == "unhealthy":
            level, said = BAD, "Unhealthy"
            for entry in (health.get("Log") or [])[-1:]:
                detail.append("Its health check says: " + str(entry.get("Output", "")).strip()[:1000])
        elif healthy == "starting":
            level, said = WARN, "Health check pending"
        elif healthy == "healthy":
            said = "Healthy"
        if limit and memory and memory > 0.9 * limit and level == GOOD:
            level, said = WARN, "Close to its memory limit"
    elif what == "dead":
        level, said = BAD, "Dead"
    elif code in (0, 130, 137, 143) or what in ("created", "configured"):  # Ended by itself or by "docker stop"
        level, said = NONE, "Never started" if what in ("created", "configured") else "Stopped"
    else:
        level, said = BAD if policy not in ("no", "") else WARN, f"Failed with code {code}"
    age = when(state.get("StartedAt") if what == "running" else state.get("FinishedAt"))
    if what != "running" and level in (WARN, BAD) and age is not None and 7 * 86400 < age < 3e9:
        level = NONE  # Old news. Whoever left it like this for a week knows.
    if what == "running" and restarts and age is not None and age < 3600 and level == GOOD:
        level, said = WARN, "Restarted by itself"
    if level in (WARN, BAD):
        report.find(level, f"{name}: {said[0].lower() + said[1:]}")
    ports = sorted({f"{b.get('HostIp') or '0.0.0.0'}:{b['HostPort']} to {port}" for port, bound in ((info.get("NetworkSettings") or {}).get("Ports") or {}).items() for b in bound or []})
    detail += [f"Engine: {engine}", f"Restart policy: {policy}"] + (["Ports: " + ", ".join(ports)] if ports else []) + ([f"Memory limit: {size(limit)}"] if limit else [])
    image = info.get("ImageName") or info.get("Config", {}).get("Image") or info.get("Image", "")
    section.row(level, name, image, said, "–" if cpu is None else f"{cpu:.1f} %", "–" if memory is None else size(memory), restarts or "–", "–" if age is None or age > 3e9 else ago(age), detail="\n".join(detail))
    return what == "running", cpu or 0, memory or 0


found, notes, shown = [], [], []
path = os.environ.get("DOCKER_HOST", "unix:///var/run/docker.sock").removeprefix("unix://")
if os.path.exists(path):
    try:
        ids = [c["Id"] for c in docker(path, "/containers/json?all=true") or []][:200]
        found.append("Docker")
        with concurrent.futures.ThreadPoolExecutor(16) as pool:
            infos = [i for i in pool.map(lambda i: docker(path, f"/containers/{i}/json"), ids) if i]
            live = [i["Id"] for i in infos if i["State"].get("Status") == "running"]
            first = dict(zip(live, pool.map(lambda i: usage(path, i), live)))
            time.sleep(1 if live else 0)
            second = dict(zip(live, pool.map(lambda i: usage(path, i), live)))
        whole = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
        for info in infos:
            a, b = first.get(info["Id"]), second.get(info["Id"])
            cpu = 100 * (b[1] - a[1]) / 1e9 / (b[0] - a[0]) if a and b and b[0] > a[0] else None
            shown.append(show(info, cpu, b[2] if b else None, b[3] if b and b[3] < 0.95 * whole else 0, "Docker"))
    except PermissionError:
        notes.append("This user may not ask Docker. Members of the group docker may, but that group has the powers of an administrator, so think before you add someone.")
    except (OSError, ValueError, http.client.HTTPException) as e:
        notes.append(f"Docker does not answer: {e}")
        report.find(BAD, "Docker does not answer")
if shutil.which("podman"):
    out, code = run("podman", "ps", "-aq", "--no-trunc")
    ids = (out or "").split()[:200] if not code else []
    if not code and (ids or not found):
        found.append("Podman")
    if ids:
        out, _ = run("podman", "inspect", "--type", "container", *ids)
        stats, _ = run("podman", "stats", "--no-stream", "--format", "{{.ID}}|{{.CPUPerc}}|{{.MemUsage}}", timeout=30)
        used = {}
        for line in (stats or "").splitlines():
            i, cpu, memory = (line.split("|") + ["", ""])[:3]
            m = re.match(r"([\d.]+)\s*([kMGT]?)i?B", memory)
            used[i[:12]] = float(cpu.rstrip("%") or 0) if re.match(r"[\d.]+%", cpu) else None, float(m[1]) * 1000 ** " kMGT".index(m[2] or " ") if m else None
        try:
            for info in json.loads(out or "[]"):
                shown.append(show(info, *used.get(info["Id"][:12], (None, None)), 0, "Podman"))
        except ValueError:
            notes.append("Podman's answer could not be read.")
section["rows"].sort(key=lambda r: (-RANK[r["status"]], r["cells"][0]))
if not found:
    section["empty"] = notes[0] if notes else "Neither Docker nor Podman runs here."
elif notes:
    section["note"] = " ".join(notes)
live = sum(s[0] for s in shown)
if shown:
    report.metric("Running", live, max=len(shown))
    report.metric("CPU", round(sum(s[1] for s in shown), 1), "%")
    report.metric("Memory", sum(s[2] for s in shown), "B")
if live:
    report.find(GOOD)
report.send(f"{live} of {many(len(shown), 'container')} running" if shown else section["empty"])
