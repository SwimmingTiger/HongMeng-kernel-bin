#!/usr/bin/env python3
"""Turn the elfloader's runtime DTB dump into the kernel-facing merged DTB.

This runs while the guest is stopped at the elfloader's final jump point
(inside gdb).  It reads loader_final.bin, extracts the /firmware/blob hardware
DTB, writes final_dtb.dtb and embedded_fw.dtb, then invokes merge_dtb.make().
"""
import os
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import fdt
import merge_dtb

MERGED = os.path.join(HERE, 'merged_full.dtb')


def clone_node(node):
    out = fdt.Node(node.name)
    out.props = [(k, v) for k, v in node.props]
    out.children = [clone_node(c) for c in node.children]
    return out


def phandles(node, name):
    value = node.prop(name)
    if not value:
        return set()
    return set(struct.unpack_from('>I', value, i)[0]
               for i in range(0, len(value) - 3, 4))


def setup_smp(root, fw_bytes, cpu_count):
    fw = fdt.parse(fw_bytes)
    fw_cpus = fw.find('/cpus')
    cpus = root.find('/cpus')
    hcpus = root.find('/hmmicrokernel/cpus')
    if fw_cpus is None or cpus is None or hcpus is None:
        raise SystemExit('missing CPU node for SMP DTB setup')
    src = [c for c in fw_cpus.children
           if c.name.startswith('cpu@') and
           c.prop('device_type') == b'cpu\0']
    if cpu_count > len(src):
        raise SystemExit('K7_SMP exceeds hardware CPU node count (%d)' %
                         len(src))
    if cpu_count > 4:
        raise SystemExit('K7_SMP > 4 needs multi-cluster energy-model support')

    # Replace the trimmed CPU nodes with the hardware CPU nodes, remapped to
    # the MPIDRs QEMU TCG assigns (0, 1, 2, ...).
    cpus.children = [c for c in cpus.children
                     if not c.name.startswith('cpu@') and c.name != 'cpu-map']
    kept = []
    for i, src_cpu in enumerate(src[:cpu_count]):
        cpu = clone_node(src_cpu)
        cpu.set('reg', fdt.u32([0, i]))
        cpu.set('logic_id', fdt.u32([i]))
        cpu.set('cputopo-lv', fdt.u32([0xca, 2, 0]))
        cpus.children.append(cpu)
        kept.append(cpu)

    fw_map = fw_cpus.child('cpu-map')
    if fw_map is not None:
        cmap = clone_node(fw_map)
        cmap.children = [c for c in cmap.children if c.name == 'cluster0']
        cluster0 = cmap.child('cluster0')
        if cluster0 is not None:
            cores = [c for c in cluster0.children if c.name.startswith('core')]
            cores.sort(key=lambda c: int(c.name[4:])
                       if c.name[4:].isdigit() else 999)
            cluster0.children = cores[:cpu_count]
        cpus.children.append(cmap)

    idle = cpus.child('idle-states')
    if idle is not None:
        refs = [phandles(c, 'cpu-idle-states') for c in kept]
        for state in idle.children:
            ph = state.prop('phandle')
            if ph is None or len(ph) < 4:
                continue
            state_ph = struct.unpack_from('>I', ph, 0)[0]
            mask = 0
            for i, cpu_refs in enumerate(refs):
                if state_ph in cpu_refs:
                    mask |= 1 << i
            state.set('cpus', fdt.u32([mask]))

    hcpus.children = [c for c in hcpus.children
                      if not c.name.startswith('cpu@')]
    for i, src_cpu in enumerate(kept):
        cpu = fdt.Node('cpu@%d' % i)
        for key in ('device_type', 'compatible', 'reg', 'enable-method',
                    'capacity-dmips-mhz', 'cpu-idle-states'):
            value = src_cpu.prop(key)
            if value is not None:
                cpu.set(key, value)
        cpu.set('logic_id', fdt.u32([i]))
        cpu.set('cputopo-lv', fdt.u32([0xca, 2, 0]))
        hcpus.children.append(cpu)
    print('SMP DTB: %d CPUs, one cluster' % len(hcpus.children))


def main():
    # Make sure a stale DTB can never be restored if this script fails.
    try:
        os.unlink(MERGED)
    except FileNotFoundError:
        pass

    dump_path = os.path.join(HERE, 'loader_final.bin')
    d = open(dump_path, 'rb').read()
    if len(d) < 8:
        raise SystemExit('loader_final.bin is too small')
    magic, total = struct.unpack_from('>II', d, 0)
    if magic != 0xd00dfeed:
        raise SystemExit('runtime DTB magic mismatch: %x' % magic)
    if total > len(d):
        raise SystemExit('runtime DTB total %x exceeds dump %x' % (total, len(d)))
    base_bytes = d[:total]
    with open(os.path.join(HERE, 'final_dtb.dtb'), 'wb') as f:
        f.write(base_bytes)

    base = fdt.parse(base_bytes)
    initrd = base.find('/hmmicrokernel/sysproc/initrd')
    if initrd is not None:
        reg = initrd.prop('reg')
        print('base initrd reg:', reg.hex() if reg else None)
        if reg is None or len(reg) < 16 or int.from_bytes(reg[8:16], 'big') == 0:
            raise SystemExit('-initrd was not supplied to QEMU: initrd reg is empty')

    fw_node = base.find('/firmware')
    if fw_node is None or fw_node.prop('blob') is None:
        raise SystemExit('runtime DTB has no /firmware/blob')
    fw_bytes = fw_node.prop('blob')
    if struct.unpack_from('>I', fw_bytes, 0)[0] != 0xd00dfeed:
        raise SystemExit('embedded firmware DTB magic mismatch')
    with open(os.path.join(HERE, 'embedded_fw.dtb'), 'wb') as f:
        f.write(fw_bytes)

    root = merge_dtb.make('full')
    cpu_count = int(
        os.environ.get('QEMU_SMP') or
        os.environ.get('K7_SMP') or
        '1'
    )
    if cpu_count > 1:
        setup_smp(root, fw_bytes, cpu_count)
    out = fdt.serialize(root)
    with open(MERGED, 'wb') as f:
        f.write(out)
    print('merged DTB size:', hex(len(out)))


if __name__ == '__main__':
    main()
