# Pending updates, and whether what runs still matches what is installed. Installs nothing and changes no package list.
report = Report()
section = report.section("Pending updates", "Package", "Installed", "*Available", "Source", empty="Everything is up to date.")
state = report.section("This system", "What", "*State")
security = pending = 0
source = checked = None
stale = ""


def add(name, old, new, where, urgent=False):
    global security, pending
    pending += 1
    security += urgent
    if len(section["rows"]) < 400:
        section.row(WARN if urgent else NONE, name, old, new, where + (" (security)" if urgent else ""))


def mtime(*patterns):
    times = [os.path.getmtime(f) for p in patterns for f in glob.glob(p) if os.path.exists(f)]
    return max(times) if times else None


os_release = dict(line.split("=", 1) for line in read("/etc/os-release").splitlines() if "=" in line)
if shutil.which("pacman"):
    source = "pacman"
    out, code = run("checkupdates", "--nocolor", timeout=60)
    if code not in (0, 2):  # It is part of pacman-contrib. Without it, only the lists of the last "pacman -Sy" are known.
        out, code = run("pacman", "-Qu", "--color", "never")
        checked = mtime("/var/lib/pacman/sync/*.db")
        stale = "The current package lists could not be fetched" + ("" if shutil.which("checkupdates") else ", because pacman-contrib is not installed") + "."
    for line in (out or "").splitlines():
        m = re.match(r"(\S+) (\S+) -> (\S+)( \[ignored\])?", line)
        if m and not m[4]:
            add(m[1], m[2], m[3], "pacman")
elif shutil.which("apt-get"):
    source = "apt"
    out, _ = run("apt-get", "-s", "-o", "Debug::NoLocking=1", "dist-upgrade", timeout=40)
    checked = mtime("/var/lib/apt/periodic/update-success-stamp", "/var/lib/apt/lists/*Release", "/var/lib/apt/lists/*Packages*", "/var/cache/apt/pkgcache.bin")
    for line in (out or "").splitlines():
        m = re.match(r"Inst (\S+) (?:\[(\S+)\] )?\((\S+) (.*?)(?: \[\S+\])?\)", line)
        if m:
            add(m[1], m[2] or "new", m[3], "apt", "security" in m[4].lower())
elif shutil.which("dnf"):
    source = "dnf"
    out, code = run("dnf", "-q", "check-update", timeout=80)
    urgent, _ = run("dnf", "-q", "updateinfo", "list", "--security", timeout=60)
    if code not in (0, 100):
        stale = "The current package lists could not be fetched."
    installed = {}
    lines = [m for m in (re.match(r"(\S+)\.(\S+)\s+(\S+)\s+(\S+)\s*$", line) for line in (out or "").split("Obsoleting")[0].splitlines()) if m]
    if lines:
        have, _ = run("rpm", "-q", "--qf", "%{NAME} %{VERSION}-%{RELEASE}\n", *{m[1] for m in lines})
        installed = dict(line.split()[:2] for line in (have or "").splitlines() if len(line.split()) == 2)
    for m in lines:
        version = m[3].split(":")[-1]
        add(m[1], installed.get(m[1], "–"), version, m[4], f"{m[1]}-{version}" in (urgent or "") or f"{m[1]}-{m[3]}" in (urgent or ""))
elif shutil.which("zypper"):
    source = "zypper"
    out, _ = run("zypper", "-q", "--no-refresh", "list-updates", timeout=60)
    checked = mtime("/var/cache/zypp/raw/*/repodata/repomd.xml", "/var/cache/zypp/solv/*/solv")
    for line in (out or "").splitlines():
        cells = [c.strip() for c in line.split("|")]
        if len(cells) >= 5 and cells[0] == "v":
            add(cells[2], cells[3], cells[4], cells[1])
    out, _ = run("zypper", "-q", "--no-refresh", "list-patches", "--category", "security", timeout=60)
    fixes = sum(1 for line in (out or "").splitlines() if "| needed" in line)
    if fixes:
        security += fixes
        state.row(WARN, "Security patches", f"{fixes} are needed")
