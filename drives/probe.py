import shlex

# Drive health from UDisks2, which needs no administrator rights, plus what Btrfs and software RAID count themselves.
def plain(v):
    """Values of busctl's JSON without their types"""
    if isinstance(v, dict):
        return plain(v["data"]) if set(v) == {"type", "data"} else {k: plain(x) for k, x in v.items()}
    return [plain(x) for x in v] if isinstance(v, list) else v


def busctl(*args):
    out, code = run("busctl", "--system", "--json=short", *args)
    try:
        return plain(json.loads(out)["data"][0]) if not code else None
    except (ValueError, KeyError, IndexError, TypeError):
        return None


U = "org.freedesktop.UDisks2"


def basic(report, section):
    """What the kernel itself tells any user, where UDisks2 does not run: temperature, errors, and whether the drive still answers."""
    watched = 0
    for path in sorted(glob.glob("/sys/block/*")):
        name = os.path.basename(path)
        if not os.path.exists(path + "/device") or re.match(r"(sr|fd|loop|zram|nbd)", name) or not int(read(path + "/size", "0") or 0):
            continue
        status, facts, trouble = GOOD, [], []
        sensors = [p for pattern in ("/device/hwmon*/temp1_input", "/device/hwmon/hwmon*/temp1_input", "/device/device/hwmon/hwmon*/temp1_input") for p in glob.glob(path + pattern)]
        temp = limit = None
        if sensors and read(sensors[0]).lstrip("-").isdigit():
            temp = round(int(read(sensors[0])) / 1000)
            limit = read(sensors[0].replace("_input", "_max"))
            limit = round(int(limit) / 1000) if limit.isdigit() and 40000 <= int(limit) <= 120000 else 75 if name.startswith("nvme") else 70
            if temp >= limit:
                status = WARN
                trouble.append(f"{temp} °C is above its limit of {limit} °C")
        state = read(path + "/device/state")
        if state in ("offline", "dead", "blocked", "transport-offline"):
            status = BAD
            trouble.append("The drive does not answer any more")
        facts += ["The kernel reports the temperature and whether the drive answers. Wear and age show where UDisks2 runs."]
        watched += 1
        model = " ".join(filter(None, (read(path + "/device/vendor").replace("ATA", ""), read(path + "/device/model")))).strip() or "Drive"
        report.find(status, f"{model}: {trouble[0]}" if trouble else "")
        section.row(status, model, name, size(int(read(path + "/size")) * 512), "–" if temp is None else f"{temp} °C", "–", "–", "–", detail="\n".join(trouble + facts))
    section.sort()
    basic.used = True
    return watched


