# HongMeng-kernel-bin

本项目用于处理 HongMeng 内核相关的二进制镜像与容器。当前提供 K7 `boot.img`
解包工具。

## 工具

| 工具 | 说明 | 文档 |
|---|---|---|
| `boot-img-unpack.sh` | 将 K7 `boot.img` 解包到调用者当前目录，保留 CPIO 中间容器并递归展开；输出时去除成员名末尾的填充下划线 | [doc/boot-img-unpack.md](doc/boot-img-unpack.md) |

## 目录结构

```text
boot-img-unpack.sh          工具入口
script/boot_img_unpack.py   实现
doc/                        工具与格式说明
```

## 文档

- [boot-img-unpack.sh](doc/boot-img-unpack.md)：用法、参数、输出布局与解包规则。
- [Core-2 CPIO 文件名下划线填充](doc/core-2-cpio-name-padding.md)：Core-2 CPIO
  文件名下划线的来源分析。

## 文档约定

每个工具在 `doc/` 下维护独立文档；README 保留项目总览、工具入口和文档索引。
