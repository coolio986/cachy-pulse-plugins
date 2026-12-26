"""Damages files on a real Btrfs in an image file and follows the report until all is well again.
Mounts file systems and writes to the kernel log, so it runs only on a throwaway machine: sudo CI=true python3 btrfs-test.py, after build.sh"""
import json, os, pathlib, subprocess, tempfile, time

assert os.environ.get("CI") and os.getuid() == 0, "Only for a throwaway machine, as root"
tmp = pathlib.Path(tempfile.mkdtemp(dir="/mnt"))
image, top = tmp / "image", tmp / "top"
top.mkdir()
marks = {"my file (1).bin": b"PATTERN-A", ".cache/thing/blob": b"PATTERN-B"}


def sh(*command, check=True):
    return subprocess.run([str(c) for c in command], check=check, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True).stdout


def report():
    time.sleep(2)  # The log takes a moment.
    r = json.loads(subprocess.run(["build/drives/probe"], env={**os.environ, "XDG_STATE_HOME": str(tmp / "state")}, stdout=subprocess.PIPE, check=True).stdout)
    s = {x["title"]: x["rows"] for x in r["sections"]}
    row = [x for x in s["File systems and RAID"] if x["cells"][0] == "testfs"][0]
    files = {x["cells"][0].removeprefix(str(top) + "/"): x for x in s.get("Damaged files", [])}
    print(row["status"], row["cells"][2], {k: (v["status"], v["cells"][1:]) for k, v in files.items()}, flush=True)
    return row, files


sh("truncate", "-s", "400M", image)
sh("mkfs.btrfs", "-q", "-L", "testfs", "-d", "single", image)
sh("mount", "-o", "loop", image, top)
try:
    for name, mark in marks.items():
        (top / name).parent.mkdir(parents=True, exist_ok=True)
        (top / name).write_bytes(mark * 40000)
    (top / "fine.bin").write_bytes(b"GOOD" * 40000)
    sh("umount", top)
    data = bytearray(image.read_bytes())
    for mark in marks.values():
        at = data.index(mark * 1000)
        data[at + 5000:at + 5008] = b"\0" * 8
    image.write_bytes(data)
    sh("mount", "-o", "loop", image, top)
    row, files = report()
    assert row["status"] == "good" and not files

    sh("cat", top / "my file (1).bin", check=False)  # Somebody runs into the damage.
    row, files = report()
    assert row["status"] == "bad" and row["action"] == {"kind": "btrfs-check", "at": str(top)} and len(files) == 1, row

    print(sh("btrfs", "scrub", "start", "-B", top, check=False))
    row, files = report()
    assert set(files) == set(marks) and row["status"] == "bad" and "2 damaged files" in row["cells"][2], (row, files)
    assert files[".cache/thing/blob"]["cells"][2] == "Delete it" and "backup" in files["my file (1).bin"]["cells"][2]
    assert "'" in files["my file (1).bin"]["detail"], "the name is not quoted"

    (top / ".cache/thing/blob").unlink()
    (top / "my file (1).bin").unlink()
    (top / "my file (1).bin").write_bytes(b"again" * 40000)
    sh("sync")
    row, files = report()
    assert {f["status"] for f in files.values()} == {"good"} and row["status"] == "warn" and "once more" in row["cells"][2], (row, files)

    print(sh("btrfs", "scrub", "start", top))  # In the background, as the button does it
    time.sleep(5)
    row, files = report()
    assert row["status"] == "good" and row["action"]["kind"] == "btrfs-reset" and not files, row
    sh("btrfs", "device", "stats", "-z", top)
    row, files = report()
    assert row["status"] == "good" and "action" not in row and "No errors" in row["cells"][2], row
    print("PASS btrfs")
finally:
    print(sh("sh", "-c", "journalctl _TRANSPORT=kernel --no-pager -o cat -g BTRFS | tail -40", check=False))
    sh("umount", top, check=False)