def drives(report):
    section = report.section("Drives", "*Drive", "Device", ">Size", ">Temperature", ">Life used", ">Errors", ">Powered on",
                             note="Choose a drive for details.", empty="No drives with health data were found.")
    objects = busctl("call", U, "/org/freedesktop/UDisks2", "org.freedesktop.DBus.ObjectManager", "GetManagedObjects")
    if objects is None:
        return basic(report, section)
    names = {}
    for o in objects.values():
        block = o.get(U + ".Block")
        if block and U + ".Partition" not in o and block.get("Drive", "/") != "/":
            names.setdefault(block["Drive"], bytes(block["Device"]).rstrip(b"\0").decode(errors="replace").replace("/dev/", ""))
    # UDisks2 does not say which device belongs to an NVMe drive, but its serial number does.
    serials = {read(p): p.split("/")[-2] for p in glob.glob("/sys/class/nvme/nvme*/serial")}
    watched = 0
    for path, o in sorted(objects.items(), key=lambda x: names.get(x[0], "")):
        drive, nvme, ata = o.get(U + ".Drive"), o.get(U + ".NVMe.Controller"), o.get(U + ".Drive.Ata")
        if not drive or not drive.get("Size") or drive.get("Optical"):
            continue
        name = " ".join(filter(None, (drive.get("Vendor"), drive.get("Model")))) or "Drive"
        status, facts, trouble = GOOD, [], []
        temp = used = errors = hours = None

        def bad(level, text):
            nonlocal status
            trouble.append(text)
            status = max(status, level, key=RANK.get)

        if nvme and nvme.get("SmartUpdated"):
            a = busctl("call", U, path, U + ".NVMe.Controller", "SmartGetAttributes", "a{sv}", "0") or {}
            temp, hours = nvme["SmartTemperature"] - 273 if nvme.get("SmartTemperature") else None, nvme.get("SmartPowerOnHours")
            used, errors = a.get("percent_used"), a.get("media_errors")
            for w in nvme.get("SmartCriticalWarning") or []:
                bad(BAD, "The drive itself warns: " + str(w).replace("_", " "))
            # Drives in virtual machines and some others leave out part of this.
            spare, least = a.get("avail_spare"), a.get("spare_thresh")
            if spare is not None and least is not None:
                facts.append(f"Spare blocks left: {spare} % (the drive warns below {least} %)")
                if spare <= least:
                    bad(BAD, "Its spare blocks are used up")
                elif spare <= least + 15:
                    bad(WARN, "Few spare blocks are left")
            if "total_data_written" in a and "total_data_read" in a:
                facts.append(f"Written {size(a['total_data_written'])}, read {size(a['total_data_read'])}")
            if "power_cycles" in a:
                facts.append(f"Switched on {a['power_cycles']} times" + (f", {a['unsafe_shutdowns']} without a clean shutdown" if "unsafe_shutdowns" in a else ""))
            if temp is not None:
                limit = a.get("wctemp", 0) - 273
                if limit > 0 and temp >= limit:
                    bad(WARN, f"{temp} °C is above its limit of {limit} °C")
                elif limit <= 0 and temp >= 75:
                    bad(WARN, f"{temp} °C is hot")
            if errors:
                bad(BAD, many(errors, "read or write error") + " that the drive could not correct")
            if used is not None and used >= 100:
                bad(BAD, "Past the life its maker planned for")
            elif used is not None and used >= 80:
                bad(WARN, f"{used} % of its planned life is used")
        elif ata and ata.get("SmartSupported") and ata.get("SmartUpdated"):
            temp = round(ata["SmartTemperature"] - 273.15) if ata.get("SmartTemperature") else None
            hours, errors = ata.get("SmartPowerOnSeconds", 0) // 3600, max(0, ata.get("SmartNumBadSectors", 0))
            if ata.get("SmartFailing"):
                bad(BAD, "The drive predicts its own failure")
            if errors:
                bad(BAD if errors >= 50 else WARN, many(errors, "bad sector"))
            if ata.get("SmartNumAttributesFailing", 0) > 0:
                bad(BAD, many(ata["SmartNumAttributesFailing"], "health value") + " below the maker's limit")
            if temp and temp >= (60 if drive.get("RotationRate") else 70):
                bad(WARN, f"{temp} °C is hot")
            for a in busctl("call", U, path, U + ".Drive.Ata", "SmartGetAttributes", "a{sv}", "0") or []:
                if a[1] in ("reallocated-sector-count", "current-pending-sector", "offline-uncorrectable", "udma-crc-error-count", "wear-leveling-count",
                            "media-wearout-indicator", "total-lbas-written", "ssd-life-left", "percent-lifetime-remain"):
                    facts.append(f"{a[1].replace('-', ' ').capitalize()}: {a[6]}" + (f" (health value {a[3]}, limit {a[5]})" if a[3] >= 0 else ""))
        else:
            status = NONE
            facts.append("Health is not reported. USB adapters and memory cards usually hide it." if drive.get("ConnectionBus") in ("usb", "sdio") else
                         "UDisks2 has no health data for this drive.")
        test = (nvme or ata or {}).get("SmartSelftestStatus", "")
        if test and test not in ("success", "inprogress", "aborted", "interrupted"):
            bad(BAD, "Its last self-test failed: " + test.replace("_", " "))
        watched += status != NONE
        report.find(status, f"{name}: {trouble[0]}" if trouble else "")
        section.row(status, name, names.get(path) or serials.get(drive.get("Serial"), "–"), size(drive["Size"]), "–" if temp is None else f"{temp} °C", "–" if used is None else f"{used} %",
                    "–" if errors is None else errors, "–" if hours is None else f"{hours} h", detail="\n".join([*trouble, *facts]))
    section.sort()
    return watched


