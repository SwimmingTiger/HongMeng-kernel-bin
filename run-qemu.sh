#!/usr/bin/env bash
#
# Boot a kernel image from the project's kernel tree with QEMU.
#
# Usage:
#   ./run-qemu.sh --kernel KERNEL [--shell|--log] [--kvm] [--smp N]
#                 [--background] [--debug] [--no-klog]
#
#   --kernel KERNEL    required: kernel id under kernel/ (for example
#                      1.13.0/k7) or a path to a kernel resource directory
#   --shell, -s        interactive BusyBox shell on the PL011 serial (default)
#   --log, -l          use the kernel-log/serial-file mode instead of the shell
#   --kvm              use KVM with -cpu host instead of TCG and -cpu cortex-a76
#   --smp N            number of guest CPUs (default 1)
#   --background, -b   leave QEMU running and return after boot (log mode)
#   --debug, -d        enable qemu -d int (writes qemu_int.log in the work dir)
#   --no-klog          skip capturing the guest kernel log
#
# The selected kernel directory must contain boot.img, boot/, and may contain
# qemu/patches.py for kernel-specific binary patches.  If qemu/patches.py is
# present, run-qemu.sh loads it through script/qemu/repack.py.
#
# All generated files stay in qemu-work/<kernel-id> (or QEMU_WORK_DIR).
#
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
QEMU_INSTALL_DIR="${QEMU_INSTALL_DIR:-$ROOT/qemu}"
case "$QEMU_INSTALL_DIR" in
    /*) ;;
    *) QEMU_INSTALL_DIR="$(pwd -P)/$QEMU_INSTALL_DIR" ;;
esac
SCRIPT_DIR="$ROOT/script/qemu"
GDB="${QEMU_GDB:-${K7_GDB:-gdb}}"
GDB_PORT="${QEMU_GDB_PORT:-${K7_GDB_PORT:-1234}}"
CPU="${QEMU_CPU:-${K7_CPU:-cortex-a76}}"
ACCEL="${QEMU_ACCEL:-${K7_ACCEL:-}}"
MACHINE="${QEMU_MACHINE:-${K7_MACHINE:-virt,gic-version=3}}"
SMP="${QEMU_SMP:-${K7_SMP:-1}}"
SHELL_DELAY="${QEMU_SHELL_DELAY:-${K7_SHELL_DELAY:-20}}"
QEMU_DATA_DIR="${QEMU_DATA_DIR:-${K7_QEMU_DATA_DIR:-}}"
USB_DISK="${QEMU_USB_DISK:-${K7_USB_DISK:-}}"
case "${QEMU_BIN:-}" in
    ""|/*) ;;
    */*) QEMU_BIN="$(pwd -P)/$QEMU_BIN" ;;
esac
case "${K7_QEMU:-}" in
    ""|/*) ;;
    */*) K7_QEMU="$(pwd -P)/$K7_QEMU" ;;
esac
case "$GDB" in
    /*) ;;
    */*) GDB="$(pwd -P)/$GDB" ;;
esac
FOREGROUND=1
DEBUG=0
DUMP_KLOG=1
SHELL_MODE=1
SHELL_REQUESTED=0
LOG_REQUESTED=0
USB_ROOT=0
USB_NET=0
KERNEL_ARG=""
KERNEL_DIR=""
WORK=""
QEMU=""
QEMU_IS_EXTERNAL=0
STREAM_PID=""
TAIL_PID=""

