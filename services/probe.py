# Failed services, crashes, unclean shutdowns and errors in the log, as far as this user may read them.
DAY = 86400
now = time.time()
report = Report()


def units(*scope):
    out, code = run("systemctl", *scope, "show", "*.service", "--no-pager", "-p", "Id,Description,PartOf,After,Requisite,ActiveState,SubState,Result,NRestarts,ExecMainStatus,StateChangeTimestamp,MainPID")
    for block in (out or "").split("\n\n") if not code else []:
        unit = dict(line.split("=", 1) for line in block.strip().splitlines() if "=" in line)
        if unit.get("Id") and unit.get("ActiveState") in ("active", "activating", "deactivating", "reloading", "failed"):
            yield unit


def since(unit):
    try:  # Such as "Fri 2026-12-25 17:44:42 CST"
        return now - time.mktime(time.strptime(" ".join(unit["StateChangeTimestamp"].split()[1:3]), "%Y-%m-%d %H:%M:%S"))
    except (KeyError, ValueError):
        return None


def log(*args, fields="MESSAGE,SYSLOG_IDENTIFIER,_COMM,PRIORITY,_SYSTEMD_UNIT"):
    out, code = run("journalctl", "-o", "json", "--no-pager", "-n", "4000", "--output-fields=" + fields, *args)
    for line in (out or "").splitlines():
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        message = entry.get("MESSAGE")
        entry["MESSAGE"] = bytes(message).decode(errors="replace") if isinstance(message, list) else message or ""
        entry["at"] = int(entry.get("__REALTIME_TIMESTAMP", 0)) / 1e6
        yield entry


problems = report.section("Needs attention", "Service", "*What", "State", ">Since", empty="No service has failed.")
running = report.section("Running services", "Service", "*What", "State", ">Restarts", ">Since")
active = failed = 0
system = "/run/systemd/system"
# Without a desktop session, such as on a server, the parts of a desktop cannot start. Something that asks for them does not make that a fault.
desktop = run("systemctl", "--user", "is-active", "graphical-session.target")[1] == 0
idle = set()
if not os.path.isdir(system):
    problems["empty"] = "This PC does not use systemd."
for scope, where in ((("--system",), ""), (("--user",), " (user)")):
    for u in units(*scope):
        name, age = re.sub(r"\\x([0-9a-f]{2})", lambda m: chr(int(m[1], 16)), u["Id"].removesuffix(".service")) + where, since(u)
        if where and u["Id"].startswith("app-") and u["ActiveState"] == "active":
            continue  # A program that the desktop started, not a service
        restarts, when = int(u.get("NRestarts") or 0), "–" if age is None else ago(age)
        if where and not desktop and u["ActiveState"] != "active" and "graphical-session.target" in " ".join(u.get(k, "") for k in ("PartOf", "After", "Requisite")).split():
            idle.add(u.get("Description") or u["Id"])
            running.row(NONE, name, u["Description"], "Needs a desktop session", "–", when, detail="It belongs to a desktop, and nobody is logged in to one here. This is normal on a PC that is used over the network.")
            continue
        if u["ActiveState"] == "failed":
            failed += 1
            report.find(BAD, f"{name} has failed")
            tail, _ = run("journalctl", *scope, "-u", u["Id"], "-n", "8", "-o", "short", "--no-pager")
            why = {"exit-code": f"Ended with code {u.get('ExecMainStatus')}", "oom-kill": "Ran out of memory", "timeout": "Took too long", "signal": "Was killed",
                   "core-dump": "Crashed", "start-limit-hit": "Failed too often"}.get(u.get("Result"), u.get("Result", ""))
            problems.row(BAD, name, u["Description"], why, when, detail=(tail or "").strip() + f"\n\nMore:  systemctl {' '.join(s for s in scope if s == '--user')} status {u['Id']}".replace("  status", " status"))
        elif u["SubState"] == "auto-restart" or (u["ActiveState"] == "activating" and age and age > 300):
            report.find(BAD if restarts >= 5 else WARN, f"{name} does not start properly")
            problems.row(BAD if restarts >= 5 else WARN, name, u["Description"], f"Starting again and again ({restarts} times)" if restarts else "Still starting", when)
        elif u["SubState"] == "running":
            active += 1
            shaky = restarts > 0 and age is not None and age < DAY
            if shaky:
                report.find(WARN, f"{name} restarted by itself")
            running.row(WARN if shaky else GOOD, name, u["Description"], "Running", restarts or "–", when)
running["rows"].sort(key=lambda r: (-RANK[r["status"]], r["cells"][0].lower()))

