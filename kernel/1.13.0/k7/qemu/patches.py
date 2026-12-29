"""QEMU binary patches for the K7 (1.13.0/k7) kernel image.

This file is loaded only when QEMU is started with ``--kernel 1.13.0/k7``.
Every patch checks the instruction it expects before changing it, so the same
profile cannot silently modify a different kernel image.
"""
from __future__ import annotations

import hashlib
import struct

import fdt

PMOC_HEADER = 0x12
NANOSLEEP_DELAY_CALL = 0x300A4
NANOSLEEP_DELAY_CALL_OLD = 0xF0FFFEC2
NANOSLEEP_DELAY_CALL_NEW = 0x17FFF4C7
NANOSLEEP_DELAY_CAVE = 0x2D3C0
NANOSLEEP_DELAY_CAVE_OLD = 0x2A1303E0


def _u32(data: bytearray, offset: int, what: str) -> int:
    if offset < 0 or offset + 4 > len(data):
        raise RuntimeError(f"{what}: patch offset {offset:#x} is out of range")
    return struct.unpack_from("<I", data, offset)[0]


def _expect(data: bytearray, offset: int, expected: int, what: str) -> None:
    got = _u32(data, offset, what)
    if got != expected:
        raise RuntimeError(
            f"{what}: unexpected instruction at {offset:#x}: "
            f"got {got:#010x}, expected {expected:#010x}"
        )


def _put(data: bytearray, offset: int, value: int, what: str) -> None:
    if offset < 0 or offset + 4 > len(data):
        raise RuntimeError(f"{what}: patch offset {offset:#x} is out of range")
    struct.pack_into("<I", data, offset, value)


def _put_pair(
    data: bytearray,
    offset: int,
    expected_first: int,
    new_first: int,
    new_second: int,
    what: str,
) -> None:
    _expect(data, offset, expected_first, what)
    _put(data, offset, new_first, what)
    _put(data, offset + 4, new_second, what)


