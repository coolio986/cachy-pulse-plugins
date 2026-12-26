# Model servers on this PC, found by their usual ports, and those the user listed. Asks for their state only,
# so it never starts a model or uses tokens.
import urllib.error, urllib.request

USUAL = {11434: "Ollama", 8000: "vLLM", 8080: "llama.cpp", 1234: "LM Studio", 4000: "LiteLLM", 30000: "SGLang"}
report = Report()
servers = report.section("Servers", "Server", "Software", "*Model", "State", ">Running", ">Waiting", ">Answers in", note="Choose a server for details.",
                         empty="No model server was found on this PC. Servers on other PCs can be added with the button AI servers in the tab This PC.")


class Stay(urllib.request.HTTPRedirectHandler):  # A redirect could carry the key to somewhere else.
    def redirect_request(self, *_):
        return None


opener = urllib.request.build_opener(Stay, urllib.request.ProxyHandler({}))


def get(base, path, key="", timeout=4):
    """Status and body. Status 0 when nothing answers."""
    request = urllib.request.Request(base + path, headers={"Authorization": "Bearer " + key} if key else {})
    try:
        with opener.open(request, timeout=timeout) as r:
            return r.status, r.read(4 << 20).decode(errors="replace")
    except urllib.error.HTTPError as e:
        return e.code, ""
    except (OSError, ValueError, EOFError) as e:
        get.error = str(getattr(e, "reason", e))
        return 0, ""
    except Exception as e:  # Whatever listens there does not speak HTTP.
        get.error = type(e).__name__
        return 0, ""


def parse(text):
    try:
        v = json.loads(text)
        return v if isinstance(v, dict) else {}
    except ValueError:
        return {}


def prometheus(text):
    sums = {}
    for line in text.splitlines():
        m = re.match(r"([a-zA-Z_:][\w:]*)(?:\{.*\})? ([-+.\deE]+)$", line)
        if m:
            sums[m[1]] = sums.get(m[1], 0) + float(m[2])
    return sums


def ask(server):
    name, base, key, wanted = server
    began = time.monotonic()
    s = {"name": name, "base": base, "wanted": wanted, "software": "", "models": [], "facts": [], "level": GOOD, "state": "Idle", "running": None, "waiting": None, "made": None, "read": None, "cache": None}
    code, body = get(base, "/v1/models", key)
    s["time"] = time.monotonic() - began
    if not code:
        return {**s, "level": BAD, "state": "Does not answer", "facts": [get.error], "down": True}
    s["models"] = [str(m.get("id")) for m in parse(body).get("data") or [] if isinstance(m, dict)][:200]
    longest = [m["max_model_len"] for m in parse(body).get("data") or [] if isinstance(m, dict) and m.get("max_model_len")]
    if longest:
        s["facts"].append(f"Context: {longest[0]:,} tokens")
    if code in (401, 403):
        s.update(level=WARN, state="Needs an API key")
    _, version = get(base, "/api/version")
    if parse(version).get("version"):
        s["software"] = "Ollama " + str(parse(version)["version"])
        loaded = parse(get(base, "/api/ps")[1]).get("models") or []
        s["facts"].append("Installed: " + (", ".join(s["models"]) or "no models"))
        s["models"] = [m.get("name", "?") for m in loaded]
        s["state"] = "Loaded" if loaded else "No model loaded"
        for m in loaded:
            whole, gpu = m.get("size", 0), m.get("size_vram", 0)
            s["facts"].append(f"{m.get('name')}: {size(whole)}, {100 * gpu / whole if whole else 0:.0f} % of it in GPU memory")
            if whole and gpu < 0.9 * whole:
                s.update(level=WARN, state="Partly on the CPU, so slow")
        return s
    status, text = get(base, "/metrics", key)
    if status in (307, 308):
        status, text = get(base, "/metrics/", key)
    m = prometheus(text) if status == 200 else {}
    if any(k.startswith("vllm:") for k in m):
        s["software"] = ("vLLM " + str(parse(get(base, "/version")[1]).get("version", ""))).strip()
        s.update(running=m.get("vllm:num_requests_running"), waiting=m.get("vllm:num_requests_waiting"), made=m.get("vllm:generation_tokens_total"), read=m.get("vllm:prompt_tokens_total"),
                 cache=m.get("vllm:kv_cache_usage_perc", m.get("vllm:gpu_cache_usage_perc")))
        n = m.get("vllm:time_to_first_token_seconds_count")
        if n:
            s["facts"].append(f"First token after {m['vllm:time_to_first_token_seconds_sum'] / n:.2f} s on average, over {n:.0f} requests since its start")
        drafts, taken = m.get("vllm:spec_decode_num_draft_tokens_total"), m.get("vllm:spec_decode_num_accepted_tokens_total")
        if drafts:
            s["facts"].append(f"Speculative decoding: {100 * taken / drafts:.0f} % of the drafted tokens were accepted")
    elif any(k.startswith("sglang:") for k in m):
        s.update(software="SGLang", running=m.get("sglang:num_running_reqs"), waiting=m.get("sglang:num_queue_reqs"), made=m.get("sglang:generation_tokens_total"), read=m.get("sglang:prompt_tokens_total"))
    elif any(k.startswith("llamacpp:") for k in m):
        s.update(software="llama.cpp", running=m.get("llamacpp:requests_processing"), waiting=m.get("llamacpp:requests_deferred"), made=m.get("llamacpp:tokens_predicted_total"), read=m.get("llamacpp:prompt_tokens_total"))
    elif "alive" in get(base, "/health/liveliness")[1]:
        s["software"] = "LiteLLM"
        if s["level"] == GOOD:
            s["state"] = "Ready"
    else:
        health, text = get(base, "/health")
        props = parse(get(base, "/props")[1])
        if "default_generation_settings" in props or "build_info" in props:
            s["software"] = "llama.cpp"
            s["facts"].append("Start it with --metrics to see its load.")
        if health == 503:
            s.update(level=WARN, state="Loading its model")
        elif s["level"] == GOOD:
            s["state"] = "Ready"
        if not s["software"]:
            s["software"] = USUAL.get(int(base.rsplit(":", 1)[1])) if s["models"] and wanted is False and base.rsplit(":", 1)[1].isdigit() else ""
            s["other"] = not s["models"] and code not in (401, 403)
    if s["cache"] is not None:
        s["facts"].append(f"Context memory in use: {100 * s['cache']:.0f} %")
    if s["running"]:
        s["state"] = "Working"
    if s["waiting"]:
        s["state"] = "Working, with a queue"
        if s["waiting"] >= 5 and s["level"] == GOOD:
            s["level"] = WARN
    return s


