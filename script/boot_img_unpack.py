#!/usr/bin/env python3
"""Unpack a K7 HarmonyOS boot.img into the current directory.

The resulting layout is::

    hmbt_stub.bin
    elfloader.bin
    hardware.dtb
    Core-2.cpio       -> Core-2/
    rootfs.cpio       -> rootfs/
    Core-2/uapps.cpio -> Core-2/uapps/
    ramdisk.cpio      -> ramdisk/

The output directory is always the caller's current working directory.  The
only Python dependency is the standard library.
"""
from __future__ import annotations

import argparse
import os
import shutil
import stat
import sys
import tempfile
import time
import zlib
from collections import deque
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

BOOT_MAGIC = b"HARMONY!"
KERNEL_OFFSET = 0x800
RAMDISK_ALIGN = 0x800
HMBT_HEADER_SIZE = 0xD0
CPIO_MAGICS = (b"070701", b"070702")
HMBT_MAGIC = b"HMBT"


class UnpackError(RuntimeError):
    """Raised when the input is not a supported K7 boot image."""


@dataclass
class BootImage:
    hmbt: bytes
    ramdisk_cpio: bytes
    hardware_dtb: bytes | None


@dataclass
class HmbtImage:
    stub: bytes
    core_cpio: bytes
    rootfs_cpio: bytes
    elfloader: bytes


@dataclass
class CpioStats:
    entries: int = 0
    dirs: int = 0
    files: int = 0
    symlinks: int = 0
    hardlinks: int = 0
    skipped: int = 0


def u32le(data: bytes, offset: int) -> int:
    if offset + 4 > len(data):
        raise UnpackError(f"truncated u32 at {offset:#x}")
    return int.from_bytes(data[offset:offset + 4], "little")


def u32be(data: bytes, offset: int) -> int:
    if offset + 4 > len(data):
        raise UnpackError(f"truncated u32 at {offset:#x}")
    return int.from_bytes(data[offset:offset + 4], "big")


def align_up(value: int, alignment: int) -> int:
    return (value + alignment - 1) & ~(alignment - 1)


def decompress_gzip(data: bytes, label: str, expected_size: int | None = None) -> bytes:
    if len(data) < 10 or data[:2] != b"\x1f\x8b":
        raise UnpackError(f"{label}: gzip magic not found")
    dec = zlib.decompressobj(16 + zlib.MAX_WBITS)
    try:
        out = dec.decompress(data)
        out += dec.flush()
    except zlib.error as exc:
        raise UnpackError(f"{label}: gzip decompression failed: {exc}") from exc
    if not dec.eof:
        raise UnpackError(f"{label}: truncated gzip stream")
    consumed = len(data) - len(dec.unused_data)
    if expected_size is not None and consumed != expected_size:
        raise UnpackError(
            f"{label}: compressed size mismatch "
            f"(header={expected_size:#x}, stream={consumed:#x})"
        )
    return out


def find_fdt(image: bytes, start: int) -> tuple[int, int] | None:
    pos = start
    while True:
        pos = image.find(b"\xd0\x0d\xfe\xed", pos)
        if pos < 0:
            return None
        if pos + 8 <= len(image):
            total = u32be(image, pos + 4)
            if 40 <= total <= len(image) - pos:
                return pos, total
        pos += 1