def _patch_elfloader(data: bytes) -> bytes:
    e = bytearray(data)
    what = "K7 elfloader"

    # SMC -> HVC (QEMU has no EL3).
    _expect(e, 0x4120, 0xD4000003, what)
    _put(e, 0x4120, 0xD4000002, what)
    _expect(e, 0x4168, 0xD4000003, what)
    _put(e, 0x4168, 0xD4000002, what)

    # Shift the physical window by +0x50000000.
    _expect(e, 0xD97C, 0x52A0010B, what)
    _put(e, 0xD97C, 0x52AA010B, what)
    _expect(e, 0xD984, 0x52A2000D, what)
    _put(e, 0xD984, 0x52AC000D, what)
    _expect(e, 0xD9FC, 0x52A00100, what)
    _put(e, 0xD9FC, 0x52AA0100, what)
    _expect(e, 0xDA00, 0x52A20001, what)
    _put(e, 0xDA00, 0x52AC0001, what)

    # All mov w?, #0xd000000 (metadata floor) -> #0x5d000000.
    for offset in range(0, len(e) - 4, 4):
        value = struct.unpack_from("<I", e, offset)[0]
        if (
            (value & 0xFF800000) == 0x52800000
            and ((value >> 5) & 0xFFFF) == 0xD00
            and ((value >> 21) & 3) == 1
        ):
            e[offset:offset + 4] = struct.pack(
                "<I", 0x52ABA000 | (value & 0x1F)
            )

    # Layout base 0x5e00000 -> 0x55e00000.
    _expect(e, 0x8C6C, 0x52A0BD0A, what)
    _put(e, 0x8C6C, 0x52AABD0A, what)
    _expect(e, 0x8C64, 0xF102F15F, what)
    _put(e, 0x8C64, 0xF10ABD5F, what)
    _expect(e, 0x9E8C, 0xF2BF4409, what)
    _put(e, 0x9E8C, 0xF2BF4D09, what)
    _expect(e, 0x9E94, 0x52A2000B, what)
    _put(e, 0x9E94, 0x52AC000B, what)
    _expect(e, 0x9E78, 0xF100B91F, what)
    _put(e, 0x9E78, 0xF10AB11F, what)

    # Relocate the high (64-bit) bank from [0x810000000,0x816000000)
    # into QEMU low RAM [0x70000000,0x76000000).
    nop = 0xD503201F
    for offset in range(0, len(e) - 4, 4):
        value = struct.unpack_from("<I", e, offset)[0]
        if (value & 0xFFFFFFE0) != 0xF2C00100:
            continue
        rd = value & 0x1F
        base = None
        m16 = None
        for probe in range(offset - 4, max(offset - 128, 0), -4):
            word = struct.unpack_from("<I", e, probe)[0]
            if (word & 0x1F) != rd:
                continue
            if (word & 0xFFFFFFE0) == 0xF2A2C000:
                m16 = probe
                continue
            if (word & 0xFF800000) in (0xD2800000, 0xD2A00000):
                base = (probe, word)
                break
        if base is None:
            continue
        base_offset, base_word = base
        base_imm = (base_word >> 5) & 0xFFFF
        if m16 is not None and base_imm == 1:
            # mov xR,#1 ; movk xR,#0x1600,lsl16 ; movk xR,#8,lsl32
            e[m16:m16 + 4] = struct.pack("<I", 0xF2AEC000 | rd)
            e[offset:offset + 4] = struct.pack("<I", nop)
        elif base_imm == 0x1600:
            # mov xR,#0x16000000 ; movk xR,#8,lsl32
            e[base_offset:base_offset + 4] = struct.pack(
                "<I", 0xD2AEC000 | rd
            )
            e[offset:offset + 4] = struct.pack("<I", nop)
        elif base_imm == 0x1000:
            # mov xR,#0x10000000 ; movk xR,#8,lsl32
            e[base_offset:base_offset + 4] = struct.pack(
                "<I", 0xD2AE0000 | rd
            )
            e[offset:offset + 4] = struct.pack("<I", nop)

    # Invalidate the TLB after building the klog bank.
    _expect(e, 0x963C, 0xD5033A9F, what)
    _put(e, 0x963C, 0xD508831F, what)
    return bytes(e)


def _patch_kernel(data: bytes) -> bytes:
    k = bytearray(data)
    what = "K7 kernel.elf"

    # SMC -> HVC.
    for offset in (0x22864, 0xF9DB0, 0x133020, 0x13306C):
        _expect(k, offset, 0xD4000003, what)
        _put(k, offset, 0xD4000002, what)

    # Hongmeng hypercall wrappers: QEMU has no hvisor; return
    # E_HM_OPNOTSUPP (-44).
    for offset in (0x1330A4, 0x1330E8):
        _expect(k, offset, 0xD4000002, what)
        _put(k, offset, 0x12800560, what)

    # Force the CPU node parser to register CPUs regardless of the
    # cputopo gate.
    _expect(k, 0x1E8494, 0x35000188, what)
    _put(k, 0x1E8494, 0x1400000C, what)

    # raw_cpuid_to_cpuid: always map the current CPU to logical cpu 0.
    _put_pair(k, 0x2564E0, 0x900034C8, 0x52800000, 0xD65F03C0, what)

    # hkip_irq_driver_init: the HiSilicon HHEE device node is absent in
    # QEMU; return success instead of panicking.
    _put_pair(k, 0x1F7E8, 0xA9BF7BFD, 0x52800000, 0xD65F03C0, what)

    # rtc_hisi_soc_init: the HiSilicon RTC is absent in QEMU; skip it.
    _put_pair(k, 0x1FC0C, 0xD10103FF, 0x52800000, 0xD65F03C0, what)

    return bytes(k)