usage() {
    cat <<'EOF'
Boot a kernel image from the project's kernel tree with QEMU.

Usage:
  ./run-qemu.sh --kernel KERNEL [--shell|--log] [--kvm] [--smp N]
                [--background] [--debug] [--no-klog] [--usb-root]
                [--usb-disk FILE] [--usb-net]

  --kernel KERNEL    required: kernel id under kernel/ (for example 1.13.0/k7)
                     or a path to a kernel resource directory
  --shell, -s        interactive BusyBox shell on the PL011 serial (default)
  --log, -l          use the kernel-log/serial-file mode instead of the shell
  --kvm              use KVM with -cpu host (default: TCG with cortex-a76)
  --smp N            number of guest CPUs (default 1)
  --background, -b   leave QEMU running and return after boot (log mode)
  --debug, -d        enable qemu -d int (writes qemu_int.log in the work dir)
  --no-klog          skip capturing the guest kernel log
  --usb-root         attach root.qcow2 as a USB mass-storage root
  --usb-disk FILE    use FILE instead (relative to the current directory);
                     the disk image name is not tied to a particular kernel
  --usb-net          attach a QEMU USB NIC on a second xHCI (guest usb0=10.0.2.15)

  Environment:
    QEMU_WORK_DIR=DIR   override the per-kernel work directory
    QEMU_SHELL_DELAY=N  override the 20-second devhost boot delay in shell mode
    QEMU_CPU=MODEL      override the QEMU CPU model (default cortex-a76)
    QEMU_ACCEL=NAME     override the QEMU accelerator (e.g. kvm)
    QEMU_MACHINE=STR    override the QEMU machine string (default virt,gic-version=3)
    QEMU_SMP=N          override the number of guest CPUs (default 1)
    QEMU_USB_DISK=FILE  override the USB root disk image (relative to the cwd)
    QEMU_DATA_DIR=DIR   override the QEMU pc-bios data directory
    QEMU_BIN=FILE       use an existing qemu-system-aarch64 binary
    QEMU_GDB=FILE       use an existing gdb binary
    QEMU_INSTALL_DIR=DIR QEMU installation directory (default ./qemu)

By default the script boots to the extracted BusyBox shell and attaches the
PL011 serial to this terminal.  The BusyBox shell appears after about 35
seconds; Ctrl-A x quits QEMU.  The kernel log is streamed to this terminal
(mixed with the serial console) and saved to klog.txt in the work directory;
use --no-klog to skip it.
With --log the script instead streams the raw kernel log to this terminal while
the guest boots, then tails the raw serial file until Ctrl-C.
Shell mode needs an interactive terminal and stays in the foreground.
All generated/temporary files stay in qemu-work/<kernel-id>.
EOF
}

list_kernels() {
    find -L "$ROOT/kernel" -mindepth 2 -maxdepth 2 -type d 2>/dev/null |
        while IFS= read -r directory; do
            if [ -f "$directory/boot.img" ] && [ -d "$directory/boot" ]; then
                printf '%s\n' "${directory#"$ROOT"/kernel/}"
            fi
        done | sort
}

while [ $# -gt 0 ]; do
    case "$1" in
        --kernel|-k)
            if [ $# -lt 2 ]; then
                echo "run-qemu.sh: --kernel requires a kernel id or directory" >&2
                exit 2
            fi
            KERNEL_ARG="$2"; shift ;;
        --kernel=*)
            KERNEL_ARG="${1#*=}" ;;
        --background|-b) FOREGROUND=0 ;;
        --foreground|-f) FOREGROUND=1 ;;
        --debug|-d) DEBUG=1 ;;
        --no-klog) DUMP_KLOG=0 ;;
        --usb-root) USB_ROOT=1 ;;
        --usb-net) USB_NET=1 ;;
        --usb-disk)
            if [ $# -lt 2 ]; then
                echo "run-qemu.sh: --usb-disk requires a file" >&2
                exit 2
            fi
            USB_ROOT=1
            USB_DISK="$2"; shift ;;
        --kvm) ACCEL=kvm; CPU=host ;;
        --smp)
            if [ $# -lt 2 ] || ! [[ "$2" =~ ^[1-9][0-9]*$ ]]; then
                echo "run-qemu.sh: --smp requires a positive integer" >&2
                exit 2
            fi
            SMP="$2"; shift ;;
        --shell|-s) SHELL_MODE=1; SHELL_REQUESTED=1 ;;
        --log|-l|--no-shell) SHELL_MODE=0; LOG_REQUESTED=1 ;;
        --help|-h) usage; exit 0 ;;
        *) echo "run-qemu.sh: unknown option: $1" >&2; usage >&2; exit 2 ;;
    esac
    shift
done

if [ -z "$KERNEL_ARG" ]; then
    echo "run-qemu.sh: --kernel is required" >&2
    available="$(list_kernels || true)"
    if [ -n "$available" ]; then
        echo "available kernels:" >&2
        printf '%s\n' "$available" | sed 's/^/  /' >&2
    fi
    usage >&2
    exit 2
fi

