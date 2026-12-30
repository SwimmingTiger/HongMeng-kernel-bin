#!/usr/bin/env bash
#
# Download a HarmonyOS full OTA package and build a bootable firmware root
# filesystem qcow2 for run-qemu.sh --usb-root.
#
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
UNPACK_TOOL_URL="https://github.com/hu60t/update_unpackaging_tools"

URL=""
ZIP_ARG=""
WORK_DIR_ARG=""
OUTPUT_ARG=""
UNPACK_TOOL_ARG=""
SIZE="100G"
LABEL="firmware"
KEEP=0

BUILD_DIR=""
TMP_OUT=""
QEMU_IMG=""
QEMU_NBD=""

usage() {
    cat <<'EOF'
Download a HarmonyOS full OTA package and build a bootable firmware root
filesystem qcow2.

Usage:
  ./build-qcow2.sh --url URL [options]
  ./build-qcow2.sh --zip update_full_base.zip [options]

  --url URL           full OTA package URL; downloads update_full_base.zip
  --zip FILE          use an already downloaded update_full_base.zip
  --output FILE       output qcow2 (default img/rootfs.qcow2)
  --work-dir DIR      download and build directory (default ota-work)
  --unpack-tool DIR   use an existing update_unpackaging_tools checkout
  --size SIZE         ext4 virtual size (default 100G)
  --label LABEL       ext4 volume label (default firmware)
  --keep              keep intermediate files after a successful build
  -h, --help          show this help

The script downloads the OTA package, extracts update.bin, unpacks it with
update_unpackaging_tools, creates an ext4 root filesystem directly inside a
qcow2 with qemu-nbd, and extracts the firmware filesystem images into it.
Use run-qemu.sh --usb-root with the result.

qemu-img and qemu-nbd are taken from ./qemu/bin when present, otherwise from
PATH.  Writing the qcow2 needs sudo (qemu-nbd and mount) unless the script is
run as root.

The downloaded package is cached under <work-dir>/downloads/<url-hash>/.
Other intermediate files are in <work-dir>/build/ and are removed after a
successful build unless --keep is given.
EOF
}

die() {
    echo "build-qcow2.sh: $*" >&2
    exit 1
}

need_tool() {
    command -v "$1" >/dev/null 2>&1 || die "required tool not found: $1"
}

abspath() {
    realpath -m -- "$1"
}

on_exit() {
    local rc=$?
    if [ -n "$TMP_OUT" ]; then
        rm -f -- "$TMP_OUT"
    fi
    if [ "$rc" -ne 0 ] && [ -n "$BUILD_DIR" ] && [ -d "$BUILD_DIR" ]; then
        echo "build-qcow2.sh: build failed; intermediate files kept in $BUILD_DIR" >&2
    fi
    return "$rc"
}
trap on_exit EXIT

while [ $# -gt 0 ]; do
    case "$1" in
        --url)
            [ $# -ge 2 ] || die "--url requires a value"
            URL="$2"; shift ;;
        --url=*) URL="${1#*=}" ;;
        --zip)
            [ $# -ge 2 ] || die "--zip requires a file"
            ZIP_ARG="$2"; shift ;;
        --zip=*) ZIP_ARG="${1#*=}" ;;
        --output)
            [ $# -ge 2 ] || die "--output requires a file"
            OUTPUT_ARG="$2"; shift ;;
        --output=*) OUTPUT_ARG="${1#*=}" ;;
        --work-dir)
            [ $# -ge 2 ] || die "--work-dir requires a directory"
            WORK_DIR_ARG="$2"; shift ;;
        --work-dir=*) WORK_DIR_ARG="${1#*=}" ;;
        --unpack-tool)
            [ $# -ge 2 ] || die "--unpack-tool requires a directory"
            UNPACK_TOOL_ARG="$2"; shift ;;
        --unpack-tool=*) UNPACK_TOOL_ARG="${1#*=}" ;;
        --size)
            [ $# -ge 2 ] || die "--size requires a value"
            SIZE="$2"; shift ;;
        --size=*) SIZE="${1#*=}" ;;
        --label)
            [ $# -ge 2 ] || die "--label requires a value"
            LABEL="$2"; shift ;;
        --label=*) LABEL="${1#*=}" ;;
        --keep) KEEP=1 ;;
        --help|-h) usage; exit 0 ;;
        *)
            echo "build-qcow2.sh: unknown option: $1" >&2
            usage >&2
            exit 2
            ;;
    esac
    shift
done

if [ -n "$URL" ] && [ -n "$ZIP_ARG" ]; then
    die "specify either --url or --zip, not both"
