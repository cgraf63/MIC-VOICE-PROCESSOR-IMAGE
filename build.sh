#!/bin/bash
# ============================================================
# Baut das fertige Image des MIC VOICE PROCESSOR (Raspberry Pi, 64 Bit)
#
#   offizielles Raspberry Pi OS Lite (64 Bit)
#   + Voice-Prozessor (Python, numpy/scipy, PortAudio), Dienstbenutzer "voiceproc"
#   + WLAN-Einrichtung per Hotspot "VOICEPROC-Setup"
#   -> out/voiceproc-<version>-arm64.img.xz (+ .sha256)
#
# Needs: Linux, root, losetup, parted, e2fsprogs, zerofree, xz, curl.
# On x86 also qemu-user-static (binfmt with the "F" flag), see the
# GitHub workflow. On an arm64 machine (e.g. a Pi 5) it runs natively.
#
#   sudo ./build.sh [--version 1.0.0] [--app URL|PFAD] [--branch main] [--base URL|FILE]
# ============================================================

set -Eeuo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP="${APP_REPO:-https://github.com/cgraf63/MIC-VOICE-PROCESSOR.git}"
APP_BRANCH="${APP_BRANCH:-main}"

VERSION="${IMAGE_VERSION:-$(date -u +%Y.%m.%d)}"
BASE="${BASE_IMAGE:-https://downloads.raspberrypi.com/raspios_lite_arm64_latest}"
WORK="${WORK_DIR:-$HERE/work}"
OUT="${OUT_DIR:-$HERE/out}"
GROW_MB=1536          # extra space for packages during the build
HEADROOM_MB=300       # free space left in the shrunk image (first boot, logs)

while [ $# -gt 0 ]; do
    case "$1" in
        --version) VERSION="${2:?}"; shift ;;
        --app)     APP="${2:?}"; shift ;;
        --branch)  APP_BRANCH="${2:?}"; shift ;;
        --base)    BASE="${2:?}"; shift ;;
        *) echo "unknown option $1"; exit 1 ;;
    esac
    shift
done

[[ "$VERSION" =~ ^[A-Za-z0-9._-]+$ ]] || { echo "invalid version: $VERSION"; exit 1; }
[ "$(id -u)" = 0 ] || { echo "run as root (sudo)"; exit 1; }

NAME="voiceproc-$VERSION-arm64"
IMG="$WORK/$NAME.img"
ROOT="$WORK/rootfs"
LOOP=""

log() { echo; echo "### $*"; }


cleanup() {
    set +e
    if mountpoint -q "$ROOT" 2>/dev/null; then
        # processes left from the chroot (smoke test, gpg-agent ...) hold the mounts
        for pid in $(ls /proc | grep -E '^[0-9]+$'); do
            link="$(readlink "/proc/$pid/root" 2>/dev/null)"
            [ "$link" = "$ROOT" ] && kill -9 "$pid" 2>/dev/null
        done
        sleep 1
        umount -R "$ROOT" 2>/dev/null || umount -lR "$ROOT"
    fi
    [ -n "$LOOP" ] && losetup -d "$LOOP" 2>/dev/null
    LOOP=""
}
trap cleanup EXIT


attach() {
    LOOP="$(losetup -fP --show "$IMG")"
    # partitions may need a moment (udev)
    for _ in $(seq 1 20); do
        [ -b "${LOOP}p2" ] && return
        partprobe "$LOOP" 2>/dev/null || true
        sleep 0.5
    done
    echo "no partitions on $LOOP"; exit 1
}


# ------------------------------------------------------------
log "Base image"
# ------------------------------------------------------------
mkdir -p "$WORK" "$OUT"
rm -f "$IMG"

if [ -f "$BASE" ]; then
    base_file="$BASE"
else
    base_url="$(curl -fsSLI -o /dev/null -w '%{url_effective}' "$BASE")"
    echo "$base_url"
    base_file="$WORK/$(basename "$base_url")"
    if [ ! -f "$base_file" ]; then
        curl -fL --retry 3 -o "$base_file.part" "$base_url"
        mv "$base_file.part" "$base_file"
    fi
    if curl -fsSL -o "$base_file.sha256" "$base_url.sha256"; then
        (cd "$WORK" && sha256sum -c "$(basename "$base_file").sha256")
    else
        echo "WARNING: no .sha256 for the base image"
    fi
fi
BASE_NAME="$(basename "$base_file")"

case "$base_file" in
    *.xz) xz -dc "$base_file" >"$IMG" ;;
    *.img) cp "$base_file" "$IMG" ;;
    *) echo "unknown base image format: $base_file"; exit 1 ;;
esac


# ------------------------------------------------------------
log "Grow the root partition by $GROW_MB MB"
# ------------------------------------------------------------
truncate -s "+${GROW_MB}M" "$IMG"
parted -s "$IMG" resizepart 2 100%
attach
e2fsck -fy "${LOOP}p2" || [ $? -le 1 ]
resize2fs "${LOOP}p2"


# ------------------------------------------------------------
log "Customize (chroot)"
# ------------------------------------------------------------
mkdir -p "$ROOT"
mount "${LOOP}p2" "$ROOT"
BOOT_DIR="$ROOT/boot/firmware"
[ -d "$BOOT_DIR" ] || BOOT_DIR="$ROOT/boot"
mount "${LOOP}p1" "$BOOT_DIR"