for candidate in "$KERNEL_ARG" "$ROOT/$KERNEL_ARG" "$ROOT/kernel/$KERNEL_ARG"; do
    if [ -d "$candidate" ] && [ -f "$candidate/boot.img" ] &&
       [ -d "$candidate/boot" ]; then
        KERNEL_DIR="$(cd "$candidate" && pwd -P)"
        break
    fi
done
if [ -z "$KERNEL_DIR" ]; then
    echo "run-qemu.sh: kernel not found: $KERNEL_ARG" >&2
    available="$(list_kernels || true)"
    if [ -n "$available" ]; then
        echo "available kernels:" >&2
        printf '%s\n' "$available" | sed 's/^/  /' >&2
    fi
    exit 2
fi

if [[ "$KERNEL_DIR" == "$ROOT"/kernel/* ]]; then
    KERNEL_ID="${KERNEL_DIR#"$ROOT"/kernel/}"
else
    KERNEL_ID="$(basename "$KERNEL_DIR")"
fi

if [ -n "${QEMU_WORK_DIR:-}" ]; then
    WORK="$QEMU_WORK_DIR"
elif [[ "$KERNEL_DIR" == "$ROOT"/kernel/* ]]; then
    WORK="$ROOT/qemu-work/${KERNEL_DIR#"$ROOT"/kernel/}"
else
    slug="$(printf '%s' "$KERNEL_DIR" | sha256sum | cut -c1-12)"
    WORK="$ROOT/qemu-work/external/$(basename "$KERNEL_DIR")-$slug"
fi
mkdir -p "$WORK"
WORK="$(cd "$WORK" && pwd -P)"
BOOT_DIR="$KERNEL_DIR/boot"
BOOT_IMG="$KERNEL_DIR/boot.img"

if [ "$SHELL_REQUESTED" = 1 ] && [ "$LOG_REQUESTED" = 1 ]; then
    echo "run-qemu.sh: --shell and --log cannot be combined" >&2
    exit 2
fi
if [ "$SHELL_REQUESTED" = 1 ] && [ "$FOREGROUND" = 0 ]; then
    echo "run-qemu.sh: --shell cannot be combined with --background" >&2
    exit 2
fi
if [ "$LOG_REQUESTED" = 1 ] || [ "$FOREGROUND" = 0 ]; then
    SHELL_MODE=0
else
    SHELL_MODE=1
fi
if [ "$SHELL_MODE" = 1 ] && { [ ! -t 0 ] || [ ! -t 1 ]; }; then
    echo "run-qemu.sh: shell mode requires an interactive terminal; use --log for the log mode" >&2
    exit 2
fi
export QEMU_SMP="$SMP"
export QEMU_USB_ROOT="$USB_ROOT"
export QEMU_USB_NET="$USB_NET"
if [ "$USB_NET" = 1 ] && [ "$USB_ROOT" != 1 ]; then
    echo "run-qemu.sh: --usb-net requires --usb-root (and the sysbus xHCI)" >&2
    exit 2
fi
if [ -z "$USB_DISK" ]; then
    USB_DISK="$WORK/root.qcow2"
fi
export QEMU_USB_DISK="$USB_DISK"
if [ "$USB_ROOT" = 1 ]; then
    if [ ! -f "$USB_DISK" ]; then
        echo "run-qemu.sh: USB disk not found: $USB_DISK" >&2
        exit 2
    fi
    USB_DISK="$(cd "$(dirname "$USB_DISK")" && pwd -P)/$(basename "$USB_DISK")"
    case "$MACHINE" in
        *xhci-sysbus=*) ;;
        *) MACHINE="$MACHINE,xhci-sysbus=on" ;;
    esac
    if [ "$USB_NET" = 1 ]; then
        case "$MACHINE" in
            *xhci-sysbus-net=*) ;;
            *) MACHINE="$MACHINE,xhci-sysbus-net=on" ;;
        esac
    fi
fi

export QEMU_INSTALL_DIR
if [ -n "${QEMU_BIN:-}" ]; then
    QEMU="$QEMU_BIN"
    QEMU_IS_EXTERNAL=1
elif [ -n "${K7_QEMU:-}" ]; then
    QEMU="$K7_QEMU"
    QEMU_IS_EXTERNAL=1
else
    QEMU="$QEMU_INSTALL_DIR/bin/qemu-system-aarch64"
    if [ ! -x "$QEMU" ]; then
        echo "run-qemu.sh: QEMU not found at $QEMU; building it with build-qemu.sh ..." >&2
        "$ROOT/build-qemu.sh"
    fi
fi
if [[ "$QEMU" != */* ]] && command -v "$QEMU" >/dev/null 2>&1; then
    QEMU="$(command -v "$QEMU")"
