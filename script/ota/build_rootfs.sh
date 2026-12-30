#!/usr/bin/env bash
#
# Create an ext4 filesystem directly inside an existing qcow2 image and
# extract the firmware filesystem images into it.  Run as root: the outer
# build-qcow2.sh invokes this through sudo because qemu-nbd and mount need
# root privileges.
#
set -euo pipefail

if [ "$#" -ne 4 ]; then
    echo "usage: $0 IMAGES_DIR QCOW2 LABEL QEMU_NBD" >&2
    exit 2
fi

FW_DIR="$1"
QCOW2="$2"
LABEL="$3"
QEMU_NBD="$4"

if [ "$(id -u)" -ne 0 ]; then
    echo "[ota] build_rootfs.sh must be run as root" >&2
    exit 1
fi
if [ ! -d "$FW_DIR" ]; then
    echo "[ota] firmware directory not found: $FW_DIR" >&2
    exit 1
fi
if [ ! -f "$FW_DIR/system.img" ]; then
    echo "[ota] required image missing: $FW_DIR/system.img" >&2
    exit 1
fi
if [ ! -f "$QCOW2" ]; then
    echo "[ota] qcow2 not found: $QCOW2" >&2
    exit 1
fi
if [ ! -x "$QEMU_NBD" ]; then
    echo "[ota] qemu-nbd not executable: $QEMU_NBD" >&2
    exit 1
fi

for tool in mke2fs e2fsck debugfs fsck.erofs mount umount mktemp sync \
            dd od tr grep; do
    command -v "$tool" >/dev/null 2>&1 || {
        echo "[ota] required tool not found: $tool" >&2
        exit 1
    }
done

NBD_DEV=""
MOUNT_DIR=""
MOUNTED=0

cleanup() {
    if [ "$MOUNTED" = 1 ]; then
        umount "$MOUNT_DIR" >/dev/null 2>&1 || true
    fi
    if [ -n "$MOUNT_DIR" ] && [ -d "$MOUNT_DIR" ]; then
        rmdir "$MOUNT_DIR" >/dev/null 2>&1 || true
    fi
    if [ -n "$NBD_DEV" ]; then
        "$QEMU_NBD" --disconnect "$NBD_DEV" >/dev/null 2>&1 || true
    fi
}
trap cleanup EXIT

if ! compgen -G '/dev/nbd*' >/dev/null; then
    if command -v modprobe >/dev/null 2>&1; then
        modprobe nbd max_part=16 || true
    fi
fi

for i in $(seq 0 31); do
    dev="/dev/nbd$i"
    [ -b "$dev" ] || continue
    if [ -s "/sys/block/nbd$i/pid" ]; then
        continue
    fi
    size="$(cat "/sys/block/nbd$i/size" 2>/dev/null || echo 0)"
    if [ "$size" != "0" ]; then
        continue
    fi
    if "$QEMU_NBD" --connect="$dev" --format=qcow2 "$QCOW2"; then
        NBD_DEV="$dev"
        break
    fi
    echo "[ota] qemu-nbd failed to connect $dev" >&2
    exit 1
done
if [ -z "$NBD_DEV" ]; then
    echo "[ota] no free /dev/nbd device; load the nbd module and check permissions" >&2
    exit 1
fi

MOUNT_DIR="$(mktemp -d /tmp/ota-rootfs.XXXXXX)"

echo "[ota] creating ext4 on $NBD_DEV (label $LABEL)"
mke2fs -q -t ext4 -L "$LABEL" "$NBD_DEV"

echo "[ota] mounting $NBD_DEV"
mount -t ext4 "$NBD_DEV" "$MOUNT_DIR"
MOUNTED=1

detect_fs() {
    local image="$1" magic

    magic="$(dd if="$image" bs=1 skip=1024 count=4 status=none 2>/dev/null |
        od -An -tx1 | tr -d ' \n')"
    if [ "$magic" = "e2e1f5e0" ]; then
        printf 'erofs\n'
        return 0
    fi

    magic="$(dd if="$image" bs=1 skip=1080 count=2 status=none 2>/dev/null |
        od -An -tx1 | tr -d ' \n')"
    if [ "$magic" = "53ef" ]; then
        printf 'ext\n'
        return 0
    fi

    printf 'unknown\n'
}

extract_image() {
    local image="$1" dest="$2" label="$3"
    local kind shown output rc=0

    kind="$(detect_fs "$image")"
    shown="${dest#"$MOUNT_DIR"}"
    [ -n "$shown" ] || shown="/"
    mkdir -p "$dest"

    case "$kind" in
        erofs)
            echo "[ota] $label: EROFS -> $shown"
            fsck.erofs --extract="$dest" --preserve-owner \
                --preserve-perms --overwrite "$image" >/dev/null
            ;;
        ext)
            echo "[ota] $label: ext -> $shown"
            output="$(debugfs -R "rdump / \"$dest\"" "$image" 2>&1)" || rc=$?
            if [ "$rc" -ne 0 ] ||
               printf '%s\n' "$output" |
                   grep -qE 'File not found|Usage:|Could not|Operation not permitted|No such file|error'; then
                printf '%s\n' "$output" >&2
                echo "[ota] failed to extract $label from $image" >&2
                return 1
            fi
            ;;
        *)
            echo "[ota] unsupported filesystem type for $label: $image" >&2
            return 1
            ;;
    esac
}

copy_partition() {
    local name="$1" dest_rel="$2" required="$3"
    local image="$FW_DIR/$name.img"
    local dest

    if [ -z "$dest_rel" ]; then
        dest="$MOUNT_DIR"
    else
        dest="$MOUNT_DIR/$dest_rel"
    fi

    if [ ! -f "$image" ]; then
        if [ "$required" = 1 ]; then
            echo "[ota] required image missing: $image" >&2
            return 1
        fi
        echo "[ota] skipping $name.img (not in this package)"
        return 0
    fi

    extract_image "$image" "$dest" "$name"
}

copy_partition system    ""          1
copy_partition vendor    vendor      0
copy_partition chip_prod chip_prod   0
copy_partition cust      cust        0
copy_partition patch     patch_hw    0
copy_partition sys_prod  sys_prod    0
copy_partition anco_hmos anco_hmos   0

sync

echo "[ota] unmounting $MOUNT_DIR"
umount "$MOUNT_DIR"
MOUNTED=0
rmdir "$MOUNT_DIR"
MOUNT_DIR=""

echo "[ota] checking ext4 filesystem"
e2fsck -fn "$NBD_DEV"

echo "[ota] disconnecting $NBD_DEV"
"$QEMU_NBD" --disconnect "$NBD_DEV"
NBD_DEV=""
echo "[ota] root filesystem image complete"