fi
if [ -z "$URL" ] && [ -z "$ZIP_ARG" ]; then
    usage >&2
    die "an OTA URL (--url URL) or an existing zip (--zip FILE) is required"
fi

case "$SIZE" in
    [1-9]*)
        [[ "$SIZE" =~ ^[1-9][0-9]*[KkMmGgTt]?$ ]] ||
            die "invalid --size: $SIZE (use a value like 100G)" ;;
    *) die "invalid --size: $SIZE (use a value like 100G)" ;;
esac
case "$LABEL" in
    ""|*[!A-Za-z0-9_.-]*) die "invalid ext4 label: $LABEL" ;;
esac
if [ "${#LABEL}" -gt 16 ]; then
    die "ext4 label must be at most 16 characters"
fi

if [ -n "$WORK_DIR_ARG" ]; then
    WORK_DIR="$(abspath "$WORK_DIR_ARG")"
else
    WORK_DIR="$ROOT/ota-work"
fi
if [ "$WORK_DIR" = "/" ]; then
    die "--work-dir must not be /"
fi

if [ -n "$OUTPUT_ARG" ]; then
    OUTPUT="$(abspath "$OUTPUT_ARG")"
else
    OUTPUT="$ROOT/img/rootfs.qcow2"
fi

if [ -n "$ZIP_ARG" ]; then
    ZIP="$(abspath "$ZIP_ARG")"
    [ -f "$ZIP" ] || die "OTA zip not found: $ZIP"
else
    need_tool sha256sum
    url_hash="$(printf '%s' "$URL" | sha256sum | cut -c1-16)"
    ZIP="$WORK_DIR/downloads/$url_hash/update_full_base.zip"
fi
[ "$OUTPUT" != "$ZIP" ] ||
    die "--output must not be the input OTA zip"

if [ -n "$UNPACK_TOOL_ARG" ]; then
    UNPACK_TOOL="$(abspath "$UNPACK_TOOL_ARG")"
    UNPACK_TOOL_EXPLICIT=1
else
    UNPACK_TOOL="$ROOT/update_unpackaging_tools"
    UNPACK_TOOL_EXPLICIT=0
fi

for tool in unzip python3 mke2fs e2fsck debugfs fsck.erofs \
            realpath sha256sum grep find mv mkdir sync; do
    need_tool "$tool"
done
if [ "$(id -u)" -ne 0 ]; then
    need_tool sudo
fi

resolve_qemu_tool() {
    local name="$1"
    if [ -x "$ROOT/qemu/bin/$name" ]; then
        printf '%s\n' "$ROOT/qemu/bin/$name"
    elif command -v "$name" >/dev/null 2>&1; then
        command -v "$name"
    else
        return 1
    fi
}
QEMU_IMG="$(resolve_qemu_tool qemu-img)" ||
    die "qemu-img not found; build QEMU with build-qemu.sh"
QEMU_NBD="$(resolve_qemu_tool qemu-nbd)" ||
    die "qemu-nbd not found; build QEMU with build-qemu.sh"

if ! python3 -c 'import cryptography, xmltodict, asn1crypto' >/dev/null 2>&1; then
    die "python3 packages missing: install python3-cryptography python3-xmltodict python3-asn1crypto (or use pip)"
fi
if ! fsck.erofs --help 2>&1 | grep -q -- '--extract'; then
    die "fsck.erofs does not support --extract; install erofs-utils"
fi

if [ ! -f "$UNPACK_TOOL/unpack_update_bin.py" ]; then
    if [ "$UNPACK_TOOL_EXPLICIT" = 1 ]; then
        die "update_unpackaging_tools not found in $UNPACK_TOOL"
    fi
    if [ -e "$UNPACK_TOOL" ] && [ -n "$(ls -A "$UNPACK_TOOL" 2>/dev/null)" ]; then
        die "$UNPACK_TOOL exists but does not contain update_unpackaging_tools"
    fi
    need_tool git
    mkdir -p "$(dirname "$UNPACK_TOOL")"
    echo "[ota] cloning update_unpackaging_tools into $UNPACK_TOOL ..."
    git clone --depth 1 "$UNPACK_TOOL_URL" "$UNPACK_TOOL"
fi

BUILD_DIR="$WORK_DIR/build"
if [ -e "$BUILD_DIR" ]; then
    if [ ! -f "$BUILD_DIR/OTA-BUILD" ]; then
        die "$BUILD_DIR exists but was not created by this script"
    fi
    rm -rf -- "$BUILD_DIR"