if shutil.which("flatpak"):
    out, code = run("flatpak", "remote-ls", "--updates", "--columns=application,version,origin", timeout=40)
    for line in (out or "").splitlines() if not code else []:
        cells = line.split("\t") + ["", ""]
        if cells[0].strip():
            add(cells[0], "–", cells[1] or "new build", "Flatpak")

if security:
    report.find(BAD, many(security, "security update") + " pending")
elif pending:
    report.find(WARN, many(pending, "update") + " pending")
section["rows"].sort(key=lambda r: (-RANK[r["status"]], r["cells"][0]))
for r in section["rows"]:
    if "(security)" in r["cells"][3]:
        r["status"] = BAD

# What runs against what is installed
kernel = os.uname().release
why = ""
if os.path.exists("/run/reboot-required") or os.path.exists("/var/run/reboot-required"):
    why = "The system asks for a restart" + (": " + ", ".join(sorted(set(read("/run/reboot-required.pkgs").split()))[:8]) if read("/run/reboot-required.pkgs") else "")
elif not os.path.isdir("/usr/lib/modules/" + kernel) and not os.path.isdir("/lib/modules/" + kernel) and os.path.isdir("/usr/lib/modules") and os.listdir("/usr/lib/modules"):
    why = f"Kernel {kernel} runs, but its files were replaced by an update. Devices plugged in now may not work until a restart"
elif shutil.which("needs-restarting") or source == "dnf":
    out, code = run("needs-restarting", "-r") if shutil.which("needs-restarting") else run("dnf", "-q", "needs-restarting", "-r", timeout=40)
    if code == 1 and out and "eboot" in out:
        why = "Core parts were updated since the start"
if why:
    report.find(WARN, "Restart needed")
state.row(WARN if why else GOOD, "Restart", why or "Not needed")
state.row(NONE, "Kernel", kernel)
loaded = re.search(r"\s(\d+\.\d+(?:\.\d+)?)\s", read("/proc/driver/nvidia/version").split("\n")[0])
if loaded:
    library = [m[1] for f in glob.glob("/usr/lib*/libnvidia-ml.so.*") + glob.glob("/usr/lib/*/libnvidia-ml.so.*") for m in [re.search(r"\.so\.(\d+\.\d+(?:\.\d+)?)$", f)] if m]
    fits = not library or loaded[1] in library
    if not fits:
        report.find(BAD, "The NVIDIA driver does not match its libraries until a restart")
    state.row(GOOD if fits else BAD, "NVIDIA driver", loaded[1] if fits else f"{loaded[1]} is loaded, but {library[0]} is installed. Programs that use the GPU fail until a restart")
last = None
if source == "pacman":
    for line in read("/var/log/pacman.log").splitlines()[::-1]:
        if "starting full system upgrade" in line:
            m = re.match(r"\[(\d{4}-\d\d-\d\d)[T ](\d\d:\d\d)", line)
            last = time.mktime(time.strptime(f"{m[1]} {m[2]}", "%Y-%m-%d %H:%M")) if m else None
            break
elif source == "apt":
    last = mtime("/var/log/apt/history.log")
elif source in ("dnf", "zypper"):
    last = mtime("/usr/lib/sysimage/rpm/rpmdb.sqlite", "/var/lib/rpm/rpmdb.sqlite", "/var/lib/rpm/Packages")
if last:
    old = time.time() - last > 60 * 86400
    if old:
        report.find(WARN, f"Last updated {ago(time.time() - last)} ago")
    state.row(WARN if old else GOOD, "Last package change", ago(time.time() - last) + " ago")
if checked:
    old = time.time() - checked > 7 * 86400
    if old:
        report.find(WARN, "The package lists are old")
    state.row(WARN if old else NONE, "Package lists", f"From {ago(time.time() - checked)} ago" + (", so newer updates may be missing" if old else ""))
if stale:
    state.row(NONE, "Check", stale)
if os_release.get("PRETTY_NAME"):
    state.row(NONE, "System", os_release["PRETTY_NAME"].strip('"'))
if not source:
    section["empty"] = "This package manager is not known here."
report.metric("Pending", pending)
if source in ("apt", "dnf", "zypper"):
    report.metric("Security", security, status=BAD if security else GOOD)
if source:
    report.find(GOOD)
report.send("Up to date")
