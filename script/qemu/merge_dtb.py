import sys, copy, struct, os
HERE=os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import fdt

def clone(n):
    m=fdt.Node(n.name)
    m.props=[(k,v) for k,v in n.props]
    m.children=[clone(c) for c in n.children]
    return m

def make(mode):
    outer=fdt.parse(open(os.path.join(HERE,'final_dtb.dtb'),'rb').read())
    fw=fdt.parse(open(os.path.join(HERE,'embedded_fw.dtb'),'rb').read())
    # drop the huge firmware blob node for the kernel-facing DTB
    outer.children=[c for c in outer.children if c.name!='firmware']
    # add memory node from the actual hardware DTB
    mem=fw.find('/memory@40000000')
    if mem is not None:
        if mode in ('mr','full'):
            mr=outer.find('/hmmicrokernel/memory-region')
            if mr is not None:
                mr.children.append(clone(mem))
        else:
            outer.children.append(clone(mem))
    if mode in ('mem','mr'):
        return outer
    sec=outer.find('/hmmicrokernel/security')
    if sec is not None and mode=='full':
        sec.set('kaslr_disabled', fdt.u32([1]))
    # root identity properties from the hardware DTB
    for k,v in fw.props:
        if k in ('#address-cells','#size-cells'): continue
        if outer.prop(k) is None:
            outer.set(k,v)
    # essential hardware nodes
    for path in ['/cpus','/timer','/timer@fa880000']:
        n=fw.find(path)
        if n is not None:
            outer.children.append(clone(n))
    # merge the firmware PSCI function IDs into the existing /hmmicrokernel/psci node;
    # do not add a second root /psci node (the coredev walker rejects duplicate PSCI init)
    psci_fw=fw.find('/psci')
    psci_hm=outer.find('/hmmicrokernel/psci')
    if psci_fw is not None and psci_hm is not None:
        for k in ['compatible','migrate','cpu_on','cpu_off','cpu_suspend']:
            v=psci_fw.prop(k)
            if v is not None:
                psci_hm.set(k,v)
    # The kernel's generic-timer driver always uses interrupt index 0 and the
    # virqchip parse/config format rather than the standard ARM GIC format:
    #   cell0 = actual GIC INTID, cell1 bits[7:6] = type category,
    #   bits[24:25] = GIC trigger type (0 = level), cell2 low byte = CPU
    #   affinity mask.
    # The kernel runs non-secure, so use the non-secure physical timer
    # (INTID 30 = PPI 14) as the first interrupt instead of the secure
    # physical timer (INTID 29 = PPI 13).
    timer=outer.find('/timer')
    if timer is not None:
        timer.set('interrupts', fdt.u32([
            30, 0x40, 1,
            29, 0x40, 1,
            27, 0x40, 1,
            26, 0x40, 1,
        ]))
    # K7 uses the always-on SP804 dual timer as the idle broadcast timer.
    # The hardware DTB has two SPIs (48 and 49) in the standard 3-cell GIC
    # format; the HM kernel's timer driver expects its virqchip 3-cell format
    # (INTID, type/trigger flags, CPU affinity).
    sp804=outer.find('/timer@fa880000')
    if sp804 is not None:
        sp804.set('interrupts', fdt.u32([
            48, 0x40, 1,
            49, 0x40, 1,
        ]))
        # The HM SP804 driver refuses to initialize without "kernel-tick";
        # these are the board configuration properties normally supplied by
        # the production bootloader.  Enabling them makes the driver probe,
        # but its dt_map_dev_node(0xfa880000) currently panics because that
        # address has no valid device mapping in this QEMU image, so keep
        # this opt-in until the QEMU/device-mapping side is supplied.
        if (os.environ.get('QEMU_SP804_PROPS') or
                os.environ.get('K7_SP804_PROPS')) == '1':
            sp804.set('kernel-tick', b'')
            sp804.set('clockevent-frequency', fdt.u32([32768]))
            sp804.set('prescale', fdt.u32([0]))
            sp804.set('value', fdt.u32([0xffff0000]))
            sp804.set('auto-reload', b'')
    # replace the overlay GIC stub with the real GIC node
    gic=fw.find('/interrupt-controller@fe800000')
    if gic is not None:
        for i,c in enumerate(outer.children):
            if c.name=='interrupt-controller@fe800000':
                outer.children[i]=clone(gic); break
    # the kernel matches arm,gic-v3 and uses irqctrl_id; keep both names
    gic=outer.find('/interrupt-controller@fe800000')
    if gic is not None:
        gic.set('compatible', b'arm,gic-v3\x00hongmeng,virqchip\x00')
        gic.set('#redistributor-regions', fdt.u32([1]))
        gic.set('alignment', fdt.u32([0x10000, 0x20000]))
        # GICD_CTLR: DS (0x40) | ARE_NS (0x10) | EnableGrp1NS (0x2).
        # The kernel's GIC driver ORs this value into GICD_CTLR; without the
        # EnableGrp1NS bit pending PPIs/SPIs are not forwarded to the CPU.
        gic.set('distributor-config', fdt.u32([0x52]))
        gic.set('redistributor-stride', fdt.u32([0x20000]))
    # CPU nodes need logic_id for the kernel's raw MPIDR -> logical index table.
    # Keep only CPU0 to match QEMU -smp 1, and give it the cputopo level
    # descriptor (type 0xca level 2; cluster id 0).
    cpus=outer.find('/cpus')
    cpu0=None
    if cpus is not None:
        cpus.children=[c for c in cpus.children
                       if not (c.name.startswith('cpu@') and c.name!='cpu@0')]
        cm=cpus.child('cpu-map')
        if cm is not None:
            cm.children=[c for c in cm.children if c.name=='cluster0']
            c0=cm.child('cluster0')
            if c0 is not None:
                c0.children=[c for c in c0.children if c.name=='core0']
        cpu0=cpus.child('cpu@0')
        if cpu0 is not None:
            cpu0.set('logic_id', fdt.u32([0]))
            cpu0.set('cputopo-lv', fdt.u32([0xca, 2, 0]))
        # The kernel's idle-state probe expects a different property naming
        # scheme than the raw hardware DTB; convert the standard ARM values.
        idle=cpus.child('idle-states')
        if idle is not None:
            idle_refs=set()
            if cpu0 is not None:
                v=cpu0.prop('cpu-idle-states')
                if v is not None:
                    for i in range(0, len(v)-3, 4):
                        idle_refs.add(struct.unpack('>I', v[i:i+4])[0])
            for st in idle.children:
                def gu32(k, default=0):
                    v=st.prop(k)
                    if v is None or len(v) < 4:
                        return default
                    return struct.unpack('>I', v[:4])[0]
                entry=gu32('entry-latency-us')
                exit_=gu32('exit-latency-us')
                minres=gu32('min-residency-us')
                lpres=gu32('lp-residency-us')
                st.set('latency-us', fdt.u32([entry+exit_]))
                st.set('min-idletime-us', fdt.u32([minres]))
                st.set('lp-min-idletime-us', fdt.u32([lpres]))
                psci=st.prop('arm,psci-suspend-param')
                if psci is not None:
                    st.set('psci_suspend_param', psci)
                if st.prop('local-timer-stop') is not None:
                    st.set('timer-stop', b'')
                ph=st.prop('phandle')
                phv=struct.unpack('>I', ph[:4])[0] if ph is not None and len(ph)>=4 else None
                # hmpm allows at most 3 idle states per CPU.  Only associate
                # the states that CPU0 actually references with CPU0.
                st.set('cpus', fdt.u32([1 if phv in idle_refs else 0]))
    # make both PSCI nodes use HVC (QEMU has no EL3)
    n=outer.find('/hmmicrokernel/psci')
    if n is not None: n.set('method', b'smc\x00')
    # UART under /hmmicrokernel for the console alias
    hm=outer.find('/hmmicrokernel')
    if hm is not None:
        hm.set('phandle', fdt.u32([1]))
        hm.set('#interrupt-cells', fdt.u32([3]))
        hm.set('irqctrl_id', fdt.u32([0x10000]))
        hm.set('interrupt-controller', b'')
        # Enable INFO-and-above kernel messages on the kconsole (serial).
        # The kernel looks up "console.loglevel"; valid values are 0..4.
        cons=hm.child('console')
        if cons is None:
            cons=hm.add('console')
        cons.set('loglevel', fdt.u32([1]))
    uart=fw.find('/amba/uart@fff02000')
    if hm is not None and uart is not None:
        # remove any existing
        hm.children=[c for c in hm.children if not c.name.startswith('uart@')]
        u=fdt.Node('uart@fff02000')
        for k in ['compatible','reg','interrupts','clock-rate','console-fifo-enable','console-fifo-size','console-fifo-cpuon','status']:
            v=uart.prop(k)
            if v is not None:
                u.set(k,v)
        # The kernel's virqchip interrupt specifier uses the full GIC INTID in
        # the first cell (the hardware DTB had 0x4f for the real UART) and a
        # type/affinity field in cell 1.  QEMU's PL011 is SPI 1 -> INTID 33
        # (0x21); cell 1 bit 6 marks the level/non-secure type expected by the
        # serial driver, and cell 2=4 is the level-high trigger flag.
        u.set('interrupts', fdt.u32([0x21, 0x40, 1]))
        u.set('alignment', fdt.u32([0x1000]))
        hm.children.append(u)
    # The early DTB node callback walk is scoped to /hmmicrokernel, while the
    # hardware DTB has /cpus at the root.  Add a minimal copy of the CPU
    # topology under /hmmicrokernel so the CPU node parser can fill in the
    # per-CPU cputopo array and the present-CPU bitmap.
    if hm is not None and cpu0 is not None:
        hcpus=fdt.Node('cpus')
        hcpus.set('#address-cells', fdt.u32([2]))
        hcpus.set('#size-cells', fdt.u32([0]))
        hcpu=fdt.Node('cpu@0')
        for k in ['device_type','compatible','reg']:
            v=cpu0.prop(k)
            if v is not None:
                hcpu.set(k, v)
        hcpu.set('logic_id', fdt.u32([0]))
        hcpu.set('cputopo-lv', fdt.u32([0xca, 2, 0]))
        hcpus.children.append(hcpu)
        hm.children.append(hcpus)
    # The bootloader normally supplies the cluster energy model.  The kernel's
    # hm,energy-model coredev callback allocates the cputopo cluster array from
    # this node's children; one child per cluster.  We have one cluster.
    em=fdt.Node('energy-model')
    em.set('compatible', b'hm,energy-model\x00')
    emc=fdt.Node('cluster0')
    emc.set('nr_freq', fdt.u32([1]))
    emc.set('default_freq_idx', fdt.u32([0]))
    emc.set('freq_dmips', fdt.u32([1000]))
    emc.set('freq_list', fdt.u32([1000000]))
    emc.set('amp_list', fdt.u32([1000]))
    emc.set('power_list', fdt.u32([1000]))
    em.children.append(emc)
    outer.children.append(em)
    if (os.environ.get('QEMU_USB_ROOT') or
            os.environ.get('K7_USB_ROOT')) == '1':
        # QEMU's optional sysbus xHCI (virt,xhci-sysbus=on).  The device is
        # placed at 0xe0000000 (inside /hmmicrokernel/device_space) and
        # wired to QEMU SPI 48 (GIC INTID 80).
        # K7's generic xHCI platform driver binds by "generic-xhci"; the
        # root interrupt uses the standard GIC specifier because this is a
        # Linux-side platform driver.
        usb=fdt.Node('usb@b000000')
        usb.set('compatible', b'generic-xhci\x00')
        usb.set('reg', fdt.u32([0, 0xe0000000, 0, 0x4000]))
        usb.set('interrupts', fdt.u32([0, 48, 4]))
        usb.set('dma-coherent', b'')
        usb.set('status', b'ok\x00')
        usb_bus=fdt.Node('usb-bus')
        usb_bus.set('compatible', b'simple-bus\x00')
        usb_bus.set('#address-cells', fdt.u32([2]))
        usb_bus.set('#size-cells', fdt.u32([2]))
        # 1:1 mapping of the 64-bit child address to the root address space.
        usb_bus.set('ranges', fdt.u32([0, 0, 0, 0, 1, 0]))
        usb_bus.children.append(usb)
        if (os.environ.get('QEMU_USB_NET') or
                os.environ.get('K7_USB_NET')) == '1':
            # Second sysbus xHCI (virt,xhci-sysbus-net=on) for the USB3
            # network device.  The K7 xHCI driver only enumerates the first
            # root port, so the NIC must not share xhci0 with the USB disk.
            usb2=fdt.Node('usb@e0010000')
            usb2.set('compatible', b'generic-xhci\x00')
            usb2.set('reg', fdt.u32([0, 0xe0010000, 0, 0x4000]))
            usb2.set('interrupts', fdt.u32([0, 49, 4]))
            usb2.set('dma-coherent', b'')
            usb2.set('status', b'ok\x00')
            usb_bus.children.append(usb2)
        outer.children.append(usb_bus)
    chosen=outer.find('/chosen')
    if chosen is not None:
        chosen.set('hmkernel,init,console,ttyname', b'tty0\x00')
        chosen.set('hmkernel,init,console,baudrate', b'115200\x00')
    return outer

if __name__=='__main__':
    mode=sys.argv[1] if len(sys.argv)>1 else 'mem'
    out=sys.argv[2] if len(sys.argv)>2 else 'merged.dtb'
    root=make(mode)
    b=fdt.serialize(root)
    open(out,'wb').write(b)
    print(mode, len(b), hex(len(b)))
