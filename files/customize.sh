#!/bin/bash
# ============================================================
# Runs INSIDE the Raspberry Pi OS file system (chroot) as root.
# Called by build.sh - do not run on a real Pi.
#
# Installs what deploy/install.sh installs, plus the Wi-Fi hotspot,
# service access and hostname. Derived from the SHACK-SERVER image.
# ============================================================

set -Eeuo pipefail
trap 'echo "ERROR in customize.sh line $LINENO: $BASH_COMMAND" >&2' ERR

IMAGE_VERSION="${IMAGE_VERSION:-dev}"
APP_COMMIT="${APP_COMMIT:-unknown}"
HOSTNAME_NEW="${IMAGE_HOSTNAME:-voiceproc}"
FILES=/tmp/voiceproc-image
APP=/opt/voiceproc
APP_USER=voiceproc
LIB=/usr/local/lib/voiceproc

export DEBIAN_FRONTEND=noninteractive LANG=C.UTF-8 LC_ALL=C.UTF-8
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin

step() { echo; echo "== $* =="; }


step "Base image"
. /etc/os-release
echo "$PRETTY_NAME, $(uname -m)"
[ "$(dpkg --print-architecture)" = arm64 ] || { echo "not an arm64 image"; exit 1; }

KEEP=/tmp/voiceproc-keep
mkdir -p "$KEEP"
cp -a /etc/machine-id "$KEEP/" 2>/dev/null || true
ssh_keys_before="$(ls /etc/ssh/ssh_host_* 2>/dev/null || true)"

# no services may start in the chroot
printf '#!/bin/sh\nexit 101\n' >/usr/sbin/policy-rc.d
chmod 755 /usr/sbin/policy-rc.d


step "Voice processor (deploy/install.sh --image)"
apt-get update
apt-get install -y --no-install-recommends git iw rfkill
VOICEPROC_REMOTE="${VOICEPROC_REMOTE:-https://github.com/cgraf63/MIC-VOICE-PROCESSOR.git}" \
    bash "$FILES/app/deploy/install.sh" --image


step "Smoke test"
(cd "$APP/backend" && exec runuser -u "$APP_USER" -- "$APP/venv/bin/python" -m voiceproc --simulate --port 18080 \
    --state /tmp/voiceproc-smoke.json) &
smoke=$!
ok=0
for _ in $(seq 1 40); do
    if curl -fsS --max-time 3 http://127.0.0.1:18080/ 2>/dev/null | grep -q "VOICE PROC"; then
        ok=1
        break
    fi
    sleep 2
done
kill "$smoke" 2>/dev/null || true
wait "$smoke" 2>/dev/null || true
rm -f /tmp/voiceproc-smoke.json
[ "$ok" = 1 ] || { echo "the voice processor did not answer"; exit 1; }
echo "the voice processor answers"
find "$APP" -name __pycache__ -prune -exec rm -rf {} +


step "Wi-Fi setup (hotspot)"
install -d "$LIB"
install -m 755 "$FILES/wifi-setup.py" "$LIB/wifi-setup.py"
python3 -m py_compile "$LIB/wifi-setup.py"
rm -rf "$LIB/__pycache__"
install -m 644 "$FILES/voiceproc-wifi-setup.service" /etc/systemd/system/voiceproc-wifi-setup.service
ln -sf /etc/systemd/system/voiceproc-wifi-setup.service /etc/systemd/system/multi-user.target.wants/voiceproc-wifi-setup.service
install -d /etc/NetworkManager/dnsmasq-shared.d
install -m 644 "$FILES/captive-portal.conf" /etc/NetworkManager/dnsmasq-shared.d/voiceproc-captive-portal.conf
install -d /etc/NetworkManager/conf.d
install -m 644 "$FILES/wifi-powersave-off.conf" /etc/NetworkManager/conf.d/voiceproc-wifi-powersave-off.conf


step "Service access (voiceproc-access.txt on bootfs)"
install -m 755 "$FILES/voiceproc-access.sh" "$LIB/voiceproc-access.sh"
install -m 644 "$FILES/voiceproc-access.service" /etc/systemd/system/voiceproc-access.service
ln -sf /etc/systemd/system/voiceproc-access.service /etc/systemd/system/multi-user.target.wants/voiceproc-access.service


step "Hostname $HOSTNAME_NEW"
echo "$HOSTNAME_NEW" >/etc/hostname
if grep -q '^127\.0\.1\.1' /etc/hosts; then
    sed -i "s/^127\.0\.1\.1.*/127.0.1.1\t$HOSTNAME_NEW/" /etc/hosts
else
    printf '127.0.1.1\t%s\n' "$HOSTNAME_NEW" >>/etc/hosts
fi


step "Version info"
cat >/etc/voiceproc-image <<EOF
VOICEPROC_IMAGE_VERSION=$IMAGE_VERSION
VOICEPROC_IMAGE_BUILT=$(date -u +%Y-%m-%dT%H:%M:%SZ)
VOICEPROC_IMAGE_BASE="$PRETTY_NAME"
VOICEPROC_COMMIT=$APP_COMMIT
EOF
cat /etc/voiceproc-image


step "Clean up"
rm -f /usr/sbin/policy-rc.d
apt-get clean
rm -rf /var/lib/apt/lists/* /root/.cache /var/tmp/*
find /var/log -type f -exec truncate -s 0 {} +
rm -f /root/.bash_history

if [ -z "$ssh_keys_before" ]; then
    rm -f /etc/ssh/ssh_host_*
fi
if [ -e "$KEEP/machine-id" ]; then
    cp -a "$KEEP/machine-id" /etc/machine-id
fi
rm -rf "$KEEP"

echo
echo "customize.sh done"
