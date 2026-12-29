#!/usr/bin/env python3
"""Repack an unpacked kernel tree for QEMU.

The selected kernel directory normally contains::

    boot.img
    boot/
        Core-2/
        rootfs/
        ramdisk/
        hardware.dtb
        hmbt_stub.bin
        elfloader.bin
    qemu/patches.py        optional, kernel-specific binary patches

``boot.img`` is used as the outer layout template: its CPIO metadata, names
and archive padding are preserved.  File contents come from the unpacked
``boot/`` tree.  The per-kernel ``qemu/patches.py`` may override files before
repacking; it must define ``apply(ctx)``.
"""
from __future__ import annotations

import argparse
import importlib.util
import os
import stat
import struct
import sys
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

HERE = Path(__file__).resolve().parent
SCRIPT_DIR = HERE.parent

if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import boot_img_unpack as unpack

CPIO_MAGICS = unpack.CPIO_MAGICS
CPIO_FIELDS = (
    "ino", "mode", "uid", "gid", "nlink", "mtime", "filesize",
    "devmajor", "devminor", "rdevmajor", "rdevminor", "namesize", "check",
)
ARCHIVE_ALIGN = 512
LOADER_ADDR = 0x50400000


class RepackError(RuntimeError):
    pass


@dataclass
class CpioEntry:
    header_pos: int
    data_pos: int
    header: bytes
    magic: bytes
    values: dict[str, int]
    name: str
    payload: bytes


@dataclass
class CpioArchive:
    magic: bytes
    entries: list[CpioEntry]
    trailer: CpioEntry
    file_align: int
    hex_upper: bool


def normalize_rel(value: str) -> str:
    parts = PurePosixPath(value).parts
    if not parts or any(part in ("", ".", "..") for part in parts):
        raise RepackError(f"invalid relative path: {value!r}")
    if PurePosixPath(value).is_absolute():
        raise RepackError(f"absolute path not allowed: {value!r}")
    return "/".join(parts)


class ProfileContext:
    """Interface passed to a kernel's qemu/patches.py."""

    def __init__(
        self,
        kernel_dir: Path,
        boot_dir: Path,
        work_dir: Path,
        profile_dir: Path | None,
        *,
        shell: bool,
        usb_root: bool,
        shell_delay: int,
    ) -> None:
        self.kernel_dir = kernel_dir
        self.boot_dir = boot_dir
        self.work_dir = work_dir
        self.profile_dir = profile_dir
        self.shell = shell
        self.usb_root = usb_root
        self.shell_delay = shell_delay
        self.overrides: dict[str, bytes] = {}

    def read(self, rel: str) -> bytes:
        key = normalize_rel(rel)
        if key in self.overrides:
            return self.overrides[key]
        path = self.boot_dir.joinpath(*PurePosixPath(key).parts)
        if not path.is_file():
            raise RepackError(f"resource file not found: {path}")
        return path.read_bytes()

    def override(self, rel: str, data: bytes) -> None:
        self.overrides[normalize_rel(rel)] = bytes(data)

    def read_profile_file(self, name: str) -> bytes:
        if self.profile_dir is None:
            raise RepackError("kernel has no qemu profile directory")
        path = self.profile_dir / name
        if not path.is_file():
            raise RepackError(f"profile file not found: {path}")
        return path.read_bytes()