def parse_boot_image(raw: bytes) -> BootImage:
    if len(raw) < 0x40:
        raise UnpackError("boot.img is too small")
    if raw[:8] != BOOT_MAGIC:
        raise UnpackError("unsupported boot image: expected HARMONY! magic")

    kernel_size = u32le(raw, 0x08)
    if kernel_size <= 0:
        raise UnpackError("invalid kernel compressed size")
    if KERNEL_OFFSET + kernel_size > len(raw):
        raise UnpackError("kernel area extends past end of boot.img")
    if raw[KERNEL_OFFSET:KERNEL_OFFSET + 2] != b"\x1f\x8b":
        raise UnpackError(
            f"kernel gzip not found at expected offset {KERNEL_OFFSET:#x}"
        )

    hmbt = decompress_gzip(
        raw[KERNEL_OFFSET:KERNEL_OFFSET + kernel_size],
        "kernel",
        kernel_size,
    )

    ramdisk_offset = align_up(KERNEL_OFFSET + kernel_size, RAMDISK_ALIGN)
    if (
        ramdisk_offset + 2 > len(raw)
        or raw[ramdisk_offset:ramdisk_offset + 2] != b"\x1f\x8b"
    ):
        raise UnpackError(
            f"ramdisk gzip not found at computed offset {ramdisk_offset:#x}"
        )
    ramdisk_size = u32le(raw, 0x10)
    if ramdisk_size <= 0 or ramdisk_offset + ramdisk_size > len(raw):
        raise UnpackError("invalid ramdisk compressed size")
    ramdisk_cpio = decompress_gzip(
        raw[ramdisk_offset:ramdisk_offset + ramdisk_size],
        "vendor ramdisk",
        ramdisk_size,
    )
    if not ramdisk_cpio.startswith(CPIO_MAGICS):
        raise UnpackError("vendor ramdisk is not a newc CPIO archive")

    hardware_dtb = None
    dtb_hit = find_fdt(raw, ramdisk_offset + ramdisk_size)
    if dtb_hit is not None:
        dtb_offset, dtb_size = dtb_hit
        hardware_dtb = raw[dtb_offset:dtb_offset + dtb_size]

    return BootImage(
        hmbt=hmbt,
        ramdisk_cpio=ramdisk_cpio,
        hardware_dtb=hardware_dtb,
    )


def parse_hmbt(hmbt: bytes) -> HmbtImage:
    if len(hmbt) < HMBT_HEADER_SIZE:
        raise UnpackError("HMBT payload is too small")
    if hmbt[8:12] != HMBT_MAGIC:
        raise UnpackError("HMBT magic not found at payload offset 0x8")

    core_size = u32le(hmbt, 0xB4)
    elfloader_size = u32le(hmbt, 0xB8)
    rootfs_size = u32le(hmbt, 0xBC)

    core_offset = HMBT_HEADER_SIZE
    rootfs_offset = core_offset + core_size
    elfloader_offset = rootfs_offset + rootfs_size
    total = elfloader_offset + elfloader_size
    if total != len(hmbt):
        raise UnpackError(
            "HMBT region sizes do not describe the payload "
            f"(computed={total:#x}, actual={len(hmbt):#x})"
        )

    core_cpio = hmbt[core_offset:rootfs_offset]
    rootfs_cpio = hmbt[rootfs_offset:elfloader_offset]
    elfloader = hmbt[elfloader_offset:total]
    if not core_cpio.startswith(CPIO_MAGICS):
        raise UnpackError("Core-2 region is not a newc CPIO archive")
    if not rootfs_cpio.startswith(CPIO_MAGICS):
        raise UnpackError("rootfs region is not a newc CPIO archive")

    return HmbtImage(
        stub=hmbt[:HMBT_HEADER_SIZE],
        core_cpio=core_cpio,
        rootfs_cpio=rootfs_cpio,
        elfloader=elfloader,
    )


def iter_cpio(data: bytes, label: str):
    """Yield (header_dict, name, payload) for a newc CPIO archive."""
    pos = 0
    while pos + 110 <= len(data):
        if data[pos:pos + 6] not in CPIO_MAGICS:
            raise UnpackError(f"{label}: bad CPIO magic at {pos:#x}")
        header = data[pos:pos + 110]
        names = (
            "ino", "mode", "uid", "gid", "nlink", "mtime", "filesize",
            "devmajor", "devminor", "rdevmajor", "rdevminor", "namesize",
            "check",
        )
        values = {}
        for i, key in enumerate(names):
            field = header[6 + i * 8:14 + i * 8]
            try:
                values[key] = int(field, 16)
            except ValueError as exc:
                raise UnpackError(
                    f"{label}: invalid CPIO header field {key} at {pos:#x}"
                ) from exc

        namesize = values["namesize"]
        if namesize < 1:
            raise UnpackError(f"{label}: invalid CPIO name size at {pos:#x}")
        name_start = pos + 110
        name_end = name_start + namesize
        if name_end > len(data):
            raise UnpackError(f"{label}: truncated CPIO name at {pos:#x}")
        try:
            name = data[name_start:name_end - 1].decode("utf-8")
        except UnicodeDecodeError as exc:
            raise UnpackError(f"{label}: non-UTF-8 CPIO name at {pos:#x}") from exc

        data_start = (name_end + 3) & ~3
        data_end = data_start + values["filesize"]
        if data_end > len(data):
            raise UnpackError(f"{label}: truncated CPIO data for {name!r}")
        yield values, name, data[data_start:data_end]
        if name == "TRAILER!!!":
            return
        pos = (data_end + 3) & ~3

    raise UnpackError(f"{label}: CPIO trailer not found")