def _patch_init_sh(data: bytes, patch: bytes) -> bytes:
    if len(data) < PMOC_HEADER or data[:4] != b"PMOC":
        raise RuntimeError("K7 /etc/init.sh has no PMOC header")
    content_len = struct.unpack_from("<I", data, 0x0A)[0]
    if content_len != len(data) - PMOC_HEADER:
        raise RuntimeError(
            "K7 /etc/init.sh PMOC length does not match file size"
        )
    if not patch.endswith(b"\n"):
        patch += b"\n"
    if len(patch) > content_len:
        raise RuntimeError(
            f"K7 shell init is too large: {len(patch)} > {content_len}"
        )
    patch += b"\n" * (content_len - len(patch))
    out = bytearray(data)
    out[PMOC_HEADER:PMOC_HEADER + content_len] = patch
    return bytes(out)


def _patch_device_whitelist(data: bytes) -> bytes:
    if len(data) < PMOC_HEADER or data[:4] != b"PMOC":
        raise RuntimeError("K7 /etc/devmgr/device_whitelist has no PMOC header")
    content_len = struct.unpack_from("<I", data, 0x0A)[0]
    if content_len != len(data) - PMOC_HEADER:
        raise RuntimeError(
            "K7 /etc/devmgr/device_whitelist PMOC length does not match file size"
        )
    content = bytes(data[PMOC_HEADER:PMOC_HEADER + content_len])
    if b"sd*" in content:
        return data
    addition = b"sd*\n"
    if not content.endswith(b"\n"):
        addition = b"\n" + addition
    if len(content) + len(addition) > content_len:
        lines = content.decode("latin1").splitlines(keepends=True)
        while (
            sum(len(line.encode("latin1")) for line in lines)
            + len(addition)
        ) > content_len:
            removed = False
            for index, line in enumerate(lines):
                if line.startswith("#") or not line.strip():
                    del lines[index]
                    removed = True
                    break
            if not removed:
                raise RuntimeError("K7 device_whitelist has no room for sd*")
        content = "".join(lines).encode("latin1")
    content += addition
    if len(content) > content_len:
        raise RuntimeError("K7 device_whitelist patch overflow")
    content += b"\n" * (content_len - len(content))
    out = bytearray(data)
    out[PMOC_HEADER:PMOC_HEADER + content_len] = content
    return bytes(out)


def _patch_init_elf(
    init_data: bytes, prop_data: bytes, delay: int
) -> tuple[bytes, bytes]:
    if not 1 <= delay <= 0xFFFF:
        raise RuntimeError(f"unsupported shell delay: {delay}")

    init_elf = bytearray(init_data)
    if init_elf[:4] != b"\x7fELF":
        raise RuntimeError("K7 uapps init.elf is not an ELF")
    old_init_sha = hashlib.sha256(init_elf).digest()

    if _u32(init_elf, NANOSLEEP_DELAY_CALL, "K7 init.elf") != NANOSLEEP_DELAY_CALL_OLD:
        raise RuntimeError("K7 init.elf delay-call instruction does not match")
    if _u32(init_elf, NANOSLEEP_DELAY_CAVE, "K7 init.elf") != NANOSLEEP_DELAY_CAVE_OLD:
        raise RuntimeError("K7 init.elf delay-cave instruction does not match")

    routine = [
        0xD2800002 | (delay << 5),  # mov x2, #delay seconds
        0xA9017FE2,                  # stp x2, xzr, [sp, #16]
        0x910043E0,                  # add x0, sp, #16
        0xAA1F03E1,                  # mov x1, xzr
        0xAA1F03E2,                  # mov x2, xzr
        0x52800CA8,                  # mov w8, #101 (nanosleep)
        0xD4000001,                  # svc #0x0
        0x30EEFE22,                  # adr x2, 0xc3a1
        0x14000B33,                  # b 0x310ac
    ]
    for index, word in enumerate(routine):
        _put(init_elf, NANOSLEEP_DELAY_CAVE + index * 4, word, "K7 init.elf")
    _put(
        init_elf, NANOSLEEP_DELAY_CALL,
        NANOSLEEP_DELAY_CALL_NEW, "K7 init.elf",
    )

    prop = bytearray(prop_data)
    if prop[:3] != b"HMP":
        raise RuntimeError("K7 init.elf.prop has no HMP header")
    hash_at = prop.find(old_init_sha)
    if hash_at < 0:
        raise RuntimeError("K7 init.elf SHA256 is not present in init.elf.prop")
    if prop[-32:] != hashlib.sha256(prop[:-32]).digest():
        raise RuntimeError("K7 init.elf.prop self-hash does not match")
    prop[hash_at:hash_at + 32] = hashlib.sha256(init_elf).digest()
    prop[-32:] = hashlib.sha256(prop[:-32]).digest()
    return bytes(init_elf), bytes(prop)