def parse_cpio(data: bytes, label: str) -> CpioArchive:
    pos = 0
    entries: list[CpioEntry] = []
    trailer: CpioEntry | None = None
    magic = data[:6]
    if magic not in CPIO_MAGICS:
        raise RepackError(f"{label}: not a newc CPIO archive")
    field_bytes = data[6:110]
    if any(byte in b"ABCDEF" for byte in field_bytes):
        hex_upper = True
    elif any(byte in b"abcdef" for byte in field_bytes):
        hex_upper = False
    else:
        hex_upper = True

    while pos + 110 <= len(data):
        entry_magic = data[pos:pos + 6]
        if entry_magic not in CPIO_MAGICS:
            raise RepackError(f"{label}: bad CPIO magic at {pos:#x}")
        header = data[pos:pos + 110]
        values: dict[str, int] = {}
        for index, key in enumerate(CPIO_FIELDS):
            field = header[6 + index * 8:14 + index * 8]
            try:
                values[key] = int(field, 16)
            except ValueError as exc:
                raise RepackError(
                    f"{label}: invalid CPIO header field {key} at {pos:#x}"
                ) from exc

        namesize = values["namesize"]
        filesize = values["filesize"]
        if namesize < 1:
            raise RepackError(f"{label}: invalid CPIO name size at {pos:#x}")
        name_start = pos + 110
        name_end = name_start + namesize
        if name_end > len(data):
            raise RepackError(f"{label}: truncated CPIO name at {pos:#x}")
        try:
            name = data[name_start:name_end - 1].decode("utf-8")
        except UnicodeDecodeError as exc:
            raise RepackError(
                f"{label}: non-UTF-8 CPIO name at {pos:#x}"
            ) from exc

        data_start = (name_end + 3) & ~3
        data_end = data_start + filesize
        if data_end > len(data):
            raise RepackError(
                f"{label}: truncated CPIO data for {name!r}"
            )
        entry = CpioEntry(
            header_pos=pos,
            data_pos=data_start,
            header=header,
            magic=entry_magic,
            values=values,
            name=name,
            payload=data[data_start:data_end],
        )
        if name == "TRAILER!!!":
            trailer = entry
            break
        entries.append(entry)
        pos = (data_end + 3) & ~3

    if trailer is None:
        raise RepackError(f"{label}: CPIO trailer not found")

    all_eight_aligned = (
        bool(entries)
        and all(entry.data_pos % 8 == 0 for entry in entries)
        and all(entry.values["filesize"] % 8 == 0 for entry in entries)
    )
    return CpioArchive(
        magic=magic,
        entries=entries,
        trailer=trailer,
        file_align=8 if all_eight_aligned else 4,
        hex_upper=hex_upper,
    )


def format_field(value: int, upper: bool) -> bytes:
    return (f"{value:08X}" if upper else f"{value:08x}").encode("ascii")


def header_bytes(
    magic: bytes, values: dict[str, int], upper: bool
) -> bytes:
    return magic + b"".join(
        format_field(values[key], upper) for key in CPIO_FIELDS
    )


def join_prefix(prefix: str, parts: tuple[str, ...]) -> str:
    if prefix:
        return prefix + "/" + "/".join(parts)
    return "/".join(parts)


def write_record(
    out: bytearray,
    header: bytes,
    name: str,
    data: bytes,
) -> None:
    name_bytes = name.encode("utf-8")
    out.extend(header)
    out.extend(name_bytes)
    out.extend(b"\0")
    out.extend(b"\0" * ((-len(out)) % 4))
    out.extend(data)
    out.extend(b"\0" * ((-len(out)) % 4))


def aligned_extra_name(name: str, record_start: int, file_align: int) -> str:
    if file_align != 8:
        return name
    probe = name
    while True:
        namesize = len(probe.encode("utf-8")) + 1
        data_start = (record_start + 110 + namesize + 3) & ~3
        if data_start % 8 == 0:
            return probe
        probe += "_"


def mode_type(mode: int) -> int:
    return stat.S_IFMT(mode)