fi
if [ ! -x "$QEMU" ]; then
    echo "run-qemu.sh: QEMU not executable: $QEMU" >&2
    echo "  set QEMU_BIN, or run $ROOT/build-qemu.sh" >&2
    exit 1
fi
if ! command -v "$GDB" >/dev/null 2>&1; then
    echo "run-qemu.sh: gdb not found: $GDB" >&2
    exit 1
fi
if [ -z "$QEMU_DATA_DIR" ] && [ "$QEMU_IS_EXTERNAL" = 0 ]; then
    for directory in "$QEMU_INSTALL_DIR/share/qemu"; do
        if [ -f "$directory/efi-virtio.rom" ]; then
            QEMU_DATA_DIR="$directory"
            break
        fi
    done
fi
if [ -n "$QEMU_DATA_DIR" ] && [ -d "$QEMU_DATA_DIR" ]; then
    QEMU_DATA_DIR="$(cd "$QEMU_DATA_DIR" && pwd -P)"
fi
if [ "$USB_ROOT" = 1 ] &&
   ! "$QEMU" -machine virt,help 2>/dev/null | grep -q 'xhci-sysbus'; then
    echo "run-qemu.sh: --usb-root requires a QEMU with virt,xhci-sysbus support" >&2
    echo "  set QEMU_BIN, or build the project QEMU with build-qemu.sh" >&2
    exit 2
fi
if [ "$USB_NET" = 1 ] &&
   ! "$QEMU" -machine virt,help 2>/dev/null | grep -q 'xhci-sysbus-net'; then
    echo "run-qemu.sh: --usb-net requires a QEMU with virt,xhci-sysbus-net support" >&2
    echo "  set QEMU_BIN, or build the project QEMU with build-qemu.sh" >&2
    exit 2
fi

for helper in repack.py fdt.py merge_dtb.py prepare_merged.py dump_klog.py klog_stream.py; do
    if [ ! -f "$SCRIPT_DIR/$helper" ]; then
        echo "run-qemu.sh: missing helper script: $SCRIPT_DIR/$helper" >&2
        exit 1
    fi
done
for helper in fdt.py merge_dtb.py prepare_merged.py dump_klog.py klog_stream.py; do
    cp -f "$SCRIPT_DIR/$helper" "$WORK/$helper"
done

cd "$WORK"

if [ -f qemu.pid ]; then
    old_pid="$(cat qemu.pid 2>/dev/null || true)"
    if [ -n "$old_pid" ] && kill -0 "$old_pid" 2>/dev/null &&
       grep -qa qemu-system-aarch64 "/proc/$old_pid/cmdline" 2>/dev/null; then
        echo "run-qemu.sh: QEMU is already running (PID $old_pid)." >&2
        echo "  stop it with: kill $old_pid" >&2
        exit 1
    fi
fi

rm -f qmon qemu_serial.txt qemu_gdb.log gdb_run.log gdb_restore.gdb \
      loader_final.bin merged_full.dtb qemu.pid klog.bin klog.txt \
      klog_head.bin klog_chunk.bin klog.txt.tmp \
      Core-2.cpio rootfs.cpio ramdisk.cpio hmbt.bin \
      boot_dtb_patched.dtb cmdline.txt tramp2.bin
if [ "$DEBUG" = 1 ]; then
    rm -f qemu_int.log
fi

echo "[1/3] repacking resources for kernel $KERNEL_ID and applying its patches ..."
REPACK_ARGS=(--kernel "$KERNEL_DIR" --work "$WORK" --shell-delay "$SHELL_DELAY")
if [ "$SHELL_MODE" = 1 ]; then
    REPACK_ARGS+=(--shell)
fi
if [ "$USB_ROOT" = 1 ]; then
    REPACK_ARGS+=(--usb-root)
fi
python3 "$SCRIPT_DIR/repack.py" "${REPACK_ARGS[@]}"