DAY = 86400
KEEP = os.path.join(os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state"), "cachy-pulse")


def remembered(uuid):
    """What earlier runs learned. The system may keep its log for a day only."""
    try:
        with open(f"{KEEP}/btrfs-{uuid}.json") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def remember(uuid, s):
    try:
        os.makedirs(KEEP, mode=0o700, exist_ok=True)
        with open(f"{KEEP}/btrfs-{uuid}.new", "w") as f:
            json.dump(s, f)
        os.replace(f"{KEEP}/btrfs-{uuid}.new", f"{KEEP}/btrfs-{uuid}.json")
    except OSError:
        pass


def follow(s, devices, now):
    """Brings what is known up to date with the messages of the kernel since the last time."""
    out, _ = run("journalctl", "_TRANSPORT=kernel", "--since", f"@{int(s.get('seen', now - 90 * DAY))}", "-o", "short-unix", "--no-pager", "-g", "BTRFS|btrfs_")
    files, places = s.setdefault("files", {}), s.setdefault("places", {})
    boot = int((re.search(r"^btime (\d+)", read("/proc/stat"), re.M) or [0, 0])[1])
    if s.get("running") and min(s["running"].values()) < boot:
        s["running"], s["stopped"] = {}, True  # A restart ended it.
    for line in (out or "").splitlines():
        m = re.match(r"(\d+\.\d+) \S+ kernel: (.*)", line)
        if not m or float(m[1]) <= s.get("seen", 0):
            continue
        at, text = float(m[1]), m[2]
        s["seen"] = at
        if "callbacks suppressed" in text and "btrfs" in text and s.get("running"):
            s["partial"] = True
        device = re.search(r"\(device ([^\s):]+)", text)
        if not device or device[1] not in devices:
            continue
        logical = re.search(r"at logical (\d+)", text)
        if m := re.search(r"bdev .* errs: .*corrupt (\d+)", text):
            s.setdefault("counts", []).append([at, int(m[1])])
        elif m := re.search(r"scrub: started on devid (\d+)", text):
            if not s.get("running"):
                s.update(began=at, partial=False)
            s.setdefault("running", {})[m[1]] = at
            s["stopped"] = False
        elif m := re.search(r"scrub: (not )?finished on devid (\d+) with status: (-?\d+)", text):
            s.setdefault("running", {}).pop(m[2], None)
            if m[1] or m[3] != "0":
                s["stopped"] = True
            elif not s["running"] and not s.get("stopped") and s.get("began"):
                s["checked"] = at  # All of it was read, so older findings are out of date.
                for found in (files, places):
                    for key in [k for k, f in found.items() if f["at"] < s["began"]]:
                        del found[key]
        elif "fixed up error" in text and logical:  # From a second copy
            places.pop(logical[1], None)
            for key in [k for k, f in files.items() if f.get("logical") == logical[1]]:
                del files[key]
        elif m := re.search(r"root (\d+),? ino(?:de)? (\d+)(?:.*\(path: (.*)\)$)?", text):
            key = f"{m[1]}:{m[2]}"
            if m[3] or key not in files:
                if len(files) < 2000:
                    files[key] = {"at": at, "path": m[3], "logical": logical and logical[1]}
            else:
                files[key]["at"] = at
            if logical:
                places[logical[1]] = {"at": at, "file": True}
        elif logical and re.search(r"unable to fixup|error at logical|unrepaired", text) and len(places) < 5000:
            old = places.get(logical[1], {})
            places[logical[1]] = {"at": at, "file": old.get("file", False), "metadata": "metadata" in text or old.get("metadata", False)}


def advice(path):
    """What a damaged file is, and how to get it back"""
    name = shlex.quote(path)
    if re.match(r"/(usr|etc|opt|boot|var/lib)/", path):
        for tool, ask, again in (("pacman", ("pacman", "-Qoq", path), "sudo pacman -S {}"), ("dpkg", ("dpkg", "-S", path), "sudo apt-get install --reinstall {}"),
                                 ("dnf", ("rpm", "-qf", "--qf", "%{NAME}\n", path), "sudo dnf reinstall {}"), ("zypper", ("rpm", "-qf", "--qf", "%{NAME}\n", path), "sudo zypper install --force {}")):
            if shutil.which(tool):
                out, code = run(*ask)
                if not code and out and out.strip():
                    package = out.splitlines()[0].split(":")[0].strip()
                    return "Part of " + package, "Reinstall it", "This puts a good copy in its place:\n" + again.format(shlex.quote(package))
    if re.search(r"^/var/cache/|/\.cache/|/[Cc]aches?/|/shadercache/|/__pycache__/|/node_modules/", path):
        return "Temporary copy", "Delete it", f"Programs make such files again when they need them:\nsudo rm {name}"
    if path.startswith("/var/log/"):
        return "Log", "Delete it", f"Only old messages are lost:\nsudo rm {name}"
    if "/steamapps/" in path:
        return "Steam game", "Let Steam repair it", "In Steam, right-click the game, then Properties, Installed Files, Verify integrity of game files."
    return "Your file" if path.startswith(("/home/", "/root/")) else "File", "Restore it from a backup", (
        "1. Put a good copy in its place, from a backup or a new download. Delete the damaged file first.\n"
        f"2. Without a copy, save what can still be read. The damaged parts become zeros:\ndd if={name} of=RESCUED_FILE bs=4096 conv=noerror,sync\n(Put RESCUED_FILE somewhere else.)")


def btrfs(report, section, damaged, base):
    now, uuid = time.time(), os.path.basename(base)
    devices = sorted(os.listdir(base + "/devices")) if os.path.isdir(base + "/devices") else []
    stats = glob.glob(base + "/devinfo/*/error_stats")
    if not stats:
        return
    counts = {}
    for path in stats:
        for line in read(path).splitlines():
            if len(line.split()) == 2:
                counts[line.split()[0]] = counts.get(line.split()[0], 0) + int(line.split()[1])
    total, corrupt = sum(counts.values()), counts.get("corruption_errs", 0)
    name = read(base + "/label") or ", ".join(devices)
    if any(read(p) == "1" for p in glob.glob(base + "/devinfo/*/missing")):
        report.find(BAD, f"Btrfs {name}: a drive is missing")
        section.row(BAD, name, "Btrfs", "A drive is missing", detail="One of the drives of this file system does not answer. Check its cable and power, then restart. Do not reset or format anything before that.")

    mounts = {}  # Subvolume to where it is mounted
    for line in read("/proc/self/mountinfo").splitlines():
        left, right = line.split(" - ")
        kind, device, options = right.split()[:3]
        top, where = (re.sub(r"\\(\d{3})", lambda m: chr(int(m[1], 8)), x) for x in left.split()[3:5])
        volume, below = re.search(r"subvolid=(\d+)", options), re.search(r"subvol=(\S+)", options)
        if kind == "btrfs" and os.path.basename(os.path.realpath(device)) in devices and volume and below and re.sub(r"\\(\d{3})", lambda m: chr(int(m[1], 8)), below[1]) == top:
            mounts.setdefault(volume[1], where)
    at = "/" if "/" in mounts.values() else min(mounts.values(), default="/", key=len)

    s = remembered(uuid)
    before = s.get("count")
    follow(s, devices, now)
    # Since when has the count been what it is? The kernel names it at every mount, which may be longer ago than the first look.
    if before is not None and total > before:
        s["grew"] = now
    if before is None or total != before:
        s["since"] = min([t for t, n in s.get("counts", []) if n == corrupt] or [now]) if before is None else now
    s.pop("counts", None)
    s["count"] = total
    remember(uuid, s)

    open_files = 0
    for key, f in sorted(s["files"].items(), key=lambda x: x[1]["path"] or ""):
        root, inode = key.split(":")
        if int(root) > 1 << 63 or f["path"] is None and root not in mounts:
            continue
        if f["path"] is None:
            open_files += 1
            damaged.row(BAD, f"File number {inode} below {mounts[root]}", "Unknown", "Find its name", detail=f"This shows which file it is:\nsudo btrfs inspect-internal inode-resolve {inode} {shlex.quote(mounts[root])}\n\nThe full check also finds out.")
            continue
        if root not in mounts:
            open_files += 1
            damaged.row(BAD, f["path"], "In a snapshot", "Delete that snapshot", detail=f"It lies in subvolume {root}, which is not mounted. Usually that is an old snapshot. This lists them:\nsudo btrfs subvolume list {shlex.quote(at)}")
            continue
        path = os.path.join(mounts[root], f["path"])
        try:
            now_there = os.lstat(path)
            replaced = now_there.st_ino != int(inode) or now_there.st_mtime > f["at"]
        except (FileNotFoundError, NotADirectoryError):
            replaced = True
        except OSError:
            replaced = False  # Not visible to this user
        if replaced:
            damaged.row(GOOD, path, "Replaced or deleted since", "Nothing", detail="It leaves this list with the next check.")
            continue
        open_files += 1
        what, do, how = advice(path) if len(damaged["rows"]) < 100 else ("File", "Replace it", "Repair the others first, then check again.")
        damaged.row(BAD, path, what, do, detail=how + "\n\nWhen all files here are dealt with, check the data again.")
    damaged.sort()

    lost = [p for p in s["places"].values() if not p.get("file")]
    metadata = any(p.get("metadata") for p in lost)
    checked, grew = s.get("checked"), s.get("grew", 0)
    day = lambda t: time.strftime("%Y-%m-%d %H:%M", time.localtime(t))
    words = {"write_errs": "write", "read_errs": "read", "flush_errs": "flush", "corruption_errs": "corruption", "generation_errs": "generation"}
    said = ", ".join(f"{n} {words.get(k, k)}" for k, n in counts.items() if n) + (" error" if total == 1 else " errors")
    check = f"sudo btrfs scrub start {shlex.quote(at)}"
    action = {"kind": "btrfs-check", "at": at}
    about = ("Btrfs keeps a checksum of all data. A corruption error means that what it read did not match, so it refused to hand out wrong data. "
             "The count only ever goes up, and reading the same bad spot again counts again. Many errors can come from a single file.\n\n"
             "Usual causes: a crash or power loss, unstable memory (often from overclocking, EXPO or XMP), or a failing drive. If new errors keep coming, test the memory first, for example with memtest86+.")
    if s.get("running"):
        section.row(NONE, name, "Btrfs", f"Checking all data since {day(min(s['running'].values()))}", detail=f"You can go on working. Damaged files show here as they are found. To stop it:\nsudo btrfs scrub cancel {shlex.quote(at)}")
        if open_files:
            report.find(BAD, f"Btrfs {name}: {many(open_files, 'damaged file')}")
    elif open_files or lost:
        text = many(open_files, "damaged file") if open_files else "Damage in its own structures" if metadata else f"{many(len(lost), 'damaged place')} without a file name"
        report.find(BAD, f"Btrfs {name}: {text[0].lower() + text[1:]}")
        steps = ("1. Deal with the files listed under Damaged files.\n2. Check all data again, with the button or with:  " + check) if open_files else (
            "This is serious. Copy everything you need to another drive now, while it can be read. Then make the file system anew. Do not use btrfs check --repair without expert advice."
            if metadata else "No file could be named. The spots may belong to deleted files or snapshots. Delete old snapshots, then check again:  " + check)
        section.row(BAD, name, "Btrfs", text + (f", found by the check of {day(checked)}" if checked else ""), action=action, detail=steps + (
            "\n\nThe kernel left out some messages, so there may be more files. They show with the next check." if s.get("partial") else "") + "\n\n" + about)
    elif total and checked and grew < checked:
        report.find(GOOD)
        section.row(GOOD, name, "Btrfs", f"All data was fine on {day(checked)}. The count of {said} is old", action={"kind": "btrfs-reset", "at": at},
                    detail=f"The check read everything and found no damage, so whatever was wrong is gone. Reset the count, so that new errors stand out:\nsudo btrfs device stats -z {shlex.quote(at)}")
    elif total and s["files"]:
        report.find(WARN, f"Btrfs {name}: check again after the repairs")
        section.row(WARN, name, "Btrfs", "The damaged files were replaced or deleted. Check once more to be sure", action=action, detail=f"The button starts the check, or:\n{check}\n\n{about}")
    elif total:
        new = now - grew < 7 * DAY
        report.find(BAD if new else WARN, f"Btrfs {name}: {said} on record")
        section.row(BAD if new else WARN, name, "Btrfs", f"{said} on record, " + (f"new ones on {day(grew)}" if grew else f"no new ones since {day(s['since'])}") + ". Files unknown until a check", action=action, detail=(
            "Which files are damaged is not known yet" + (", because the last check did not finish" if s.get("stopped") else "") + ". A check reads all data and names them. It changes no files, takes a few minutes per 100 GB on an SSD, and you can go on working. "
            f"Start it with the button, or with:\n{check}\n\n" + about))
    else:
        section.row(GOOD, name, "Btrfs", "No errors on record" + (f". All data was fine on {day(checked)}" if checked else ""))


def filesystems(report):
    section = report.section("File systems and RAID", "Name", "Kind", "*State")
    damaged = report.section("Damaged files", "*File", "What it is", "What to do", note="The content of these files does not match its checksum. Choose one for the steps.")
    # Not with -k, which would leave out everything before the last start.
    log, _ = run("journalctl", "_TRANSPORT=kernel", "--since", "-7d", "-o", "cat", "--no-pager", "-g", r"EXT4-fs error|I/O error|XFS.*(corrupt|error)")
    fresh = [line for line in (log or "").splitlines() if line and not line.startswith("--")]
    for base in sorted(glob.glob("/sys/fs/btrfs/*-*")):
        btrfs(report, section, damaged, base)
    if not damaged["rows"]:
        report.sections.remove(damaged)
    array = None
    for line in read("/proc/mdstat").splitlines():
        m = re.match(r"(md\S+) : (\S+)(?: \(.*?\))? ?(\S*)", line)
        if m:
            array = m.groups()
        state = re.search(r"\[(\d+)/(\d+)\] \[([U_]+)\]", line)
        if array and state:
            whole = "_" not in state[3]
            section.row(GOOD if whole else BAD, array[0], array[2] or "RAID", f"{state[2]} of {state[1]} drives work")
            if not whole:
                report.find(BAD, f"RAID {array[0]} runs without {many(state[3].count('_'), 'drive')}")
    other = fresh
    if other:
        report.find(BAD, f"{many(len(other), 'disk error')} in the kernel log")
        section.row(BAD, "Kernel log", "Last 7 days", many(len(other), "disk error"), detail="\n".join(other[-12:]))
    for line in read("/proc/mounts").splitlines():
        dev, where, kind, options = line.split()[:4]
        if dev.startswith("/dev/") and kind in ("ext4", "xfs", "btrfs", "f2fs") and "ro" in options.split(",") and where in ("/", "/home", "/var"):
            section.row(WARN, where, kind, "Mounted read-only. After an error, the kernel does this to protect the data.")
            report.find(WARN, f"{where} is mounted read-only")
    section.sort()
    if not section["rows"]:
        report.sections.remove(section)


virtual = run("systemd-detect-virt", "--vm")[1] == 0
report = Report()
watched = drives(report)
filesystems(report)
report.send(f"{many(watched, 'drive')} seen, no errors reported" if getattr(basic, "used", False) and watched else f"{many(watched, 'drive')} healthy" if watched else "Virtual drives, so there is no health to report" if virtual else "No drive reports its health here")