def build_archive(
    template: CpioArchive,
    tree_root: Path,
    prefix: str,
    ctx: ProfileContext,
    consumed: set[Path],
    skip_subtrees: set[Path],
    label: str,
) -> bytes:
    out = bytearray()
    max_ino = max((entry.values["ino"] for entry in template.entries), default=0)
    next_ino = max_ino + 1
    dir_names: dict[tuple[str, ...], str] = {}
    for entry in template.entries:
        if mode_type(entry.values["mode"]) == stat.S_IFDIR:
            parts = tuple(
                unpack.split_safe(
                    entry.name, label, strip_trailing_underscores=True
                )
            )
            if parts:
                dir_names[parts] = entry.name

    for entry in template.entries:
        values = dict(entry.values)
        parts = tuple(
            unpack.split_safe(
                entry.name, label, strip_trailing_underscores=True
            )
        )
        file_type = mode_type(values["mode"])
        data = b""

        if not parts:
            # The archive root entry (usually ".").
            if file_type != stat.S_IFDIR:
                raise RepackError(
                    f"{label}: non-directory root entry {entry.name!r}"
                )
        else:
            tree_path = tree_root.joinpath(*parts)
            rel = join_prefix(prefix, parts)

            if file_type == stat.S_IFDIR:
                if not tree_path.is_dir():
                    raise RepackError(
                        f"{label}: directory not found for {entry.name!r}: "
                        f"{tree_path}"
                    )
                consumed.add(tree_path)
            elif file_type == stat.S_IFLNK:
                if not tree_path.is_symlink():
                    raise RepackError(
                        f"{label}: symlink not found for {entry.name!r}: "
                        f"{tree_path}"
                    )
                data = os.fsencode(os.readlink(str(tree_path)))
                consumed.add(tree_path)
            elif file_type == stat.S_IFREG:
                nested = entry.payload.startswith(CPIO_MAGICS)
                nested_dir: Path | None = None
                if nested:
                    nested_name = unpack.nested_container_dir_name(parts[-1])
                    nested_dir = tree_root.joinpath(*parts[:-1], nested_name)
                    if nested_dir.is_dir():
                        skip_subtrees.add(nested_dir)
                    if tree_path.exists() or tree_path.is_symlink():
                        consumed.add(tree_path)

                if rel in ctx.overrides:
                    data = ctx.overrides[rel]
                    if tree_path.exists() or tree_path.is_symlink():
                        consumed.add(tree_path)
                elif nested and nested_dir is not None and nested_dir.is_dir():
                    nested_template = parse_cpio(
                        entry.payload, f"{label}: {parts[-1]}"
                    )
                    nested_parts = parts[:-1] + (nested_dir.name,)
                    data = build_archive(
                        nested_template,
                        nested_dir,
                        join_prefix(prefix, nested_parts),
                        ctx,
                        consumed,
                        skip_subtrees,
                        f"{label}: {nested_dir.name}",
                    )
                elif tree_path.is_file():
                    data = tree_path.read_bytes()
                    consumed.add(tree_path)
                else:
                    raise RepackError(
                        f"{label}: file not found for {entry.name!r}: "
                        f"{tree_path}"
                    )
            else:
                # Preserve special entries that have no filesystem
                # representation in the unpacked tree.
                data = entry.payload

        if file_type == stat.S_IFREG and template.file_align == 8:
            data += b"\0" * ((-len(data)) % 8)

        values["filesize"] = len(data)
        header = bytearray(entry.header)
        if values["filesize"] != entry.values["filesize"]:
            offset = 6 + CPIO_FIELDS.index("filesize") * 8
            header[offset:offset + 8] = format_field(
                values["filesize"], template.hex_upper
            )
        if entry.magic == b"070702" and data != entry.payload:
            values["check"] = sum(data) & 0xFFFFFFFF
            offset = 6 + CPIO_FIELDS.index("check") * 8
            header[offset:offset + 8] = format_field(
                values["check"], template.hex_upper
            )
        write_record(out, bytes(header), entry.name, data)

    def add_extra(path: Path) -> None:
        if path in skip_subtrees:
            return
        st = path.lstat()
        is_dir = stat.S_ISDIR(st.st_mode)
        is_link = stat.S_ISLNK(st.st_mode)
        is_reg = stat.S_ISREG(st.st_mode)

        if path in consumed:
            if is_dir:
                for child in sorted(path.iterdir(), key=lambda item: item.name):
                    add_extra(child)
            return

        if is_dir:
            data = b""
            mode = stat.S_IFDIR | (st.st_mode & 0o777)
            nlink = 2
        elif is_link:
            data = os.fsencode(os.readlink(str(path)))
            mode = stat.S_IFLNK | (st.st_mode & 0o777)
            nlink = 1
        elif is_reg:
            parts = path.relative_to(tree_root).parts
            rel = join_prefix(prefix, parts)
            data = ctx.overrides.get(rel, path.read_bytes())
            if template.file_align == 8:
                data += b"\0" * ((-len(data)) % 8)
            mode = stat.S_IFREG | (st.st_mode & 0o777)
            nlink = 1
        else:
            return

        nonlocal next_ino
        ino = next_ino
        next_ino += 1
        parts = path.relative_to(tree_root).parts
        parent_parts = parts[:-1]
        name = "/".join(parts)
        for length in range(len(parent_parts), 0, -1):
            key = tuple(parent_parts[:length])
            if key in dir_names:
                remainder = parent_parts[length:] + (parts[-1],)
                name = dir_names[key] + "/" + "/".join(remainder)
                break
        if not is_dir:
            name = aligned_extra_name(name, len(out), template.file_align)
        name_bytes = name.encode("utf-8")
        values = {
            "ino": ino,
            "mode": mode,
            "uid": 0,
            "gid": 0,
            "nlink": nlink,
            "mtime": int(st.st_mtime),
            "filesize": len(data),
            "devmajor": 0,
            "devminor": 0,
            "rdevmajor": 0,
            "rdevminor": 0,
            "namesize": len(name_bytes) + 1,
            "check": sum(data) & 0xFFFFFFFF if template.magic == b"070702" else 0,
        }
        header = header_bytes(template.magic, values, template.hex_upper)
        write_record(out, header, name, data)
        consumed.add(path)
        if is_dir:
            for child in sorted(path.iterdir(), key=lambda item: item.name):
                add_extra(child)

    if tree_root.is_dir():
        for child in sorted(tree_root.iterdir(), key=lambda item: item.name):
            add_extra(child)

    trailer_name = template.trailer.name
    write_record(out, template.trailer.header, trailer_name, b"")
    out.extend(b"\0" * ((-len(out)) % ARCHIVE_ALIGN))
    return bytes(out)


