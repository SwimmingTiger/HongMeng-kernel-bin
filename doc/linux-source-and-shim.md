# Linux 源码树与鸿蒙 Linux shim 的关系

## 摘要

鸿蒙的 Linux 兼容体系包含两个不同层次：

1. **内核侧 Linux ABI shim**：运行在鸿蒙内核中，处理 EL0 Linux 应用的
   `svc #0` / `x8` 系统调用，进行 Linux 编号到鸿蒙调用编号的 `l2h` 映射，
   并决定是走内核快速路径还是转发给用户态服务。
2. **LibLinux**：以 Linux 内核源码为基础，加上 `arch/liblinux` 适配层编译
   出的用户态共享库，类似 User Mode Linux，运行在 `DevHost` 进程内，为
   Linux 驱动和部分 Linux 内核接口/系统调用提供兼容实现。

Linux 源码树是 **LibLinux** 的源码基础；它既不是鸿蒙微内核本身，也不是
内核侧 Linux shim 的实现源码。内核侧 shim 属于鸿蒙内核源码，LibLinux 才是
把 Linux 内核代码编译进 EL0 共享库的那一层。

K7 1.13.0 的 rootfs 中实际提供的 LibLinux 是
`libdh-linux.so.6.6.127-oh`，其内部版本串为 6.6.127-oh，配套 Linux 模块的
`vermagic` 也是 6.6.127-oh。本文引用的
[hongmengkernel](https://github.com/5-Super-Rookie-5/hongmengkernel) 仓库中
Linux 树是 5.10.97，`build.conf` 指向 `linux-5.10.0-changshaoh`。它是
5.10/changshaoh 组合的源码，不是 K7 6.6 LibLinux 的精确源码；它能说明
LibLinux 的构建方式、ABI 边界和接入机制，但不能代替 K7 对应的 6.6
LibLinux 源包。

## 两个“Linux”

| 项目 | 内核侧 Linux ABI shim | LibLinux |
|---|---|---|
| 运行位置 | EL1，鸿蒙内核内部 | EL0，`DevHost` 进程内 |
| 源码来源 | 鸿蒙内核源码，例如 `kernel/extensions/lsyscall/`、`kernel/arch/aarch64/kernel/lsyscall_esoteric.c` | 经 `arch/liblinux` 改造的 Linux 内核源码 |
| 产物 | 鸿蒙内核中的系统调用入口、l2h 映射、lsyscall 服务注册和转发逻辑 | `libdh-linux.so.<版本>-oh` 和配套 Linux `.ko` 模块 |
| 主要职责 | 向 EL0 提供 Linux 系统调用 ABI，把 Linux 调用号转成鸿蒙 fastcall/hcall 或服务请求 | 为 Linux 驱动、网络栈、内存/任务/文件系统等 Linux 内核接口提供用户态运行环境 |
| 是否启动 Linux 内核 | 否 | Linux 内核代码作为共享库运行，不是 EL1 启动内核 |
| 典型证据 | K7 `kernel.elf` 中的 lsyscall 符号和源码路径 | K7 rootfs 中的 `libdh-linux.so.6.6.127-oh`、`lib/modules/*.ko` |

文章
[备查：鸿蒙内核及 ABI 资料](https://kunagisa.moe/2026/12/16/about-hmk-design-and-abi/)
也把这两层分开描述：IC0 中的系统调用转发模块称为 Linux shim，而
LibLinux 是 DevHost 中类似 User Mode Linux 的 Linux 内核组件。

## 内核侧 Linux ABI shim

Linux 应用在 EL0 使用标准 Linux 调用约定：

```text
Linux 应用
    svc #0，系统调用号放在 x8
        ↓
鸿蒙内核 (EL1)
    arch_lsyscall_centry()
        ↓
    sys_enter()：保存寄存器，处理 32/64 位参数布局
        ↓
    l2h：lcallno → hcallno
        ↓
    分类处理
        ├── SVR_KERNEL：内核 fastcall 快速路径
        └── lsyscall server：通过 upcall/ActivationPool 转给用户态服务
        ↓
    返回值、错误、信号清理
        ↓
    sys_exit()
        ↓
    返回 EL0
```

K7 `kernel.elf` 中可以直接看到这条路径的实现符号，例如
`lsyscall_centry`、`sys_enter`、`sys_exit`、`lsyscall_l2h_map_hcallno_of`、
`lsyscall_l2h_map_param_nr_of`、`lsyscall_l2h_map_ret_type_of` 和
`lsyscall_servers_refcnt_dec`。内核二进制中的源码路径字符串还指向鸿蒙内核
的 `kernel/extensions/lsyscall/lsyscall.c`、
`kernel/extensions/lsyscall/lsyscall_hook.c` 和
`kernel/arch/aarch64/kernel/lsyscall_esoteric.c`，而不是 Linux 源码树。

K7 内核与用户态 `sysmgr.elf` 中都能找到 lsyscall 相关入口。`sysmgr.elf`
包含 `lsyscall_sysmgr_init`、`arch_uspinhdlr_lsyscall`、
`fixup_liblinux_ko_name`，以及
`SysCtrl::RegisterLsyscallServer` / `UnRegisterLsyscallServer` 的包装调用。
这说明 `SysMgr` 是 lsyscall 服务注册/处理链路的一部分，而 LibLinux 相关
模块名也在系统服务侧被处理。

### Linux 编号和 l2h 映射

公开源码中的
[lsyscall_kernel_map.h](https://github.com/5-Super-Rookie-5/hongmengkernel/blob/main/kernel/hongmeng/hm-verif-kernel/arch/aarch64/include/hmasm/lsyscall_kernel_map.h)
把 `SVR_KERNEL` 服务的 Linux 调用映射到鸿蒙原生 fastcall。例如：

- `__NR_futex` → `__FAST_SYSCALL_lsyscall_private_futex`
- `__NR_read` → `__FAST_SYSCALL_kernel_read`
- `__NR_write` → `__FAST_SYSCALL_kernel_write`
- `__NR_clock_gettime`、`__NR_nanosleep`、`__NR_sched_yield` 等也有直接映射

这些条目走的是内核快速路径，不需要用户态 Linux 内核参与。

同一仓库中的
[lscno_def.h](https://github.com/5-Super-Rookie-5/hongmengkernel/blob/main/kernel/hongmeng/hm-verif-kernel/kernel/arch/aarch64/include/mapi/uapi/hmasm/lscno_def.h)
定义了 Linux ABI 的系统调用编号表。它保留了 Linux arm64 的编号，例如：

- `openat` = 56
- `close` = 57
- `read` = 63
- `write` = 64

同时包含 `LSCNO_COMPAT_DEF` 兼容入口，以及少量鸿蒙扩展编号，例如
`hmprobe_event_ctl`、`xvm`、`dopra_tick`。这表明内核侧 shim 的 ABI 不是重新
设计的一套调用号，而是以 Linux 系统调用编号为基础，再加鸿蒙自己的扩展。

## LibLinux 与 Linux 源码树

`hongmengkernel` 仓库中的 Linux 树包含一个专门的架构目录：

- [kernel/linux-5.10-lts](https://github.com/5-Super-Rookie-5/hongmengkernel/tree/main/kernel/linux-5.10-lts)
- [arch/liblinux](https://github.com/5-Super-Rookie-5/hongmengkernel/tree/main/kernel/linux-5.10-lts/arch/liblinux)

Linux 顶层 `Makefile` 会包含 `arch/liblinux/Makefile`，并把 `arch/liblinux`
加入内核构建。`arch/liblinux/Kconfig` 中的 `LIBLINUX` 配置依赖
`ARM || ARM64 || UML`，选择 `SET_FS`、`ARCH_NO_PREEMPT` 等选项，明确表明
这是把 Linux 内核改造成可嵌入用户态进程的架构变体。

`arch/liblinux/Makefile` 中的关键行为：

- 给内核对象增加 `-fPIC`；
- 把 `vmlinux` 链接成共享库（包含 `-z relro`、`-z now` 等共享库链接选项）；
- 目标 `all: dynlibs`，最终产物是动态库而不是传统内核镜像；
- 在相关配置下把 SONAME 设为 `libdh-linux.so`，SOVERSION 使用 Linux 主/
  次版本号。

[HongMeng 的 Linux 构建脚本](https://github.com/5-Super-Rookie-5/hongmengkernel/blob/main/scripts/open_source/hm-openeuler-kernel/build.sh)
使用 `USE_HM_KERNEL=true`，以 `ARCH=arm64` 构建 `vmlinux modules dynlibs`，
安装 Linux 模块，并安装
`libdh-linux.so.<Linux版本>-oh`。仓库的
[build.conf](https://github.com/5-Super-Rookie-5/hongmengkernel/blob/main/build.conf)
写的是：

```text
liblinux.build=linux-5.10.0-changshaoh
hm-security.product=changshaoh
```

因此，Linux 源码树在鸿蒙中的直接产物是 LibLinux 共享库和它使用的 Linux
模块。Linux 内核的驱动框架、模块机制、网络栈等代码在 `DevHost` 的用户态
地址空间中运行；内核本身并不启动一个 Linux EL1 内核。LibLinux 通过
`liblinux_pal_*`、`lnxbase` 等 PAL 层把内存、线程、文件、网络等操作接入
鸿蒙服务。源码位置见
[devhost/backends/liblinux](https://github.com/5-Super-Rookie-5/hongmengkernel/tree/main/kernel/hongmeng/hm-verif-kernel/uapps/devhost/backends/liblinux)。

K7 rootfs 中的 LibLinux 文件可以验证这一点：

- [libdh-linux.so.6.6.127-oh](https://github.com/SwimmingTiger/HongMeng-kernel-bin/blob/master/kernel/1.13.0/k7/boot/rootfs/lib/libdh-linux.so.6.6.127-oh)
- [libdh-linux.so.6.6-oh](https://github.com/SwimmingTiger/HongMeng-kernel-bin/blob/master/kernel/1.13.0/k7/boot/rootfs/lib/libdh-linux.so.6.6-oh)
- [lib/modules](https://github.com/SwimmingTiger/HongMeng-kernel-bin/tree/master/kernel/1.13.0/k7/boot/rootfs/lib/modules)

`libdh-linux.so.6.6.127-oh` 中的字符串包含：

```text
Linux version 6.6.127-oh
```

`lib/modules/*.ko` 的 `vermagic` 也是 `6.6.127-oh`。例如：

```text
vermagic=6.6.127-oh SMP mod_unload modversions aarch64
```

这些 `.ko` 是 LibLinux 的 Linux 内核模块，不是鸿蒙 EL1 内核模块。K7
rootfs 文件外层有 0x12 字节的 `PMOC` 包装；去掉该头部后，LibLinux 文件
是普通 ELF 共享对象。

## 版本关系

必须区分“机制相同”和“源码版本相同”：

- 公开仓库中的 Linux 树是 **5.10.97**，构建配置指向
  `linux-5.10.0-changshaoh`，对应 `changshaoh` 产品。
- K7 的 LibLinux 是 **6.6.127-oh**，配套模块的 `vermagic` 也是
  `6.6.127-oh`。
- 文章把 Linux ABI 实现分为旧版本 5.10 和新版本 6.6，这与 K7 rootfs 中
  的 6.6 LibLinux 一致。

所以，[kernel/linux-5.10-lts](https://github.com/5-Super-Rookie-5/hongmengkernel/tree/main/kernel/linux-5.10-lts)
是理解 LibLinux 构建方式和 `arch/liblinux` 机制的合适源码，但不能把它当作
K7 6.6 LibLinux 的逐行源码。要精确核对 K7 的 LibLinux，需要对应的 6.6
LibLinux 源包。

内核侧 shim 的 `lscno_def.h`、`lsyscall_kernel_map.h` 是鸿蒙 UAPI/内核头文件，
不是 K7 内核的完整运行时清单。K7 内核中确实存在 lsyscall 实现，但其完整的
系统调用覆盖和 l2h 映射仍应以 K7 对应内核源码或内核二进制为准。

## 一句话关系

```text
Linux 源码树
    └── + arch/liblinux / PAL
        └── LibLinux 共享库 + Linux 模块
            └── 运行在 DevHost（EL0）
                └── 为 Linux 驱动和部分 Linux 服务提供内核接口

Linux 应用
    └── svc #0 / x8 (Linux ABI)
        └── 鸿蒙内核 EL1 的 Linux ABI shim
            ├── 内核 fastcall 快速路径
            └── lsyscall server / upcall
                └── SysMgr、DevHost、LibLinux 等服务
```

Linux 源码树和 Linux shim 通过 Linux ABI 协作：前者提供 Linux 内核侧的
实现（LibLinux），后者提供 EL0 到鸿蒙内核的 Linux 系统调用入口和转发。
二者不是同一个组件，也不是互相替代的关系。

## 参考资料

- [鸿蒙内核与 Linux 兼容层源码仓库](https://github.com/5-Super-Rookie-5/hongmengkernel)
- [K7 固件与解包资源项目](https://github.com/SwimmingTiger/HongMeng-kernel-bin)
- [备查：鸿蒙内核及 ABI 资料](https://kunagisa.moe/2026/12/16/about-hmk-design-and-abi/)