# Messages that differ only in numbers count as one.
groups = {}
for e in log("--since", "-7d", "-p", "3"):
    who = e.get("SYSLOG_IDENTIFIER") or e.get("_COMM") or "?"
    if who == "systemd-coredump":
        continue
    first = e["MESSAGE"].strip().split("\n")[0]
    if who == "systemd" and any(d in first for d in idle):
        continue
    g = groups.setdefault((who, re.sub(r"0x[0-9a-f]+|[0-9a-f]{8,}|\d+", "#", first)), {"n": 0, "at": 0, "first": e["at"], "bad": False, "last": ""})
    g["n"] += now - e["at"] < DAY
    # Many programs call harmless things critical. The kernel does not, nor does anyone call them an emergency.
    level = int(e.get("PRIORITY", 3))
    g["bad"] |= now - e["at"] < DAY and (level == 0 or (level <= 2 and who == "kernel"))
    if e["at"] >= g["at"]:
        g["at"], g["last"] = e["at"], e["MESSAGE"].strip()
errors = report.section("Errors in the log, last 24 hours", "Program", "*Message", ">Times", ">Last",
                        note="Yellow: a new kind of error within the last hour. Red: the kernel calls it critical. Without a light: older, or it has kept coming back for days and is probably harmless.", empty="No errors.")
hour = 0
for (who, _), g in sorted(((k, g) for k, g in groups.items() if g["n"]), key=lambda x: (not x[1]["bad"], -x[1]["at"]))[:60]:
    age = now - g["at"]
    level = BAD if g["bad"] else WARN if age < 3600 and now - g["first"] < DAY else NONE
    hour += level == WARN
    if level != NONE:
        report.find(level, f"{who}: {g['last'].splitlines()[0][:120] if g['last'] else 'error'}")
    errors.row(level, who, g["last"].split("\n")[0][:280], g["n"], ago(age), detail=g["last"])

crashes = {}
for e in log("--since", "-7d", "MESSAGE_ID=fc2e22bc6ee647b6b90729ab34a250b1", fields="MESSAGE,COREDUMP_COMM,COREDUMP_EXE,COREDUMP_SIGNAL_NAME"):
    c = crashes.setdefault(e.get("COREDUMP_EXE") or e.get("COREDUMP_COMM") or "?", [0, 0, ""])
    c[0] += 1
    if e["at"] > c[1]:
        c[1], c[2] = e["at"], e.get("COREDUMP_SIGNAL_NAME", "")
section = report.section("Crashes and restarts, last 7 days", "What", "*Where", "Why", ">Times", ">Last", empty="None.")
for exe, (n, at, why) in sorted(crashes.items(), key=lambda x: -x[1][1])[:40]:
    fresh = now - at < DAY
    if fresh:
        report.find(WARN, f"{os.path.basename(exe)} crashed")
    section.row(WARN if fresh else NONE, os.path.basename(exe), exe, why or "Crashed", n, ago(now - at), detail=f"More:  coredumpctl info {exe}")

out, code = run("journalctl", "--list-boots", "-o", "json", "--no-pager")
try:
    boots = json.loads(out) if not code else []
except ValueError:
    boots = []
for boot in boots[:-1][-10:]:
    ended = boot["last_entry"] / 1e6
    if now - ended > 7 * DAY:
        continue
    tail, code = run("journalctl", "-b", boot["boot_id"], "-n", "200", "-o", "cat", "--no-pager")
    if code or not tail or re.search(r"Journal stopped|Reached target .*(Power.?Off|Reboot|Halt|Shutdown|Shut Down)|System is (powering off|rebooting|halting)|Unmounted /|Deactivated swap", tail):
        continue
    fresh = now - ended < DAY
    if fresh:
        report.find(WARN, "The PC went down without shutting down")
    section.row(WARN if fresh else NONE, "Unclean end", "The log stops without a shutdown: power loss, a freeze or the reset button", "", 1, ago(now - ended), detail="The last lines before:\n" + "\n".join(tail.strip().splitlines()[-8:]))

run("journalctl", "-n", "1", "-q", "--system")
_, code = run("journalctl", "-n", "1", "--system", "-o", "cat")
if "not seeing messages from other users" in run.error or "insufficient permissions" in run.error:
    errors["note"] = "Only this user's own messages can be read. To see all, add the user to the group systemd-journal on that PC."
    errors["empty"] = "No errors in this user's own messages. To see all, add the user to the group systemd-journal on that PC."
report.metric("Running", active)
report.metric("Failed", failed, status=BAD if failed else GOOD)
report.metric("New errors, last hour", hour, status=WARN if hour else GOOD)
report.metric("Crashes, 24 h", sum(1 for c in crashes.values() if now - c[1] < DAY))
if active or failed:
    report.find(GOOD)
report.send(f"{many(active, 'service')} running, none failed" if active else "No services found")