def split_safe(
    name: str,
    label: str,
    *,
    strip_trailing_underscores: bool = False,
) -> list[str]:
    path = PurePosixPath(name)
    if path.is_absolute():
        raise UnpackError(f"{label}: absolute CPIO path not allowed: {name!r}")
    parts = []
    for part in path.parts:
        if part in ("", "."):
            continue
        if strip_trailing_underscores:
            # Core-2 CPIO pads names with trailing underscores.  Remove that
            # padding, then validate the resulting component again.
            part = part.rstrip("_") or part
        if (
            part in (".", "..")
            or "/" in part
            or "\\" in part
            or "\x00" in part
        ):
            raise UnpackError(f"{label}: unsafe CPIO path: {name!r}")
        parts.append(part)
    return parts


def ensure_inside(root: Path, path: Path) -> None:
    root_resolved = root.resolve()
    parent_resolved = path.parent.resolve(strict=False)
    try:
        common = Path(os.path.commonpath([str(root_resolved), str(parent_resolved)]))
    except ValueError as exc:
        raise UnpackError(f"path escapes output directory: {path}") from exc
    if common != root_resolved:
        raise UnpackError(f"path escapes output directory: {path}")


def extract_cpio(
    data: bytes,
    dest: Path,
    label: str,
    on_file=None,
) -> CpioStats:
    stats = CpioStats()
    dest.mkdir(parents=True, exist_ok=True)
    deferred_dirs: list[tuple[Path, int, int]] = []
    hardlink_first: dict[tuple[int, int, int], Path] = {}
    now = int(time.time())

    for values, raw_name, payload in iter_cpio(data, label):
        if raw_name == "TRAILER!!!":
            break

        parts = split_safe(raw_name, label, strip_trailing_underscores=True)
        if not parts:
            continue

        out_path = dest.joinpath(*parts)
        ensure_inside(dest, out_path)
        file_type = stat.S_IFMT(values["mode"])
        mode = values["mode"] & 0o777
        mtime = values["mtime"] or now
        stats.entries += 1

        if file_type == stat.S_IFDIR:
            if out_path.exists() and not out_path.is_dir():
                raise UnpackError(f"{label}: directory/file conflict at {raw_name!r}")
            out_path.mkdir(parents=True, exist_ok=True)
            deferred_dirs.append((out_path, mode or 0o755, mtime))
            stats.dirs += 1
            continue

        if file_type == stat.S_IFLNK:
            target = payload.decode("utf-8", errors="surrogateescape")
            stats.symlinks += 1
            out_path.parent.mkdir(parents=True, exist_ok=True)
            ensure_inside(dest, out_path)
            if out_path.is_dir() and not out_path.is_symlink():
                raise UnpackError(
                    f"{label}: symlink/directory conflict at {raw_name!r}"
                )
            if out_path.exists() or out_path.is_symlink():
                out_path.unlink()
            os.symlink(target, out_path)
            continue

        if file_type == stat.S_IFREG:
            inode_key = (values["devmajor"], values["devminor"], values["ino"])
            out_path.parent.mkdir(parents=True, exist_ok=True)
            ensure_inside(dest, out_path)
            if values["nlink"] > 1 and values["filesize"] == 0:
                first = hardlink_first.get(inode_key)
                if first is not None and first.exists():
                    if out_path.is_dir() and not out_path.is_symlink():
                        raise UnpackError(
                            f"{label}: hardlink/directory conflict at {raw_name!r}"
                        )
                    if out_path.exists() or out_path.is_symlink():
                        out_path.unlink()
                    os.link(first, out_path)
                    stats.hardlinks += 1
                    stats.files += 1
                    if on_file is not None:
                        on_file(out_path)
                    continue

            if out_path.is_dir() and not out_path.is_symlink():
                raise UnpackError(f"{label}: file/directory conflict at {raw_name!r}")
            if out_path.is_symlink():
                out_path.unlink()
            out_path.write_bytes(payload)
            if mode:
                os.chmod(out_path, mode)
            try:
                os.utime(out_path, (mtime, mtime))
            except OSError:
                pass
            if values["nlink"] > 1:
                hardlink_first[inode_key] = out_path
            stats.files += 1
            if on_file is not None:
                on_file(out_path)
            continue

        # Device nodes are intentionally not materialized.  K7 images do not
        # contain them.
        stats.skipped += 1

    for path, mode, mtime in sorted(
        deferred_dirs, key=lambda x: len(x[0].parts), reverse=True
    ):
        try:
            os.chmod(path, mode)
        except OSError:
            pass
        try:
            os.utime(path, (mtime, mtime))
        except OSError:
            pass

    return stats


