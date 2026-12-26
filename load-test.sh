#!/bin/sh
# In a clean container: installs the package in app/ and loads every plugin in root/.
set -eu
export DEBIAN_FRONTEND=noninteractive QT_QPA_PLATFORM=offscreen QT_FORCE_STDERR_LOGGING=1 CACHY_PULSE_PLUGINS=$PWD/root
gui=cachy-pulse-gui
case $(echo app/*) in
*.deb) apt-get update -qq; apt-get install -qqy --no-install-recommends ./app/*.deb >/dev/null ;;
*.rpm) if command -v dnf >/dev/null; then dnf install -qy --setopt=install_weak_deps=False ./app/*.rpm
       else for try in 1 2 3 4; do zypper -nq refresh && break; sleep 20; done # Its mirrors are often mid-update
       zypper -nq --no-gpg-checks install --no-recommends --allow-unsigned-rpm ./app/*.rpm; fi ;;
*.pkg.tar.zst) pacman -Syu --noconfirm >/dev/null; pacman -U --noconfirm ./app/*.pkg.tar.zst >/dev/null ;;
*.AppImage) # What every desktop has
    if command -v apt-get >/dev/null; then apt-get update -qq; apt-get install -qqy --no-install-recommends libgl1 libegl1 libfontconfig1 libx11-6 libxcb1 libharfbuzz0b >/dev/null
    else dnf install -qy --setopt=install_weak_deps=False libglvnd-glx libglvnd-egl fontconfig libX11 libxcb harfbuzz; fi
    export APPIMAGE_EXTRACT_AND_RUN=1; gui=$(echo "$PWD"/app/*.AppImage); chmod +x "$gui" ;;
esac
want=$(cd root && ls) got=$("$gui" --list-plugins)
[ "$got" = "$want" ] || { echo "expected: $want, loaded: $got" >&2; exit 1; }
code=0; timeout 6 "$gui" || code=$? # The page is built at the start
[ "$code" = 124 ] || { echo "ended by itself with code $code" >&2; exit 1; }
echo "PASS $got"
