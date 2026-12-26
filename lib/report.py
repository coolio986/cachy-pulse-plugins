# Put before every probe by build.sh. Builds the report that Cachy Pulse draws, see the README.
import concurrent.futures, glob, json, os, re, shutil, subprocess, sys, time

GOOD, WARN, BAD, NONE = "good", "warn", "bad", "none"
RANK = {NONE: 0, GOOD: 1, WARN: 2, BAD: 3}


def run(*command, timeout=20):
    """Output and exit code, or None and 127 when the program is missing or too slow."""
    try:
        r = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout,
                           env={**os.environ, "LC_ALL": "C", "PATH": os.environ.get("PATH", "/usr/bin:/bin") + ":/usr/sbin:/sbin"})
        run.error = r.stderr.decode(errors="replace").strip()
        return r.stdout.decode(errors="replace"), r.returncode
    except (OSError, subprocess.TimeoutExpired) as e:
        run.error = str(e)
        return None, 127


def read(path, otherwise=""):
    try:
        with open(path, errors="replace") as f:
            return f.read().strip()
    except OSError:
        return otherwise


def size(n):
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if n < 1024 or unit == "TiB":
            return f"{n:.0f} {unit}" if n >= 100 or unit == "B" else f"{n:.1f} {unit}"
        n /= 1024


def ago(seconds):
    seconds = max(0, int(seconds))
    for unit, n in (("d", 86400), ("h", 3600), ("min", 60)):
        if seconds >= n:
            return f"{seconds // n} {unit}"
    return f"{seconds} s"


def many(n, one, more=None):
    return f"{n} {one if n == 1 else more or one + 's'}"


class Section(dict):
    def __init__(self, title, *columns, note="", empty=""):
        super().__init__(title=title, columns=list(columns), note=note, empty=empty, rows=[])

    def row(self, status, *cells, detail="", action=None):
        self["rows"].append({"status": status, "cells": [str(c) for c in cells], "detail": detail, **({"action": action} if action else {})})

    def sort(self):
        self["rows"].sort(key=lambda r: -RANK[r["status"]])


class Report:
    """The light of the whole is that of its worst finding."""

    def __init__(self):
        self.status, self.findings, self.metrics, self.sections = NONE, [], [], []

    def find(self, status, text=""):
        if RANK[status] > RANK[self.status]:
            self.status = status
        if text:
            self.findings.append((status, text))

    def metric(self, name, value, unit="", **more):
        self.metrics.append({"name": name, "value": value, "unit": unit, **more})

    def section(self, *args, **more):
        self.sections.append(Section(*args, **more))
        return self.sections[-1]

    def send(self, fine):
        worst = [text for status, text in self.findings if status == self.status]
        summary = fine if not worst else worst[0] + (f", and {len(worst) - 1} more" if len(worst) > 1 else "")
        json.dump({"status": self.status, "summary": summary, "metrics": self.metrics, "sections": self.sections}, sys.stdout)