def listening():
    ports = set()
    for path in ("/proc/net/tcp", "/proc/net/tcp6"):
        for line in read(path).splitlines()[1:]:
            cells = line.split()
            if cells[3] == "0A":
                ports.add(int(cells[1].rsplit(":", 1)[1], 16))
    return ports


wanted = []
folder = os.environ.get("CACHY_PULSE_CONFIG") or os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"), "cachy-pulse/plugins")
for entry in parse(read(folder + "/ai.json")).get("servers") or []:
    address = str(entry.get("Address", "")).strip().rstrip("/").removesuffix("/v1")
    if address and "://" not in address:
        address = "http://" + address
    if re.match(r"https?://[^\s/]+", address):
        wanted.append((entry.get("Name") or address.split("://")[1], address, entry.get("API key", ""), True))
known = {a.replace("localhost", "127.0.0.1") for _, a, _, _ in wanted}
here = [(f"Port {p}", f"http://127.0.0.1:{p}", "", False) for p in sorted(USUAL.keys() & listening()) if f"http://127.0.0.1:{p}" not in known]
with concurrent.futures.ThreadPoolExecutor(12) as pool:
    answers = [s for s in pool.map(ask, (wanted + here)[:40]) if s["wanted"] or not (s.get("down") or s.get("other"))]
for s in answers:
    if not s["wanted"]:
        s["name"] = "This PC, " + s["name"].lower()
    if s["level"] in (WARN, BAD):
        report.find(s["level"], f"{s['name']}: {s['state'][0].lower() + s['state'][1:]}")
    count = lambda v: "–" if v is None else f"{v:.0f}"
    servers.row(s["level"], s["name"], s["software"] or "–", (s["models"][0] + (f" and {len(s['models']) - 1} more" if len(s["models"]) > 1 else "")) if s["models"] else "–", s["state"], count(s["running"]), count(s["waiting"]),
                "–" if s.get("down") else f"{1000 * s['time']:.0f} ms", detail="\n".join([s["base"], *s["facts"]] + (["Models: " + ", ".join(s["models"])] if len(s["models"]) > 1 else [])))
servers.sort()


def total(key):
    found = [s[key] for s in answers if s[key] is not None]
    return sum(found) if found else None


if total("made") is not None:
    # The set of servers is part of the counter: when one drops out, the sum falls and the window starts afresh.
    report.metric("Writing", total("made"), "tokens/s", counter=True)
    report.metric("Reading", total("read"), "tokens/s", counter=True)
if total("running") is not None:
    report.metric("Requests", total("running") + (total("waiting") or 0))

gpus = report.section("GPU memory on this PC", "*GPU", ">Used", ">Total", ">Busy", ">Temperature")
if shutil.which("nvidia-smi"):
    out, code = run("nvidia-smi", "--query-gpu=name,memory.used,memory.total,utilization.gpu,temperature.gpu", "--format=csv,noheader,nounits")
    for line in (out or "").splitlines() if not code else []:
        c = [x.strip() for x in line.split(",")]
        if len(c) == 5 and c[2].replace(".", "").isdigit():
            gpus.row(GOOD, c[0], size(float(c[1]) * 1048576), size(float(c[2]) * 1048576), c[3] + " %", c[4] + " °C")
for path in glob.glob("/sys/class/drm/card*/device/mem_info_vram_total"):
    base, whole = os.path.dirname(path), int(read(path, "0") or 0)
    if whole >= 2 << 30:
        gpus.row(GOOD, read(base + "/product_name") or "AMD " + base.split("/")[-2], size(int(read(base + "/mem_info_vram_used", "0"))), size(whole), read(base + "/gpu_busy_percent", "–") + " %", "–")
if not gpus["rows"]:
    report.sections.remove(gpus)
up = sum(not s.get("down") for s in answers)
if up:
    report.find(GOOD)
report.send(f"{up} of {many(len(answers), 'server')} up" if answers else "No model servers found")
