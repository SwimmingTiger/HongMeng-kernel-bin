# run-qemu.sh

`run-qemu.sh` 用 QEMU 启动项目中的一个内核镜像。它必须通过 `--kernel`
指定内核，不会默认选择某个内核。

内核目录包含：

```text
kernel/<version>/<device>/
├── boot.img            原始启动映像，用作外层布局模板
├── boot/               解包后的资源树
│   ├── Core-2/
│   ├── rootfs/
│   ├── ramdisk/
│   ├── hardware.dtb
│   ├── hmbt_stub.bin
│   └── elfloader.bin
└── qemu/               可选，该内核自己的 QEMU 补丁
    ├── patches.py
    ├── shell_init.sh
    └── shell_init_usb.sh
```

## 用法

```bash
# 默认：进入交互式 BusyBox shell
./run-qemu.sh --kernel 1.13.0/k7

# 日志模式，后台运行后返回
./run-qemu.sh --kernel 1.13.0/k7 --log --background

# 明确指定内核目录
./run-qemu.sh --kernel kernel/1.13.0/k7 --log
```

`--kernel` 可以写 `kernel/` 下的内核 id（例如 `1.13.0/k7`），也可以写
内核目录路径。省略 `--kernel` 会报错并列出可用内核。

## 参数

| 参数 | 说明 |
|---|---|
| `--kernel KERNEL` | 必填，内核 id 或内核资源目录 |
| `--shell, -s` | 交互式 BusyBox shell（默认） |
| `--log, -l` | 串口日志模式，不进入 shell |
| `--kvm` | 使用 KVM 和 `-cpu host` |
| `--smp N` | 客户机 CPU 数量 |
| `--background, -b` | 后台运行，启动完成后返回 |
| `--debug, -d` | 记录 QEMU 中断日志 |
| `--no-klog` | 不采集内核日志 |
| `--usb-root` | 挂载 USB 根磁盘 |
| `--usb-disk FILE` | 指定 USB 根磁盘文件 |
| `--usb-net` | 添加 USB 网卡，需要配合 `--usb-root` |

## 固件根 qcow2

`--usb-root`/`--usb-disk` 可以挂载由 `build-qcow2.sh` 生成的固件根
qcow2，并 chroot 到固件用户态命令行。该方式目前只提供命令行终端，
不支持图形界面。生成和带网络的启动示例见
[build-qcow2.md](build-qcow2.md)。

## 工作目录

每个内核使用独立的工作目录，默认为：

```text
qemu-work/<kernel-id>/
```

可以用 `QEMU_WORK_DIR` 覆盖。这个目录不会写入 `kernel/`，也不会提交到
版本库。

每次启动会生成：

```text
Core-2.cpio
rootfs.cpio
ramdisk.cpio
hmbt.bin
boot_dtb_patched.dtb
cmdline.txt
tramp2.bin
```

此外还会生成 GDB、内核日志和 QEMU 运行期间的临时文件。

## 从解包资源重打包

`run-qemu.sh` 的第一步调用 `script/qemu/repack.py`，从解包资源重建 QEMU
需要的容器和镜像部分：

- `boot.img` 提供原始 CPIO 布局、名称、元数据和外层命令行；
- `boot/` 目录树提供文件内容；
- 重建 `uapps`、`Core-2`、`rootfs`、`ramdisk` 的 CPIO；
- 重建 HMBT 并更新 HMBT 头部中的区段大小；
- 生成 `cmdline.txt`、`tramp2.bin` 和 QEMU 使用的硬件 DTB。

重建时保留原始 CPIO 的名称、顺序、权限、时间戳和对齐方式。目录树中
新增的文件也会加入重打包结果。`boot.img` 是布局模板，实际文件内容来自
`boot/`。

## 内核补丁

二进制补丁按内核隔离，放在：

```text
kernel/<version>/<device>/qemu/patches.py
```

`run-qemu.sh` 只加载所选内核目录下的补丁文件。补丁文件定义：

```python
def apply(ctx):
    ...
```

`ctx` 提供：

| 成员 | 说明 |
|---|---|
| `ctx.read(path)` | 读取 `boot/` 下某个文件的内容 |
| `ctx.override(path, data)` | 用新内容替换 `boot/` 下某个文件 |
| `ctx.read_profile_file(name)` | 读取补丁目录中的辅助文件 |
| `ctx.shell` | 当前是否启用 shell 模式 |
| `ctx.usb_root` | 当前是否启用 USB 根磁盘 |
| `ctx.shell_delay` | shell 模式的启动延迟 |

补丁在打包前作用于文件内容，因此不会依赖重建后 CPIO/HMBT 中的固定
偏移。补丁应检查目标指令或文件头；不匹配时直接报错，避免把某个内核的
补丁应用到另一个内核。

K7 的补丁位于
[kernel/1.13.0/k7/qemu/patches.py](../kernel/1.13.0/k7/qemu/patches.py)。

## QEMU

默认使用项目内安装目录中的 `qemu/bin/qemu-system-aarch64`。如果该文件
不存在，`run-qemu.sh` 会调用 `build-qemu.sh` 把 QEMU 构建并安装到
`qemu/`。也可以通过 `QEMU_BIN` 指定已有的 QEMU。

打印日志说明：

- `[1/3]` 重打包所选内核资源并应用该内核的补丁；
- `[2/3]` 启动 QEMU；
- `[3/3]` 进入 GDB 阶段，恢复合并后的内核 DTB；
- 启动完成后输出 QEMU PID、串口日志和内核日志路径。

## 环境变量

| 变量 | 说明 |
|---|---|
| `QEMU_BIN` | 指定已有 QEMU 可执行文件 |
| `QEMU_GDB` | 指定 GDB |
| `QEMU_GDB_PORT` | GDB 端口，默认 1234 |
| `QEMU_WORK_DIR` | 覆盖工作目录 |
| `QEMU_CPU` | QEMU CPU 型号，默认 `cortex-a76` |
| `QEMU_ACCEL` | QEMU 加速器，例如 `kvm` |
| `QEMU_MACHINE` | QEMU machine 字符串，默认 `virt,gic-version=3` |
| `QEMU_SMP` | 客户机 CPU 数量，默认 1 |
| `QEMU_SHELL_DELAY` | shell 模式的启动延迟，默认 20 秒 |
| `QEMU_USB_DISK` | USB 根磁盘 |
| `QEMU_DATA_DIR` | QEMU pc-bios 数据目录 |
| `QEMU_INSTALL_DIR` | QEMU 安装目录，默认 `./qemu` |
| `QEMU_SP804_PROPS` | 传入当前 K7 DTB 合并辅助脚本的调试开关 |

旧的 `K7_*` 环境变量仍可作为兼容性回退使用，例如 `K7_QEMU`、
`K7_GDB` 和 `K7_SHELL_DELAY`。
