#!/usr/bin/env bash
#
# Clone/build the QEMU fork into qemu-src and install it into qemu.
#
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
QEMU_SRC_DIR="${QEMU_SRC_DIR:-$ROOT/qemu-src}"
QEMU_INSTALL_DIR="${QEMU_INSTALL_DIR:-$ROOT/qemu}"
QEMU_URL="${QEMU_URL:-https://github.com/SwimmingTiger/qemu-for-HongMeng-kernel}"
QEMU_REF="${QEMU_REF:-}"

for variable in QEMU_SRC_DIR QEMU_INSTALL_DIR; do
    value="${!variable}"
    case "$value" in
        /*) ;;
        *) printf -v "$variable" '%s/%s' "$(pwd -P)" "$value" ;;
    esac
done

BUILD_DIR="$QEMU_SRC_DIR/build"
QEMU_BIN="$QEMU_INSTALL_DIR/bin/qemu-system-aarch64"
PREFIX_MARKER="$BUILD_DIR/project-install-dir.txt"

if [ -n "${QEMU_CONFIGURE_ARGS:-}" ]; then
    read -r -a CONFIGURE_ARGS <<< "$QEMU_CONFIGURE_ARGS"
else
    CONFIGURE_ARGS=(
        --target-list=aarch64-softmmu
        --enable-kvm
        --disable-werror
        --enable-opengl
        --enable-gtk
        --enable-sdl
        --enable-spice
        --enable-slirp
    )
fi

# The install prefix is always the project's qemu/ directory.
FILTERED_ARGS=()
skip_next=0
for arg in "${CONFIGURE_ARGS[@]}"; do
    if [ "$skip_next" = 1 ]; then
        skip_next=0
        continue
    fi
    case "$arg" in
        --prefix=*) ;;
        --prefix) skip_next=1 ;;
        *) FILTERED_ARGS+=("$arg") ;;
    esac
done
CONFIGURE_ARGS=("${FILTERED_ARGS[@]}" "--prefix=$QEMU_INSTALL_DIR")

if [ -x "$QEMU_BIN" ]; then
    echo "build-qemu.sh: already built: $QEMU_BIN" >&2
    exit 0
fi

if [ ! -d "$QEMU_SRC_DIR" ] || [ ! -e "$QEMU_SRC_DIR/configure" ]; then
    if [ -e "$QEMU_SRC_DIR" ] && [ -n "$(ls -A "$QEMU_SRC_DIR" 2>/dev/null)" ]; then
        echo "build-qemu.sh: $QEMU_SRC_DIR exists but is not a QEMU source tree" >&2
        exit 1
    fi
    if ! command -v git >/dev/null 2>&1; then
        echo "build-qemu.sh: required tool not found: git" >&2
        exit 1
    fi
    mkdir -p "$(dirname "$QEMU_SRC_DIR")"
    echo "build-qemu.sh: cloning $QEMU_URL into $QEMU_SRC_DIR ..." >&2
    git clone --depth 1 "$QEMU_URL" "$QEMU_SRC_DIR"
fi

if [ -n "$QEMU_REF" ]; then
    if ! command -v git >/dev/null 2>&1; then
        echo "build-qemu.sh: required tool not found: git" >&2
        exit 1
    fi
    echo "build-qemu.sh: checking out $QEMU_REF ..." >&2
    git -C "$QEMU_SRC_DIR" fetch --depth 1 origin "$QEMU_REF"
    git -C "$QEMU_SRC_DIR" checkout --detach FETCH_HEAD
fi

for tool in ninja meson pkg-config; do
    if ! command -v "$tool" >/dev/null 2>&1; then
        echo "build-qemu.sh: required tool not found: $tool" >&2
        exit 1
    fi
done

needs_configure=0
if [ ! -f "$BUILD_DIR/build.ninja" ]; then
    needs_configure=1
elif [ ! -f "$PREFIX_MARKER" ] ||
     [ "$(cat "$PREFIX_MARKER" 2>/dev/null || true)" != "$QEMU_INSTALL_DIR" ]; then
    needs_configure=1
fi

if [ "$needs_configure" = 1 ]; then
    echo "build-qemu.sh: configuring QEMU in $BUILD_DIR ..." >&2
    (
        cd "$BUILD_DIR"
        "$QEMU_SRC_DIR/configure" "${CONFIGURE_ARGS[@]}"
    )
    printf '%s\n' "$QEMU_INSTALL_DIR" > "$PREFIX_MARKER"
fi

echo "build-qemu.sh: building and installing into $QEMU_INSTALL_DIR ..." >&2
ninja -C "$BUILD_DIR" install

if [ ! -x "$QEMU_BIN" ]; then
    echo "build-qemu.sh: build finished but $QEMU_BIN is missing" >&2
    exit 1
fi
if ! "$QEMU_BIN" -machine virt,help 2>/dev/null | grep -q 'xhci-sysbus'; then
    echo "build-qemu.sh: warning: built QEMU does not advertise virt,xhci-sysbus" >&2
    echo "  USB-root options will not be available." >&2
fi
echo "build-qemu.sh: installed $QEMU_BIN" >&2
