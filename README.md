# HongMeng-kernel-bin

本项目用于处理 HongMeng 内核相关的二进制映像与容器。

当前提供 K7 `boot.img` (由 coolapk[@zerotwo520](https://www.coolapk.com/u/3334188) / bilibili[@zerotwosure](https://space.bilibili.com/368060278) 发布的未加密 HongMeng Kernel 1.13.0 启动映像) 的
解包、QEMU 运行、QEMU 构建，以及从鸿蒙全量更新包构建 rootfs.qcow2 的工具。

内核资源放在 `kernel/<version>/<device>/` 下。项目可以包含多个内核，
启动 QEMU 时必须显式选择其中一个。

## 工具

| 工具 | 说明 | 文档 |
|---|---|---|
| `boot-img-unpack.sh` | 将 K7 `boot.img` 解包到调用者当前目录，保留 CPIO 中间容器并递归展开；输出时去除成员名末尾的填充下划线 | [doc/boot-img-unpack.md](doc/boot-img-unpack.md) |
| `run-qemu.sh` | 选择指定内核，从解包资源重建运行所需容器、应用该内核自己的补丁，并用 QEMU 启动 | [doc/run-qemu.md](doc/run-qemu.md) |
| `build-qemu.sh` | 克隆、构建并安装 `run-qemu.sh` 使用的 QEMU fork | [doc/build-qemu.md](doc/build-qemu.md) |
| `build-qcow2.sh` | 下载全量 OTA 包，解包并生成可通过 USB 根方式启动的固件根 qcow2 | [doc/build-qcow2.md](doc/build-qcow2.md) |

## 下载华为官方固件、转换为 qcow2 磁盘镜像并启动

`build-qcow2.sh` 的 OTA 地址由用户通过 `--url` 提供。比如下面的例子是鸿蒙PC Matebook Pro 7.0.0.130 SP9 固件，
你也可以换成实际抓包得到的其他全量更新包地址（抓包方法: https://hu60.cn/q.php/bbs.topic.107217.html#nav）：

```bash
# 构建修改版QEMU仿真器
./build-qemu.sh

# 从鸿蒙PC Matebook Pro 7.0.0.130 SP9 固件构建虚拟磁盘
./build-qcow2.sh --url 'http://update.dbankcdn.com/download/data/pub_13/HWHOTA_hota_900_9/3e/v3/bcvgNVr4SCy6skxeUUOaYw/full/update_full_base.zip'

# 在仿真器里启动鸿蒙内核并进入虚拟磁盘（目前仅限命令行环境）
./run-qemu.sh --kernel 1.13.0/k7 --usb-root --usb-disk img/rootfs.qcow2 --usb-net
```

创建镜像时优先使用 `qemu/bin/` 下的 `qemu-img` 和 `qemu-nbd`，写入 qcow2 会通过 sudo 执行 qemu-nbd/mount。
完整依赖、参数和限制见 [doc/build-qcow2.md](doc/build-qcow2.md)。

启动时通过`--usb-net` 启用客户机网络（`usb0`，QEMU user net），完整参数见 [doc/run-qemu.md](doc/run-qemu.md)。

**目前启动后只是进入命令行终端，不支持图形界面。**
**目前也不支持KVM加速，不支持多核，所以运行较慢，有待后续优化。**

等仿真器出现 `#` 命令提示符，就可以开始执行命令了，比如：

```
# 检查内核版本
uname -a

# 检查当前启动的进程
ps -Af
```

你可能会发现存在 `devhost.elf /lib/libdh-linux.so.6.6-oh` 进程，它是鸿蒙的 Linux 驱动容器，
来自 Linux 的驱动代码运行在它里面，但普通应用程序并不运行在它里面。

普通应用程序运行在鸿蒙微内核自己实现的 Linux 兼容层里面，
文件是 [kernel/1.13.0/k7/boot/Core-2/kernel.elf](kernel/1.13.0/k7/boot/Core-2/kernel.elf)。

两者的具体区别详见 [doc/linux-source-and-shim.md](doc/linux-source-and-shim.md)。

### 安装 Harmonybrew

出现 `#` 命令提示符后执行以下命令即可安装 [Harmonybrew](https://harmonybrew.atomgit.com/)：

```
zsh -c "$(curl -fsSL https://harmonybrew.atomgit.com/install.sh)"

echo 'eval "$(/storage/Users/currentUser/.harmonybrew/bin/brew shellenv)"' >> ~/.zshrc
echo 'eval "$(/storage/Users/currentUser/.harmonybrew/bin/brew shellenv)"' >> ~/.mkshrc
echo 'eval "$(/storage/Users/currentUser/.harmonybrew/bin/brew shellenv)"' >> ~/.bashrc

eval "$(/storage/Users/currentUser/.harmonybrew/bin/brew shellenv)"

brew help
```

目前不支持 KVM 加速，并且只能开一个 CPU 核心，所以 `brew install` 安装相当慢，请耐心等待。

### 如何退出仿真器？

连续输入两次 `exit` 并回车即可退出仿真器，第一次会退回 initramfs  MINISHELL，第二次会关机。

## 目录结构

```text
boot-img-unpack.sh          boot.img解包工具
run-qemu.sh                 从解包后的镜像启动QEMU仿真器
build-qemu.sh               构建QEMU仿真器
build-qcow2.sh              从全量 OTA 到固件根 qcow2 构建入口
script/
├── boot_img_unpack.py      解包实现
├── ota/                    OTA 分区合并与文件权限恢复
└── qemu/                   QEMU 启动辅助、DTB 合并与资源重打包
doc/                        工具与格式说明
kernel/                     各内核的镜像和解包资源
```

`qemu-src/` 是 QEMU 源码，`qemu/` 是 QEMU 安装目录，`qemu-work/` 是各内核的
QEMU 运行工作目录；`ota-work/` 是 OTA 下载和构建目录，
`update_unpackaging_tools/` 是自动克隆的 OTA 解包工具，`img/` 存放生成的
`rootfs.qcow2`。这些目录不提交到版本库。

## 文档

- [boot-img-unpack.sh](doc/boot-img-unpack.md)：解包用法、参数、输出布局和规则。
- [run-qemu.sh](doc/run-qemu.md)：内核选择、QEMU 启动、资源重打包和内核补丁。
- [build-qemu.sh](doc/build-qemu.md)：QEMU 克隆与构建说明。
- [build-qcow2.sh](doc/build-qcow2.md)：下载全量 OTA 包、合并固件根并生成
  qcow2，以及命令行启动（含网络）说明。
- [Linux 源码树与鸿蒙 Linux shim](doc/linux-source-and-shim.md)：Linux 源码树、
  LibLinux 和内核侧 Linux ABI shim 的关系与版本边界。
- [Core-2 CPIO 文件名下划线填充](doc/core-2-cpio-name-padding.md)：Core-2
  文件名下划线的来源分析。

## 文档约定

每个工具在 `doc/` 下维护独立文档；README 保留项目总览、工具入口和文档索引。