for fs in dev dev/pts proc sys; do
    mkdir -p "$ROOT/$fs"
    mount --bind "/$fs" "$ROOT/$fs"
done
# own empty /run: package scripts must not see the host's systemd
mount -t tmpfs tmpfs "$ROOT/run"

if [ "$(uname -m)" != aarch64 ]; then
    grep -qs '^flags:.*F' /proc/sys/fs/binfmt_misc/qemu-aarch64 || {
        echo "qemu-aarch64 binfmt (with flag F) is missing - install qemu-user-static"; exit 1; }
fi

# DNS for the chroot; the image's own resolv.conf is restored afterwards
resolv_backup=""
if [ -e "$ROOT/etc/resolv.conf" ] || [ -L "$ROOT/etc/resolv.conf" ]; then
    resolv_backup="$WORK/resolv.conf.image"
    rm -f "$resolv_backup"
    cp -a "$ROOT/etc/resolv.conf" "$resolv_backup"
fi
rm -f "$ROOT/etc/resolv.conf"
cp -L /etc/resolv.conf "$ROOT/etc/resolv.conf"

rm -rf "$ROOT/tmp/voiceproc-image"
cp -r "$HERE/files" "$ROOT/tmp/voiceproc-image"
# Voice-Prozessor als Git-Kopie: öffentliches Repo (Standard) oder --app URL|PFAD
case "$APP" in /*) APP="file://$APP" ;; esac
echo "Voice-Prozessor: $APP ($APP_BRANCH)"
git -c safe.directory='*' clone --quiet --depth 50 --branch "$APP_BRANCH" "$APP" "$ROOT/tmp/voiceproc-image/app" 2>/dev/null \
    || git -c safe.directory='*' clone --quiet --depth 50 "$APP" "$ROOT/tmp/voiceproc-image/app"
APP_COMMIT="$(git -C "$ROOT/tmp/voiceproc-image/app" rev-parse --short HEAD)"

chroot "$ROOT" /usr/bin/env -i \
    IMAGE_VERSION="$VERSION" APP_COMMIT="$APP_COMMIT" \
    TERM=dumb HOME=/root \
    /bin/bash /tmp/voiceproc-image/customize.sh

rm -rf "$ROOT/tmp/voiceproc-image"
rm -f "$ROOT/etc/resolv.conf"
if [ -n "$resolv_backup" ]; then
    cp -a "$resolv_backup" "$ROOT/etc/resolv.conf"
    rm -f "$resolv_backup"
fi

# boot partition: note which image this is
cp "$ROOT/etc/voiceproc-image" "$BOOT_DIR/voiceproc-image.txt"

cleanup


# ------------------------------------------------------------
log "Shrink"
# ------------------------------------------------------------
attach
e2fsck -fy "${LOOP}p2" || [ $? -le 1 ]
resize2fs -M "${LOOP}p2"

block_size="$(dumpe2fs -h "${LOOP}p2" 2>/dev/null | awk -F: '/^Block size/ {gsub(/ /,"",$2); print $2}')"
block_count="$(dumpe2fs -h "${LOOP}p2" 2>/dev/null | awk -F: '/^Block count/ {gsub(/ /,"",$2); print $2}')"
fs_bytes=$(( block_size * block_count + HEADROOM_MB * 1024 * 1024 ))
fs_blocks=$(( fs_bytes / block_size ))
resize2fs "${LOOP}p2" "$fs_blocks"
e2fsck -fy "${LOOP}p2" || [ $? -le 1 ]
zerofree "${LOOP}p2"
losetup -d "$LOOP"
LOOP=""

start_sector="$(partx -g -o START -n 2 "$IMG" | tr -d ' ')"
size_sectors=$(( (fs_blocks * block_size + 511) / 512 ))
echo "partition 2: start $start_sector, $size_sectors sectors"
echo "$start_sector,$size_sectors" | sfdisk --no-reread --no-tell-kernel -N 2 "$IMG"
end_bytes=$(( (start_sector + size_sectors) * 512 ))
# 1 MiB slack after the last partition
truncate -s $(( (end_bytes / 1048576 + 1) * 1048576 )) "$IMG"

attach
e2fsck -fn "${LOOP}p2"
losetup -d "$LOOP"
LOOP=""

ls -lh "$IMG"


# ------------------------------------------------------------
log "Compress"
# ------------------------------------------------------------
rm -f "$OUT/$NAME.img.xz"
xz -T0 -6 -c "$IMG" >"$OUT/$NAME.img.xz"
rm -f "$IMG"
(cd "$OUT" && sha256sum "$NAME.img.xz" >"$NAME.img.xz.sha256")

cat >"$OUT/$NAME.info.txt" <<EOF
MIC VOICE PROCESSOR Image $VERSION (arm64, Raspberry Pi Zero 2 W / 3 / 4 / 5)
Basis:         $BASE_NAME
Voice-Proz.:   $APP_COMMIT
Built:         $(date -u +%Y-%m-%dT%H:%M:%SZ)
SHA-256:       $(cut -d' ' -f1 "$OUT/$NAME.img.xz.sha256")
EOF

ls -lh "$OUT"
cat "$OUT/$NAME.info.txt"
