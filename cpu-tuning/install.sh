#!/bin/sh
# Sets up what the CPU tuning page needs: the cachy-cpu-tuning service with its own zensmu and, where it can be built,
# the ryzen_smu driver. Without the driver the service still shows clocks and temperature. The BIOS is never changed.
# Cachy Pulse runs this from Settings, Plugins. By hand:  sudo ./install.sh [remove]
set -eu
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
cd "$(dirname "$0")"
[ "$(id -u)" = 0 ] || { echo "Run with sudo." >&2; exit 1; }
service=cachy-cpu-tuning
lib=/usr/local/lib/$service state=/var/lib/$service run=/run/$service
name=ryzen_smu-cachy-pulse version=0.4.2 kernel=$(uname -r)
loaded=/sys/kernel/ryzen_smu_drv/drv_version

if [ "${1:-}" = remove ]; then
    clean=yes
    if [ -x "/usr/local/bin/$service" ] && [ -e "/etc/systemd/system/$service.service" ]; then
        systemctl start $service.service 2>/dev/null || true
        # The first undoes a trial if there is one, the second restores the BIOS settings
        for i in 1 2; do
            if ! answer=$("/usr/local/bin/$service" admin '{"op": "revert", "actor": "user"}' 2>&1); then
                clean=no
                echo "The BIOS settings could not be restored: $answer" >&2
                echo "Restart the PC to get them back." >&2
                break
            fi
        done
    fi
    systemctl disable --now $service.service 2>/dev/null || true
    rm -f /etc/systemd/system/$service.service /usr/local/bin/$service /usr/local/bin/$service-mcp /etc/modules-load.d/$service.conf
    rm -rf "$lib"
    systemctl daemon-reload
    # What the BIOS had set stays known until the restart if it could not be restored
    [ $clean = no ] || rm -rf "$run" "$state/baseline.json"
    # Only the driver that this script built
    if [ -d "/usr/src/$name-$version" ]; then
        modprobe -r ryzen_smu 2>/dev/null || true
        dkms remove "$name/$version" --all || true
        rm -rf "/usr/src/$name-$version"
        if modinfo ryzen_smu >/dev/null 2>&1; then modprobe ryzen_smu || true; fi
    fi
    echo "Removed. Profiles, limits and test results remain in $state."
    exit 0
fi
[ $# = 0 ] || { echo "Usage: sudo ./install.sh [remove]" >&2; exit 1; }

user=${SUDO_UID:-${PKEXEC_UID:-}}
[ -n "$user" ] || { echo "Run with sudo from your own account." >&2; exit 1; }
case $user in *[!0-9]*) echo "The user id $user is not a number." >&2; exit 1;; esac
[ "$(uname -m)" = x86_64 ] || { echo "This needs a 64-bit AMD processor." >&2; exit 1; }

missing=
for file in $service $service-mcp $service.service.in zensmu/zensmu zensmu/SHA256SUMS driver/SHA256SUMS driver/dkms.conf; do
    [ -s "$file" ] || missing="$missing $file"
done
if [ -n "$missing" ]; then
    echo "The plugin is incomplete, nothing was changed. Missing:$missing" >&2
    case $missing in *zensmu/zensmu*) echo "In a source checkout, zensmu/build.sh makes zensmu/zensmu." >&2;; esac
    exit 1
fi
[ -x /usr/bin/python3 ] || { echo "The service needs /usr/bin/python3, which every supported system has." >&2; exit 1; }
for dir in zensmu driver; do
    if ! (cd $dir && sha256sum --quiet --strict -c SHA256SUMS); then
        echo "Files in $dir are not the ones this plugin was made with, nothing was changed. Install the plugin again." >&2
        exit 1
    fi
done

usable() {
    found=$(cat $loaded 2>/dev/null || true)
    if [ "$found" != $version ]; then
        echo "The system has version ${found:-unknown} of the ryzen_smu driver, and CPU tuning can use only $version. It was left as it is." >&2
        return 1
    fi
    echo "Using the ryzen_smu driver $version that is loaded."
}

# Sets up the driver, or says on stderr why that did not work. Nothing that is already there is replaced.
driver() {
    if [ -r $loaded ]; then
        usable
        return
    fi
    if ! grep -qw AuthenticAMD /proc/cpuinfo; then
        echo "This is no AMD processor, so there is no driver for it." >&2
        return 1
    fi
    if ! modinfo ryzen_smu >/dev/null 2>&1; then
        if ! command -v dkms >/dev/null || [ ! -e "/lib/modules/$kernel/build" ]; then
            echo "The driver is built for your kernel, which needs DKMS and the kernel headers. To get it, install them and run this setup again:" >&2
            if command -v apt-get >/dev/null; then echo "  sudo apt install dkms linux-headers-$kernel" >&2
            elif command -v dnf >/dev/null; then echo "  sudo dnf install dkms kernel-devel-$kernel" >&2
            elif command -v zypper >/dev/null; then echo "  sudo zypper install dkms kernel-default-devel" >&2
            elif command -v pacman >/dev/null; then echo "  sudo pacman -S dkms, and the headers package of your kernel (linux-headers, linux-cachyos-headers, ...)" >&2
            fi
            return 1
        fi
        echo "Building the ryzen_smu driver. DKMS rebuilds it after kernel updates."
        dkms remove "$name/$version" --all >/dev/null 2>&1 || true
        rm -rf "/usr/src/$name-$version"
        install -Dm644 driver/* -t "/usr/src/$name-$version" || return 1
        if ! { dkms add "$name/$version" && dkms install "$name/$version" -k "$kernel"; }; then
            echo "The driver could not be built for kernel $kernel." >&2
            dkms remove "$name/$version" --all >/dev/null 2>&1 || true
            rm -rf "/usr/src/$name-$version"
            return 1
        fi
    fi
    if ! modprobe ryzen_smu; then
        echo "The driver did not load. Secure Boot refuses it if its key is not enrolled. The reason is at the end of: journalctl -k" >&2
        return 1
    fi
    echo ryzen_smu > /etc/modules-load.d/$service.conf
    usable
}
if driver; then problem=; else problem=yes; fi

# Stopping the service undoes a trial. Settings that were kept stay.
systemctl stop $service.service 2>/dev/null || true
install -Dm755 $service /usr/local/bin/$service
install -Dm755 $service-mcp /usr/local/bin/$service-mcp
install -Dm755 zensmu/zensmu "$lib/zensmu"
install -m644 zensmu/LICENSE "$lib/LICENSE" 2>/dev/null || true
sed "s/@UID@/$user/" $service.service.in > /etc/systemd/system/$service.service
systemctl daemon-reload
systemctl enable $service.service
systemctl restart $service.service
/usr/local/bin/$service
if [ -n "$problem" ]; then
    echo
    echo "CPU tuning is installed without its driver, for the reason above. It shows clocks and temperature, and changes nothing."
    echo "It starts to tune by itself once the driver is loaded."
fi