echo "[2/3] starting QEMU ..."
BLOB_FILE=hmbt.bin
RAMDISK_FILE=ramdisk.cpio
CMD="$(cat cmdline.txt)"
CMD="$CMD k7.hosttime=$(date +%s)"
QEMU_ARGS=(
    -machine "$MACHINE"
    -cpu "$CPU"
    -smp "$SMP"
    -m 3G
    -kernel tramp2.bin
    -dtb boot_dtb_patched.dtb
    -append "$CMD"
    -device "loader,file=$BLOB_FILE,addr=0x50400000"
    -initrd "$RAMDISK_FILE"
    -nographic
    -monitor "unix:$WORK/qmon,server,nowait"
    -no-reboot
    -S
    -gdb "tcp::$GDB_PORT"
)
if [ "$USB_ROOT" = 1 ]; then
    QEMU_ARGS+=(
        -drive "file=$USB_DISK,format=qcow2,if=none,id=usbroot"
        -device "usb-storage,drive=usbroot,bus=/xhci0"
    )
fi
if [ "$USB_NET" = 1 ]; then
    QEMU_ARGS+=(
        -netdev user,id=net0
        -device "usb-net,netdev=net0,bus=/xhci1"
    )
fi
if [ -n "$ACCEL" ]; then
    QEMU_ARGS+=(-accel "$ACCEL")
fi
if [ "$SHELL_MODE" = 1 ]; then
    QEMU_ARGS+=(-serial mon:stdio)
else
    QEMU_ARGS+=(-serial "file:$WORK/qemu_serial.txt")
fi
if [ "$DEBUG" = 1 ]; then
    QEMU_ARGS+=(-d int -D "$WORK/qemu_int.log")
fi
if [ -n "$QEMU_DATA_DIR" ]; then
    QEMU_ARGS+=(-L "$QEMU_DATA_DIR")
fi

if [ "$SHELL_MODE" = 1 ]; then
    echo "Shell console: the PL011 serial is attached to this terminal."
    echo "The BusyBox shell should appear after about 35 seconds; Ctrl-A x quits QEMU."
    if [ "$DUMP_KLOG" = 1 ]; then
        echo "Kernel log: streamed to this terminal and saved to $WORK/klog.txt."
    fi
    "$QEMU" "${QEMU_ARGS[@]}" < /dev/tty 2> qemu_gdb.log &
else
    "$QEMU" "${QEMU_ARGS[@]}" > qemu_gdb.log 2>&1 &
fi
QEMU_PID=$!
echo "$QEMU_PID" > qemu.pid

cleanup() {
    if [ -n "${STREAM_PID:-}" ] && kill -0 "$STREAM_PID" 2>/dev/null; then
        kill "$STREAM_PID" 2>/dev/null || true
        wait "$STREAM_PID" 2>/dev/null || true
    fi
    if [ -n "${TAIL_PID:-}" ] && kill -0 "$TAIL_PID" 2>/dev/null; then
        kill "$TAIL_PID" 2>/dev/null || true
        wait "$TAIL_PID" 2>/dev/null || true
    fi
    if [ -n "${QEMU_PID:-}" ] && kill -0 "$QEMU_PID" 2>/dev/null; then
        kill "$QEMU_PID" 2>/dev/null || true
        wait "$QEMU_PID" 2>/dev/null || true
    fi
}
trap cleanup EXIT INT TERM HUP

if command -v ss >/dev/null 2>&1; then
    ready=0
    for _ in $(seq 1 50); do
        if ! kill -0 "$QEMU_PID" 2>/dev/null; then
            echo "run-qemu.sh: QEMU exited during startup; see $WORK/qemu_gdb.log" >&2
            tail -n 20 qemu_gdb.log >&2 || true
            exit 1
        fi
        if ss -ltn 2>/dev/null | awk '{print $4}' | grep -q ":$GDB_PORT\$"; then
            ready=1
            break
        fi
        sleep 0.1
    done
    if [ "$ready" != 1 ]; then
        echo "run-qemu.sh: timed out waiting for gdb port $GDB_PORT" >&2
        exit 1
    fi
else
    sleep 1
fi

cat > gdb_restore.gdb <<EOF
set pagination off
set confirm off
set history save off
target remote :$GDB_PORT
hbreak *0x5580e90c
c
dump binary memory loader_final.bin 0x57a2b000 0x57b43000
shell python3 prepare_merged.py
restore merged_full.dtb binary 0x57a2b000
set {long long}0x55a01020 = 0x12345678
detach
quit
EOF