fi
case "$OUTPUT" in
    "$BUILD_DIR"/*) die "--output must not be inside the build directory" ;;
esac
mkdir -p "$BUILD_DIR"
: > "$BUILD_DIR/OTA-BUILD"

EXTRACT_DIR="$BUILD_DIR/extract"
UNPACK_DIR="$BUILD_DIR/unpack"

if [ -s "$ZIP" ]; then
    echo "[ota] using OTA package: $ZIP"
else
    [ -n "$URL" ] || die "OTA zip not found: $ZIP"
    need_tool curl
    mkdir -p "$(dirname "$ZIP")"
    PART="$ZIP.part"
    if [ -s "$PART" ]; then
        echo "[ota] resuming download to $ZIP ..."
        if ! curl -fL --retry 5 --retry-delay 5 -C - -o "$PART" "$URL"; then
            echo "[ota] resume failed; restarting download" >&2
            rm -f -- "$PART"
            curl -fL --retry 5 --retry-delay 5 -o "$PART" "$URL"
        fi
    else
        echo "[ota] downloading OTA package to $ZIP ..."
        curl -fL --retry 5 --retry-delay 5 -o "$PART" "$URL"
    fi
    mv -f -- "$PART" "$ZIP"
fi

ENTRIES="$(unzip -Z1 "$ZIP" 2>/dev/null)" ||
    die "cannot read OTA zip: $ZIP"
if ! printf '%s\n' "$ENTRIES" | grep -qx 'update.bin'; then
    die "update.bin not found in OTA zip: $ZIP"
fi

echo "[ota] extracting update.bin ..."
mkdir -p "$EXTRACT_DIR"
unzip -o -q "$ZIP" update.bin -d "$EXTRACT_DIR"
for name in VERSION.mbn package_info; do
    if printf '%s\n' "$ENTRIES" | grep -qx "$name"; then
        unzip -o -q "$ZIP" "$name" -d "$EXTRACT_DIR"
    fi
done
VERSION=""
if [ -f "$EXTRACT_DIR/VERSION.mbn" ]; then
    VERSION="$(tr -d '\r\n' < "$EXTRACT_DIR/VERSION.mbn")"
    echo "[ota] package version: $VERSION"
fi

echo "[ota] unpacking update.bin ..."
mkdir -p "$UNPACK_DIR"
python3 "$UNPACK_TOOL/unpack_update_bin.py" \
    -i "$EXTRACT_DIR/update.bin" -o "$UNPACK_DIR"
RESULT_DIR="$(find "$UNPACK_DIR" -mindepth 1 -maxdepth 1 -type d \
    -name 'unpack_result_*' -print -quit)"
[ -n "$RESULT_DIR" ] || die "unpack_update_bin.py produced no result directory"
[ -f "$RESULT_DIR/system.img" ] || die "unpacked package has no system.img"

if [ "$KEEP" = 0 ]; then
    rm -rf -- "$EXTRACT_DIR"
fi

mkdir -p "$(dirname "$OUTPUT")"
TMP_OUT="$OUTPUT.tmp"
rm -f -- "$TMP_OUT"
echo "[ota] creating qcow2 ($SIZE) ..."
"$QEMU_IMG" create -f qcow2 "$TMP_OUT" "$SIZE"

echo "[ota] writing firmware root filesystem into qcow2 ..."
if [ "$(id -u)" -eq 0 ]; then
    bash "$ROOT/script/ota/build_rootfs.sh" \
        "$RESULT_DIR" "$TMP_OUT" "$LABEL" "$QEMU_NBD"
else
    echo "[ota] sudo is required for qemu-nbd and mount"
    sudo bash "$ROOT/script/ota/build_rootfs.sh" \
        "$RESULT_DIR" "$TMP_OUT" "$LABEL" "$QEMU_NBD"
fi

echo "[ota] checking qcow2 ..."
"$QEMU_IMG" check "$TMP_OUT"
mv -f -- "$TMP_OUT" "$OUTPUT"
TMP_OUT=""

if [ "$KEEP" = 0 ]; then
    rm -rf -- "$UNPACK_DIR" "$BUILD_DIR"
else
    echo "[ota] intermediate files kept in $BUILD_DIR"
fi

echo
if [ -n "$VERSION" ]; then
    echo "[ota] firmware root qcow2 ($VERSION): $OUTPUT"
else
    echo "[ota] firmware root qcow2: $OUTPUT"
fi
ls -lh -- "$OUTPUT" || true
echo "[ota] boot with:"
echo "  ./run-qemu.sh --kernel 1.13.0/k7 --usb-root --usb-disk \"$OUTPUT\" --usb-net"
