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
            temp, hours = nvme["SmartTemperature"] - 273, nvme["SmartPowerOnHours"]
            used, errors = a.get("percent_used"), a.get("media_errors")
            for w in nvme.get("SmartCriticalWarning") or []:
                bad(BAD, "The drive itself warns: " + str(w).replace("_", " "))
            if a:
                facts += [f"Spare blocks left: {a['avail_spare']} % (the drive warns below {a['spare_thresh']} %)",
                          f"Written {size(a['total_data_written'])}, read {size(a['total_data_read'])}",
                          f"Switched on {a['power_cycles']} times, {a['unsafe_shutdowns']} without a clean shutdown"]
                if a["avail_spare"] <= a["spare_thresh"]:
                    bad(BAD, "Its spare blocks are used up")
                elif a["avail_spare"] <= a["spare_thresh"] + 15:
                    bad(WARN, "Few spare blocks are left")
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


def filesystems(report):
    section = report.section("File systems and RAID", "Name", "Kind", "*State")
    log, _ = run("journalctl", "-k", "--since", "-7d", "-o", "cat", "--no-pager", "-g", r"BTRFS (error|critical)|BTRFS warning.*(csum|checksum)|EXT4-fs error|I/O error|XFS.*(corrupt|error)")
    fresh = [line for line in (log or "").splitlines() if line and not line.startswith("--")]
    for path in glob.glob("/sys/fs/btrfs/*-*/devinfo/*/error_stats"):
        base = path.split("/devinfo/")[0]
        counts = dict(line.split() for line in read(path).splitlines() if len(line.split()) == 2)
        total = sum(map(int, counts.values()))
        name = read(base + "/label") or ", ".join(sorted(os.listdir(base + "/devices")))
        missing = read(os.path.dirname(path) + "/missing") == "1"
        recent = [line for line in fresh if "BTRFS" in line and any(d in line for d in os.listdir(base + "/devices"))]
        words = {"write_errs": "write", "read_errs": "read", "flush_errs": "flush", "corruption_errs": "corruption", "generation_errs": "generation"}
        said = ", ".join(f"{int(n)} {words.get(k, k)}" for k, n in counts.items() if int(n))
        if missing:
            report.find(BAD, f"Btrfs {name}: a drive is missing")
            section.row(BAD, name, "Btrfs", "A drive is missing")
        elif total:
            level = BAD if recent else WARN
            report.find(level, f"Btrfs {name}: {said} errors on record")
            section.row(level, name, "Btrfs", f"{said} errors on record, " + ("new ones in the last 7 days" if recent else "none new in the last 7 days"), detail=(
                "\n".join(recent[-5:]) + "\n\n" if recent else "") +
                "Btrfs counts these until someone resets them, so they may be old. Corruption means that data did not match its checksum: from a failing drive, "
                "bad or overclocked memory, or a crash.\n\n1. Check all data:  sudo btrfs scrub start -B /\n2. See which files are affected:  sudo journalctl -k -g 'checksum error'\n"
                "3. Restore those from a backup. If the scrub finds nothing, reset the count:  sudo btrfs device stats -z /\n\n(For another file system, use its folder in place of /)")
        else:
            section.row(GOOD, name, "Btrfs", "No errors on record")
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
    other = [line for line in fresh if "BTRFS" not in line]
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