if [ "$SHELL_MODE" = 1 ]; then
    if [ "$DUMP_KLOG" = 1 ]; then
        python3 klog_stream.py qmon klog.txt &
        STREAM_PID=$!
    fi
else
    echo "[3/3] running gdb to install the merged kernel DTB ..."
    if [ "$DUMP_KLOG" = 1 ]; then
        echo
        echo "===== raw kernel log (live) ====="
        python3 klog_stream.py qmon klog.txt &
        STREAM_PID=$!
    fi
fi
set +e
timeout 120 "$GDB" -q -batch -x gdb_restore.gdb > gdb_run.log 2>&1
GDB_RC=$?
set -e

if [ "$GDB_RC" -ne 0 ]; then
    echo "run-qemu.sh: gdb failed (exit $GDB_RC); see $WORK/gdb_run.log" >&2
    tail -n 30 gdb_run.log >&2 || true
    exit 1
fi
if ! grep -q "Restoring binary file merged_full.dtb" gdb_run.log; then
    echo "run-qemu.sh: gdb did not restore merged_full.dtb; see $WORK/gdb_run.log" >&2
    tail -n 30 gdb_run.log >&2 || true
    exit 1
fi
if ! kill -0 "$QEMU_PID" 2>/dev/null; then
    if [ "$SHELL_MODE" = 1 ]; then
        echo "run-qemu.sh: QEMU exited after DTB restore; see $WORK/qemu_gdb.log" >&2
    else
        echo "run-qemu.sh: QEMU exited after DTB restore; see $WORK/qemu_serial.txt" >&2
    fi
    exit 1
fi

if [ "$SHELL_MODE" = 1 ]; then
    set +e
    wait "$QEMU_PID"
    wait_rc=$?
    set -e
    if [ -n "${STREAM_PID:-}" ]; then
        kill "$STREAM_PID" 2>/dev/null || true
        wait "$STREAM_PID" 2>/dev/null || true
        STREAM_PID=""
    fi
    echo
    echo "QEMU exited ($wait_rc)."
    if [ "$DUMP_KLOG" = 1 ] && [ -s klog.txt ]; then
        echo "Kernel log: $WORK/klog.txt"
    fi
    exit "$wait_rc"
fi

sleep 3

if [ "$DUMP_KLOG" = 1 ]; then
    if [ -n "${STREAM_PID:-}" ]; then
        kill "$STREAM_PID" 2>/dev/null || true
        wait "$STREAM_PID" 2>/dev/null || true
        STREAM_PID=""
    fi
    python3 dump_klog.py qmon klog.bin klog.txt >/dev/null 2>&1 || true
fi

if [ "$FOREGROUND" = 0 ] && [ -s qemu_serial.txt ]; then
    echo
    echo "===== raw serial output ====="
    cat qemu_serial.txt
fi

echo
echo "Kernel $KERNEL_ID is running in QEMU."
echo "  QEMU PID    : $QEMU_PID"
echo "  serial log  : $WORK/qemu_serial.txt"
if [ "$DUMP_KLOG" = 1 ] && [ -s klog.txt ]; then
    echo "  kernel log  : $WORK/klog.txt"
fi
if [ "$DEBUG" = 1 ]; then
    echo "  interrupt log: $WORK/qemu_int.log"
fi

if [ -s klog.txt ]; then
    if grep -q "Start init base cspace" klog.txt; then
        echo "  status      : kernel reached user-space (sysmgr init)"
    elif grep -q "Kernel panic" klog.txt; then
        echo "  status      : KERNEL PANIC (see kernel log)" >&2
    fi
fi

if [ "$FOREGROUND" = 1 ]; then
    echo "  serial tail : tail -F $WORK/qemu_serial.txt"
    echo "  press Ctrl-C to stop."
    tail -n +1 -F qemu_serial.txt &
    TAIL_PID=$!
    set +e
    wait "$QEMU_PID"
    wait_rc=$?
    set -e
    exit "$wait_rc"
else
    echo "  stop with   : kill $QEMU_PID"
    trap - EXIT INT TERM HUP
    exit 0
fi