def _patch_hardware_dtb(data: bytes, overlay: bytes) -> bytes:
    root = fdt.parse(data)

    # QEMU virt machine: PL011 UART lives at 0x09000000.
    uart = root.find("/amba/uart@fff02000")
    if uart is None:
        raise RuntimeError("K7 hardware DTB has no /amba/uart@fff02000")
    uart.set("reg", fdt.u64([0x09000000, 0x1000]))
    uart.set("interrupts", fdt.u32([0, 1, 4]))

    # QEMU virt GICv3: distributor and redistributor addresses.
    gic = root.find("/interrupt-controller@fe800000")
    if gic is None:
        raise RuntimeError(
            "K7 hardware DTB has no /interrupt-controller@fe800000"
        )
    gic.set("reg", fdt.u64([
        0x08000000, 0x10000, 0x080A0000, 0xF60000,
    ]))

    # The kernel derives the timer frequency from cntfrq_el0.
    timer = root.find("/timer")
    if timer is None:
        raise RuntimeError("K7 hardware DTB has no /timer")
    timer.props = [
        (key, value)
        for key, value in timer.props
        if key != "clock-frequency"
    ]

    # Embed the board overlay as /hm-overlay/blob.
    if len(overlay) < 8 or struct.unpack_from(">I", overlay, 0)[0] != 0xD00DFEED:
        raise RuntimeError("K7 overlay DTB magic mismatch")
    overlay_total = struct.unpack_from(">I", overlay, 4)[0]
    node = root.child("hm-overlay")
    if node is None:
        node = root.add("hm-overlay")
    node.set("blob", overlay[:overlay_total])

    return fdt.serialize(root)


def apply(ctx) -> None:
    """Apply the K7 binary patches to the unpacked resource tree."""

    ctx.override(
        "elfloader.bin",
        _patch_elfloader(ctx.read("elfloader.bin")),
    )
    ctx.override(
        "Core-2/kernel.elf",
        _patch_kernel(ctx.read("Core-2/kernel.elf")),
    )

    if ctx.shell:
        script_name = "shell_init_usb.sh" if ctx.usb_root else "shell_init.sh"
        ctx.override(
            "rootfs/etc/init.sh",
            _patch_init_sh(
                ctx.read("rootfs/etc/init.sh"),
                ctx.read_profile_file(script_name),
            ),
        )
        if ctx.usb_root:
            ctx.override(
                "rootfs/etc/devmgr/device_whitelist",
                _patch_device_whitelist(
                    ctx.read("rootfs/etc/devmgr/device_whitelist")
                ),
            )
        init_elf, init_prop = _patch_init_elf(
            ctx.read("Core-2/uapps/init.elf"),
            ctx.read("Core-2/uapps/init.elf.prop"),
            ctx.shell_delay,
        )
        ctx.override("Core-2/uapps/init.elf", init_elf)
        ctx.override("Core-2/uapps/init.elf.prop", init_prop)

    ctx.override(
        "hardware.dtb",
        _patch_hardware_dtb(
            ctx.read("hardware.dtb"),
            ctx.read("Core-2/dtb/overlay.dtb"),
        ),
    )