def entry_exists(path: Path) -> bool:
    return path.exists() or path.is_symlink()


def remove_entry(path: Path) -> None:
    if path.is_symlink() or path.is_file():
        path.unlink()
    elif path.is_dir():
        shutil.rmtree(path)


def nested_container_dir_name(filename: str) -> str:
    """Derive the sibling extraction directory from a nested CPIO name."""
    base = filename.rstrip("_")
    if base.lower().endswith(".cpio"):
        base = base[:-5].rstrip("_")
    if not base or base in (".", ".."):
        raise UnpackError(f"cannot derive a directory name from {filename!r}")
    if base == filename:
        base += ".unpacked"
    return base


def extract_cpio_containers(
    paths: list[Path],
    root: Path,
    results: list[tuple[Path, Path, CpioStats]],
) -> None:
    """Recursively extract every CPIO found among already-written files.

    Detection is by CPIO magic on the extracted file.  Work is held in an
    explicit queue, so there is no artificial nesting-depth limit and no
    dependency on Python recursion depth.
    """
    pending: deque[Path] = deque()
    processed: set[Path] = set()

    def schedule(path: Path) -> None:
        if path.is_symlink() or not path.is_file():
            return
        resolved = path.resolve()
        if resolved in processed:
            return
        try:
            with path.open("rb") as f:
                head = f.read(6)
        except OSError:
            return
        if head in CPIO_MAGICS:
            processed.add(resolved)
            pending.append(resolved)

    for path in paths:
        schedule(path)

    while pending:
        path = pending.popleft()
        dest = (path.parent / nested_container_dir_name(path.name)).resolve()
        ensure_inside(root, dest)
        if dest.exists():
            raise UnpackError(f"CPIO extraction path already exists: {dest}")
        stats = extract_cpio(
            path.read_bytes(),
            dest,
            f"CPIO {path.name}",
            on_file=schedule,
        )
        results.append((path, dest, stats))


