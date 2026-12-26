#!/bin/sh
# Sets up what the Fan control page needs: the nct6687 driver and the cachy-fan-control service.
# Cachy Pulse runs this from Settings, Plugins. By hand:  sudo ./install.sh [remove]
set -eu
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
cd "$(dirname "$0")"
[ "$(id -u)" = 0 ] || { echo "Run with sudo." >&2; exit 1; }
service=cachy-fan-control
name=nct6687d-cachy-pulse version=r278.de1cd51 kernel=$(uname -r)

# The Pump plugin that came with Cachy Pulse 1.1 and older
retire() {
    systemctl disable --now pump-control.service 2>/dev/null || true
    rm -f /etc/systemd/system/pump-control.service /usr/local/bin/pump-control \
          /etc/modules-load.d/pump-control.conf /etc/modprobe.d/pump-control.conf
}

if [ "${1:-}" = remove ]; then
    retire
    systemctl disable --now $service.service 2>/dev/null || true
    rm -f /etc/systemd/system/$service.service /usr/local/bin/$service /etc/modules-load.d/$service.conf /etc/modprobe.d/$service.conf
    systemctl daemon-reload
    if [ -d "/usr/src/$name-$version" ]; then
        modprobe -r nct6687 || true
        dkms remove "$name/$version" --all || true
        rm -rf "/usr/src/$name-$version"
    fi
    echo "Removed. The BIOS controls the fans again. Settings remain in /var/lib/$service."
    exit 0
fi

user=${SUDO_UID:-${PKEXEC_UID:-}}
[ -n "$user" ] || { echo "Run with sudo from your own account." >&2; exit 1; }
# A driver that is already there, such as the AUR package, is used as it is.
if ! modinfo nct6687 >/dev/null 2>&1; then
    if ! command -v dkms >/dev/null || [ ! -e "/lib/modules/$kernel/build" ]; then
        echo "The driver is built for your kernel, which needs DKMS and the kernel headers. Install them, then try again:" >&2
        if command -v apt-get >/dev/null; then echo "  sudo apt install dkms linux-headers-$kernel" >&2
        elif command -v dnf >/dev/null; then echo "  sudo dnf install dkms kernel-devel-$kernel" >&2
        elif command -v zypper >/dev/null; then echo "  sudo zypper install dkms kernel-default-devel" >&2
        elif command -v pacman >/dev/null; then echo "  sudo pacman -S dkms, and the headers package of your kernel (linux-headers, linux-cachyos-headers, ...)" >&2
        fi
        exit 1
    fi
    echo "Building the nct6687 driver. DKMS rebuilds it after kernel updates."
    dkms remove "$name/$version" --all >/dev/null 2>&1 || true
    install -Dm644 driver/nct6687.c driver/Kbuild driver/dkms.conf driver/LICENSE -t "/usr/src/$name-$version"
    dkms add "$name/$version"
    dkms install "$name/$version" -k "$kernel"
fi

if grep -q '^nct6683 ' /proc/modules; then modprobe -r nct6683; fi
if ! modprobe nct6687; then
    echo "The driver did not load. Either this board has no supported fan controller, or Secure Boot refused the module" >&2
    echo "because its key is not enrolled. The reason is at the end of: journalctl -k" >&2
    exit 1
fi
# Everything that can fail for want of something is behind us, so what runs now is replaced only here.
# One at a time: systemctl stops none of them if it does not know one.
for old in $service pump-control; do systemctl stop $old.service 2>/dev/null || true; done
if pgrep -f '(pump|fan)-control daemon' >/dev/null; then
    echo "Another fan control program is still running. If you started it in a terminal, press Ctrl+C there, then try again." >&2; exit 1
fi

echo "blacklist nct6683" > /etc/modprobe.d/$service.conf
echo nct6687 > /etc/modules-load.d/$service.conf

state=/var/lib/$service old=/var/lib/pump-control/config.json
if [ -f "$old" ] && [ ! -e "$state/config.json" ]; then
    install -dm755 "$state"
    python3 -I - "$old" "$state/config.json" <<'END' || echo "The earlier pump settings could not be read, so they were left out." >&2
import json, sys
old = json.load(open(sys.argv[1]))
new = {"headers": {str(int(old["channel"])): {k: old[k] for k in ("mode", "duty", "curve")}}}
json.dump(new, open(sys.argv[2], "w"))
END
fi
retire
install -Dm755 $service /usr/local/bin/$service
sed "s/@UID@/$user/" $service.service.in > /etc/systemd/system/$service.service
systemctl daemon-reload
systemctl enable $service.service
systemctl restart $service.service
sleep 2
/usr/local/bin/$service
