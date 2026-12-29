# HongMeng-kernel-bin

本项目用于处理 HongMeng 内核相关的二进制镜像与容器。当前提供 K7 `boot.img`
解包、QEMU 运行和 QEMU 构建工具。

内核资源放在 `kernel/<version>/<device>/` 下。项目可以包含多个内核，
启动 QEMU 时必须显式选择其中一个。

## 工具

| 工具 | 说明 | 文档 |
|---|---|---|
| `boot-img-unpack.sh` | 将 K7 `boot.img` 解包到调用者当前目录，保留 CPIO 中间容器并递归展开；输出时去除成员名末尾的填充下划线 | [doc/boot-img-unpack.md](doc/boot-img-unpack.md) |
| `run-qemu.sh` | 选择指定内核，从解包资源重建运行所需容器、应用该内核自己的补丁，并用 QEMU 启动 | [doc/run-qemu.md](doc/run-qemu.md) |
| `build-qemu.sh` | 克隆、构建并安装 `run-qemu.sh` 使用的 QEMU fork | [doc/build-qemu.md](doc/build-qemu.md) |

## 目录结构

```text
boot-img-unpack.sh          解包入口
run-qemu.sh                 QEMU 启动入口
build-qemu.sh               QEMU 构建入口
script/
├── boot_img_unpack.py      解包实现
└── qemu/                   QEMU 启动辅助、DTB 合并与资源重打包
doc/                        工具与格式说明
kernel/                     各内核的镜像和解包资源
```

`qemu-src/` 是 QEMU 源码，`qemu/` 是 QEMU 安装目录，`qemu-work/` 是各内核的
QEMU 运行工作目录；这些目录不提交到版本库。

## 文档

- [boot-img-unpack.sh](doc/boot-img-unpack.md)：解包用法、参数、输出布局和规则。
- [run-qemu.sh](doc/run-qemu.md)：内核选择、QEMU 启动、资源重打包和内核补丁。
- [build-qemu.sh](doc/build-qemu.md)：QEMU 克隆与构建说明。
- [Linux 源码树与鸿蒙 Linux shim](doc/linux-source-and-shim.md)：Linux 源码树、
  LibLinux 和内核侧 Linux ABI shim 的关系与版本边界。
- [Core-2 CPIO 文件名下划线填充](doc/core-2-cpio-name-padding.md)：Core-2
  文件名下划线的来源分析。

## 文档约定

每个工具在 `doc/` 下维护独立文档；README 保留项目总览、工具入口和文档索引。