def install_outputs(stage: Path, cwd: Path, force: bool) -> list[str]:
    """Move top-level stage entries into cwd, preserving unrelated files."""
    entries = sorted(stage.iterdir(), key=lambda p: p.name)
    names = [entry.name for entry in entries]
    conflicts = [name for name in names if entry_exists(cwd / name)]
    if conflicts and not force:
        raise UnpackError(
            "refusing to overwrite existing output in the current directory: "
            + ", ".join(conflicts)
            + "\nuse --force to replace them"
        )

    backup: Path | None = None
    installed: list[str] = []
    moved_old: list[str] = []

    try:
        if conflicts:
            backup = Path(tempfile.mkdtemp(
                prefix=".boot-img-unpack-backup-", dir=str(cwd)
            ))
            for name in conflicts:
                (cwd / name).rename(backup / name)
                moved_old.append(name)

        for entry in entries:
            if entry_exists(cwd / entry.name):
                raise UnpackError(
                    f"output appeared while installing: {cwd / entry.name}"
                )
            entry.rename(cwd / entry.name)
            installed.append(entry.name)
    except Exception:
        for name in installed:
            remove_entry(cwd / name)
        if backup is not None:
            for name in moved_old:
                (backup / name).rename(cwd / name)
        raise
    finally:
        if backup is not None and backup.exists():
            shutil.rmtree(backup, ignore_errors=True)

    return names


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="boot-img-unpack.sh",
        description=(
            "Unpack a K7 HarmonyOS boot.img into the current directory.\n"
            "CPIO containers are retained; top-level xxx.cpio unpacks to xxx/,\n"
            "and nested containers are unpacked inside their parent directory.\n"
            "Nested CPIOs are detected by their 070701/070702 magic, not by name.\n"
            "Trailing underscores are stripped from extracted member names.\n"
            "The input boot.img and outer gzip/HMBT containers are not retained."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="Default input: ./boot.img in the current directory.",
    )
    parser.add_argument(
        "boot_img",
        nargs="?",
        help="path to boot.img (default: ./boot.img)",
    )
    parser.add_argument(
        "-f", "--force",
        action="store_true",
        help="replace existing top-level outputs in the current directory",
    )
    parser.add_argument(
        "-q", "--quiet",
        action="store_true",
        help="suppress progress output",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    cwd = Path.cwd().resolve()
    try:
        if cwd == Path("/"):
            raise UnpackError("refusing to unpack directly into /")

        source = (
            Path(args.boot_img).expanduser() if args.boot_img
            else cwd / "boot.img"
        )
        source = source.resolve()
        if not source.is_file():
            raise UnpackError(f"input boot image not found: {source}")

        raw = source.read_bytes()
        boot = parse_boot_image(raw)
        hmbt = parse_hmbt(boot.hmbt)

        stage = Path(tempfile.mkdtemp(
            prefix=".boot-img-unpack-", dir=str(cwd)
        ))
        os.chmod(stage, 0o755)

        try:
            if not args.quiet:
                print(f"source: {source}")
                print(f"output: {cwd}")

            top_level = {
                "hmbt_stub.bin": hmbt.stub,
                "elfloader.bin": hmbt.elfloader,
                "Core-2.cpio": hmbt.core_cpio,
                "rootfs.cpio": hmbt.rootfs_cpio,
                "ramdisk.cpio": boot.ramdisk_cpio,
            }
            if boot.hardware_dtb is not None:
                top_level["hardware.dtb"] = boot.hardware_dtb
            for name, data in top_level.items():
                (stage / name).write_bytes(data)
                os.chmod(stage / name, 0o644)

            # Recursive container extraction: inspect each output file after it
            # has been written.  A CPIO is unpacked next to itself, and every
            # file emitted by that CPIO is inspected again.
            extracted: list[tuple[Path, Path, CpioStats]] = []
            extract_cpio_containers(
                sorted(
                    (p for p in stage.iterdir() if p.is_file()),
                    key=lambda p: p.name,
                ),
                stage.resolve(),
                extracted,
            )

            summary_lines = [
                f"CPIO {src.relative_to(stage)} -> {dst.relative_to(stage)} "
                f"({stats.files} files, {stats.symlinks} symlinks)"
                for src, dst, stats in sorted(
                    extracted, key=lambda item: str(item[1].relative_to(stage))
                )
            ]

            install_outputs(stage, cwd, args.force)

            if not args.quiet:
                for line in summary_lines:
                    print(line)
                print(f"done: {cwd}")
            return 0
        finally:
            if stage.exists():
                shutil.rmtree(stage, ignore_errors=True)
    except UnpackError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except OSError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
