#!/bin/sh
# Builds every plugin into build/ID/ and packs dist/ID-VERSION-x86_64.tar.gz and dist/index.json.
# Releases are built in debian:12. Its Qt 6.4 and older C++ library make one file work on every newer system.
# Usage: build.sh [TAG]     TAG is the release that will carry the files.
set -eu
cd "$(dirname "$0")"
tag=${1:-dev}
rm -rf build dist; mkdir -p build dist
for info in */plugin.json; do
    id=${info%/plugin.json}
    mkdir "build/$id"
    if [ -f "$id/probe.py" ]; then # A report. Every probe carries the shared part, so it is a single file.
        { echo '#!/usr/bin/python3 -I'; cat lib/report.py "$id/probe.py"; } > "build/$id/probe"
        chmod 755 "build/$id/probe"
        cp "$id/plugin.json" LICENSE "build/$id/"
        continue
    fi
    if [ -x "$id/zensmu/build.sh" ] && [ ! -x "$id/zensmu/zensmu" ]; then
        echo "Build the zensmu that $id carries first, see $id/zensmu/build.sh" >&2; exit 1
    fi
    c++ ${CXXFLAGS:--O2 -Wall -Wextra} -std=c++17 -fPIC -fvisibility=hidden -shared -Wl,--no-undefined -Iinclude \
        $(pkg-config --cflags Qt6Widgets Qt6Network) "$id/plugin.cpp" -o "$id/plugin.so" $(pkg-config --libs Qt6Widgets Qt6Network)
    strip "$id/plugin.so"
    (cd "$id" && tar -cf - --exclude=test.py --exclude=mcp-test.py --exclude=sim-zensmu --exclude=zensmu/build.sh --exclude=__pycache__ --exclude=plugin.cpp .) | tar -xf - -C "build/$id"
    rm "$id/plugin.so"
    cp LICENSE "build/$id/LICENSE"
done
python3 - "$tag" <<'END'
import hashlib, json, pathlib, sys, tarfile
entries = []
for info in sorted(pathlib.Path("build").glob("*/plugin.json")):
    p = json.loads(info.read_text())
    assert p["id"] == info.parent.name, p["id"]
    name = f"{p['id']}-{p['version']}-x86_64.tar.gz"
    def clean(t):
        t.uid = t.gid = 0
        t.uname = t.gname = ""
        return t
    with tarfile.open(f"dist/{name}", "w:gz") as t:
        t.add(info.parent, p["id"], filter=clean)
    p["sha256"] = hashlib.sha256(pathlib.Path("dist", name).read_bytes()).hexdigest()
    p["url"] = f"https://github.com/coolio986/cachy-pulse-plugins/releases/download/{sys.argv[1]}/{name}"
    entries.append(p)
pathlib.Path("dist/index.json").write_text(json.dumps({"plugins": entries}, indent=2) + "\n")
END
ls -l dist