def load_profile(kernel_dir: Path) -> tuple[object | None, Path | None]:
    profile_dir = kernel_dir / "qemu"
    profile_path = profile_dir / "patches.py"
    if not profile_path.is_file():
        return None, None
    spec = importlib.util.spec_from_file_location(
        "hongmeng_kernel_qemu_patches", str(profile_path)
    )
    if spec is None or spec.loader is None:
        raise RepackError(f"cannot load kernel patch profile: {profile_path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    if not hasattr(module, "apply"):
        raise RepackError(
            f"{profile_path}: missing apply(ctx) function"
        )
    return module, profile_dir


def read_cmdline(raw: bytes) -> str:
    if len(raw) < 0x41:
        raise RepackError("boot.img is too small for a command line")
    end = raw.find(b"\0", 0x40)
    if end < 0:
        raise RepackError("boot.img command line is not NUL-terminated")
    try:
        return raw[0x40:end].decode("utf-8")
    except UnicodeDecodeError as exc:
        raise RepackError("boot.img command line is not UTF-8") from exc


def run(args: argparse.Namespace) -> None:
    kernel_dir = Path(args.kernel).resolve()
    boot_img = kernel_dir / "boot.img"
    boot_dir = kernel_dir / "boot"
    work_dir = Path(args.work).resolve()

    if not boot_img.is_file():
        raise RepackError(f"boot.img not found: {boot_img}")
    if not boot_dir.is_dir():
        raise RepackError(f"unpacked boot directory not found: {boot_dir}")
    work_dir.mkdir(parents=True, exist_ok=True)

    raw = boot_img.read_bytes()
    original_boot = unpack.parse_boot_image(raw)
    original_hmbt = unpack.parse_hmbt(original_boot.hmbt)
    original_core = parse_cpio(original_hmbt.core_cpio, "Core-2 CPIO")
    original_rootfs = parse_cpio(original_hmbt.rootfs_cpio, "rootfs CPIO")
    original_ramdisk = parse_cpio(
        original_boot.ramdisk_cpio, "ramdisk CPIO"
    )

    profile, profile_dir = load_profile(kernel_dir)
    ctx = ProfileContext(
        kernel_dir=kernel_dir,
        boot_dir=boot_dir,
        work_dir=work_dir,
        profile_dir=profile_dir,
        shell=args.shell,
        usb_root=args.usb_root,
        shell_delay=args.shell_delay,
    )
    if profile is not None:
        try:
            profile.apply(ctx)
        except RepackError:
            raise
        except Exception as exc:
            raise RepackError(
                f"kernel patch profile failed: {exc}"
            ) from exc
    else:
        print(f"warning: no kernel patch profile at {kernel_dir / 'qemu' / 'patches.py'}")

    consumed: set[Path] = set()
    skip_subtrees: set[Path] = set()
    core = build_archive(
        original_core,
        boot_dir / "Core-2",
        "Core-2",
        ctx,
        consumed,
        skip_subtrees,
        "Core-2 CPIO",
    )
    rootfs = build_archive(
        original_rootfs,
        boot_dir / "rootfs",
        "rootfs",
        ctx,
        consumed,
        skip_subtrees,
        "rootfs CPIO",
    )
    ramdisk = build_archive(
        original_ramdisk,
        boot_dir / "ramdisk",
        "ramdisk",
        ctx,
        consumed,
        skip_subtrees,
        "ramdisk CPIO",
    )

    elfloader = ctx.read("elfloader.bin")
    stub = bytearray(ctx.read("hmbt_stub.bin"))
    if len(stub) < 0xC0 or stub[8:12] != b"HMBT":
        raise RepackError("hmbt_stub.bin is not a valid HMBT header")
    struct.pack_into("<I", stub, 0xB4, len(core))
    struct.pack_into("<I", stub, 0xB8, len(elfloader))
    struct.pack_into("<I", stub, 0xBC, len(rootfs))
    hmbt = bytes(stub) + core + rootfs + elfloader
    # Validate the rebuilt structure before writing it out.
    unpack.parse_hmbt(hmbt)

    (work_dir / "Core-2.cpio").write_bytes(core)
    (work_dir / "rootfs.cpio").write_bytes(rootfs)
    (work_dir / "ramdisk.cpio").write_bytes(ramdisk)
    (work_dir / "hmbt.bin").write_bytes(hmbt)

    hardware_dtb = ctx.read("hardware.dtb")
    (work_dir / "boot_dtb_patched.dtb").write_bytes(hardware_dtb)
    (work_dir / "cmdline.txt").write_text(
        read_cmdline(raw), encoding="utf-8"
    )
    (work_dir / "tramp2.bin").write_bytes(
        struct.pack("<IIQ", 0x58000050, 0xd61f0200, LOADER_ADDR)
    )

    print(
        "repacked: "
        f"Core-2.cpio={len(core)} rootfs.cpio={len(rootfs)} "
        f"ramdisk.cpio={len(ramdisk)} hmbt.bin={len(hmbt)}"
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Repack an unpacked kernel tree for QEMU.  The selected kernel's "
            "qemu/patches.py is loaded when present."
        )
    )
    parser.add_argument("--kernel", required=True, help="kernel resource directory")
    parser.add_argument("--work", required=True, help="output work directory")
    parser.add_argument(
        "--shell", action="store_true",
        help="apply the kernel's interactive-shell patches",
    )
    parser.add_argument(
        "--usb-root", action="store_true",
        help="apply patches for a USB root filesystem",
    )
    parser.add_argument(
        "--shell-delay", type=int, default=20,
        help="boot delay passed to the kernel shell patch (default: 20)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        run(args)
    except RepackError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except OSError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
