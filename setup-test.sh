#!/bin/sh
# Sets up and removes the parts of Fan control on a real systemd in a throwaway container, also over the old Pump plugin.
# Usage: setup-test.sh [IMAGE]   Debian or Arch. Newer versions of systemd are stricter, so try both.
# The container sees no fan hardware, and stand-ins play the kernel driver.
set -eu
cd "$(dirname "$0")"
name=cachy-pulse-setup-$$ work=$(mktemp -d)
trap 'docker rm -f $name >/dev/null 2>&1; rm -rf "$work"' EXIT
cat > "$work/Dockerfile" <<END
FROM ${1:-debian:13}
RUN if command -v apt-get; then apt-get update -qq && apt-get install -qqy --no-install-recommends systemd python3 procps kmod; else pacman -Syu --noconfirm systemd python procps-ng; fi >/dev/null 2>&1
RUN cd /usr/bin && printf '#!/bin/sh\nexit 0\n' > stand-in && chmod 755 stand-in && for t in modprobe modinfo; do rm -f /usr/sbin/\$t /usr/bin/\$t; cp stand-in /usr/sbin/\$t; done
ENV container=docker
CMD ["/bin/sh", "-c", "mount -o remount,rw /sys/fs/cgroup; exec /lib/systemd/systemd"]
END
image=$(docker build -q "$work")
docker run -d --name $name --cgroupns=private --cap-add SYS_ADMIN --security-opt seccomp=unconfined --security-opt apparmor=unconfined \
    --tmpfs /run --tmpfs /tmp --tmpfs /sys/class/hwmon -v "$PWD/fan-control:/plugin:ro" "$image" >/dev/null
box() { docker exec "$@"; }
no() { echo "FAIL: $1" >&2; docker exec $name journalctl -n 20 --no-pager >&2 || true; exit 1; }
active() { box $name systemctl is-active -q "$1"; }
for i in 1 2 3 4 5 6 7 8 9 10; do box $name systemctl is-system-running 2>/dev/null | grep -qE 'running|degraded' && break; sleep 1; done
# The old plugin, running
box $name sh -c 'cp /plugin/cachy-fan-control /usr/local/bin/pump-control; mkdir -p /var/lib/pump-control
    echo "{\"mode\": \"curve\", \"channel\": 2, \"duty\": 90, \"curve\": [[40, 60], [70, 98]]}" > /var/lib/pump-control/config.json
    printf "[Service]\nExecStart=/usr/bin/python3 -I /usr/local/bin/pump-control daemon\nEnvironment=FAN_SOCKET=/run/old FAN_STATE=/tmp/old.json\n[Install]\nWantedBy=multi-user.target\n" > /etc/systemd/system/pump-control.service
    systemctl daemon-reload; systemctl enable -q --now pump-control'
active pump-control || no "the old service did not start"
setup() { box -e PKEXEC_UID=1000 $name sh /plugin/install.sh "$@" > "$work/out" 2>&1; }

setup || grep -q 'without fan control\|No .*found\|error:' "$work/out" || { cat "$work/out" >&2; no "setup failed"; } # There is no chip to show
active cachy-fan-control || no "the new service does not run"
if active pump-control; then no "the old service still runs"; fi
box $name test ! -e /etc/systemd/system/pump-control.service -a ! -e /usr/local/bin/pump-control || no "the old plugin was left behind"
box $name grep -q '"2": {"mode": "curve", "duty": 90, "curve": \[\[40, 60\], \[70, 98\]\]}' /var/lib/cachy-fan-control/config.json || no "the settings were lost"
box $name systemctl is-enabled -q cachy-fan-control || no "it would not start with the PC"
setup || true # Again, as for an update
active cachy-fan-control || no "the service does not run after an update"
setup remove || no "removing failed"
if active cachy-fan-control; then no "still running after removal"; fi
box $name test ! -e /usr/local/bin/cachy-fan-control -a ! -e /etc/modprobe.d/cachy-fan-control.conf || no "files were left behind"
echo "PASS setup of fan-control on ${1:-debian:13}"
