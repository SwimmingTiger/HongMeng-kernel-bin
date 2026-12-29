# boot-img-unpack.sh

`boot-img-unpack.sh` 是 K7 `boot.img` 的解包脚本。**输出固定写入调用者当前
所在目录**。

- 入口脚本：`boot-img-unpack.sh`
- 实现：`script/boot_img_unpack.py`

脚本保留 CPIO 中间容器：顶层容器 `xxx.cpio` 展开为同名目录 `xxx/`；嵌套
CPIO 容器保留在它的父目录中，并在父目录下展开。输入的 `boot.img`、外层
gzip 容器和 HMBT 容器本身作为输入，不作为输出写入。

## 用法

```bash
cd /path/to/output-directory
/path/to/HongMeng-kernel-bin/boot-img-unpack.sh /path/to/boot.img
```

也可以先把 `boot.img` 放进目标目录，再用绝对/相对路径调用脚本：

```bash
/path/to/HongMeng-kernel-bin/boot-img-unpack.sh
```

参数：

| 参数 | 说明 |
|---|---|
| `BOOT_IMG` | 要解包的 `boot.img`；省略时使用当前目录下的 `./boot.img` |
| `-f, --force` | 当前目录已存在同名输出时允许替换这些输出 |
| `-q, --quiet` | 减少进度输出 |

输入的 `boot.img` 只作为源文件读取。目标目录中的其他文件保持不变；
`--force` 只替换下面列出的脚本输出项。

## 输出布局

在当前目录生成：

```text
hmbt_stub.bin             HMBT 入口桩，0xD0 字节
elfloader.bin             HMBT 末尾的 elfloader，0x35000 字节
hardware.dtb              boot.img 外层硬件 DTB
Core-2.cpio               HMBT 中 Core-2 区域的 CPIO 容器
Core-2/                   Core-2.cpio 的原样展开
├── dtb/
│   ├── burbankoh.dtb
│   └── overlay.dtb
├── idle.elf
├── kernel.elf
├── sysmgr.elf
├── uapps.cpio            Core-2 内部嵌套的 CPIO 容器，保留在父目录
└── uapps/                由 Core-2/uapps.cpio 展开
rootfs.cpio               HMBT 中 rootfs 区域的 CPIO 容器
rootfs/                   rootfs.cpio 的原样展开，符号链接为真实 symlink
ramdisk.cpio              外层 vendor ramdisk 的 CPIO
ramdisk/                  ramdisk.cpio 的展开内容
```

## 解包规则

- 先写出所有顶层产物和 CPIO 容器，再对每个写出的文件读取开头 6 字节：
  匹配 `070701` 或 `070702` 时，按 CPIO 展开到其父目录下的同名目录。
- 每写出一个 CPIO 成员后执行同样的检测；成员是 CPIO 时继续展开。
  容器文件本身保留。
- 待展开的容器使用队列迭代处理，展开层级由归档内容决定。
- 容器识别只依据文件开头的 CPIO magic，成员按 CPIO 归档自身结构解析。
- CPIO 成员路径的每个组成部分都会去掉结尾的连续 `_`，中间的下划线保留。
  例如 `kernel.elf_______` 输出为 `kernel.elf`，
  `dtb______/burbankoh.dtb__` 输出为 `dtb/burbankoh.dtb`，
  `uapps.cpio_______` 输出为 `uapps.cpio`。
- 由全下划线组成的组成部分保持原样，避免产生空文件名。
- 嵌套容器 `uapps.cpio` 展开为 `uapps/`：目录名来自容器文件名，
  去掉 `.cpio` 后缀。
- `Core-2/uapps.cpio` 保留在 `Core-2/`，其内容展开到 `Core-2/uapps/`；
  顶层只包含顶层容器及其展开目录。
- CPIO 中的符号链接恢复为真实 symlink。
- 解包在调用者当前目录内的隐藏临时目录中完成，成功后移入输出；
  不使用 `/tmp`。

## 支持范围

外层解析 K7 的 `HARMONY!` 格式，即 `0x800` 处 gzip kernel + HMBT。内层文件
以 newc CPIO magic 开头时继续递归展开；其他容器格式需要对应的解析器。

## 相关文档

- [Core-2 CPIO 文件名下划线填充](core-2-cpio-name-padding.md)：
  分析 `kernel.elf_______` 等名字中下划线的来源，以及 `elfloader` 如何按
  逻辑名查找这些文件。
