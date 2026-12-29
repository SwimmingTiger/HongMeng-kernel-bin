# Core-2 CPIO 文件名下划线填充

本文记录对 K7 `boot.img` 内 Core-2 CPIO 文件名尾部下划线的分析。

分析对象：

- `boot.img` SHA-256：`fc18c90d7bd256ca7e0f2bffd7ec64cbfffeaa7d1dedc9f3bc2834c37dda9374`
- 从该镜像解出的 `elfloader.bin`
- Core-2 CPIO 中的文件名和数据布局

## 结论

Core-2 CPIO 里的 `kernel.elf_______`、`sysmgr.elf_______`、`idle.elf_`、
`uapps.cpio_______`、`dtb______/...` 中的下划线是**打包时追加的名字填充**，
不是文件名本身的语义。

- 逻辑文件名分别是 `kernel.elf`、`sysmgr.elf`、`idle.elf`、`uapps.cpio`、
  `dtb`。
- `elfloader` 查找这些文件时会跳过名字中的 `_`，或只比较前缀，因此能够命中
  带填充的条目。
- 下划线的作用是让 CPIO 成员的数据起点落在 8 字节边界上。
- Core-2 CPIO 的成员头部、数据起点和文件大小都按 8 字节排列；普通 newc
  CPIO 只要求 4 字节排列。

## 证据一：CPIO 解析器本身只要求 4 字节对齐

`elfloader.bin` 中偏移 `0x1d718` 处的函数解析 newc CPIO。它执行以下检查：

- 检查每个条目的开头是否为 `070701`；
- 从头部偏移 `0x5e`（94）读取 `c_namesize`；
- 从头部偏移 `0x36`（54）读取 `c_filesize`；
- 用 `110 + namesize` 计算名字结束位置，再通过 `~3` 掩码把数据起点对齐到
  4 字节；
- 通过 `TRAILER!!!` 判断归档结束。

关键代码如下：

```asm
// 数据起点按 4 字节对齐
and x24, x25, #0xfffffffffffffffc

// 下一个条目同样按 4 字节推进
and x9, x9, #0xfffffffffffffffc
```

这说明 CPIO 解析器并不需要 8 字节对齐。8 字节对齐是 Core-2 打包时额外施加
的布局约定，解析器能够兼容这种布局。

## 证据二：加载器查找名字时明确忽略下划线

`elfloader` 查找 `kernel.elf` 的函数位于偏移 `0x99a4`。它遍历归档节点，
逐个匹配 `k e r n e l . e l f`，并在匹配每个字符前循环跳过 `_`：

```asm
cmp  w13, #0x5f        ; '_'
b.eq 0x99dc

cmp  w13, #0x65        ; 'e'
...
cmp  w13, #0x6c        ; 'l'
...
cmp  w13, #0x66        ; 'f'
```

因此归档中的名字 `kernel.elf_______` 会匹配到加载器请求的
`kernel.elf`。

同一文件中，查找 `uapps.cpio` 的 `load_uappscpio` 函数（偏移 `0x9228`）使用
相同的跳过逻辑，也能匹配 `uapps.cpio_______`。

另外两处采用前缀比较：

| 加载器请求 | 查找函数偏移 | 比较长度 | 可匹配的归档名字 |
|---|---:|---:|---|
| `idle.elf` | `0x6338` | 8 | `idle.elf_` |
| `sysmgr.elf` | `0x65d8` | 10 | `sysmgr.elf_______` |

这些查找行为说明：加载器眼中的逻辑名字没有尾部下划线，下划线是归档名字的
填充字符。

## 证据三：Core-2 成员的 8 字节布局

newc CPIO 的记录结构为：

```text
[110 字节头部][name\0][补齐到 4 字节][数据][补齐到 4 字节]
```

数据起点相对记录开始位置为：

```text
data_offset = align4(110 + namesize)
namesize = len(name) + 1
```

如果要让数据起点满足 8 字节对齐，并且不依赖 CPIO 的 4 字节补齐字节，则需要：

```text
110 + (len(name) + 1) ≡ 0 (mod 8)
=> len(name) ≡ 1 (mod 8)
```

Core-2 CPIO 中的实际名字长度如下：

| 原逻辑名 | 原长度 | CPIO 中的名字 | 填充后长度 |
|---|---:|---|---:|
| `kernel.elf` | 10 | `kernel.elf_______` | 17 |
| `sysmgr.elf` | 10 | `sysmgr.elf_______` | 17 |
| `idle.elf` | 8 | `idle.elf_` | 9 |
| `uapps.cpio` | 10 | `uapps.cpio_______` | 17 |
| `dtb` | 3 | `dtb______` | 9 |
| `dtb/burbankoh.dtb` | 17 | `dtb______/burbankoh.dtb__` | 25 |
| `dtb/overlay.dtb` | 15 | `dtb______/overlay.dtb____` | 25 |

所有填充后的长度都满足 `len(name) % 8 == 1`。以 `kernel.elf` 为例：

```text
namesize = 17 + 1 = 18
110 + 18 = 128
```

因此该条目在 CPIO 中的头部从 8 字节边界开始，数据从偏移 `0x2cf50` 开始，
同样是 8 字节边界。如果名字不填充，`namesize` 为 11，数据会落在
`align4(110 + 11) = 124`，即只满足 4 字节对齐。

嵌套路径的长度也是同样规律。父目录 `dtb` 先被扩展为 `dtb______`（长度 9）；
子项在完整路径 `dtb______/burbankoh.dtb`（长度 23）基础上再补 2 个下划线，
得到长度 25，数据起点仍保持 8 字节对齐。

Core-2 中所有条目的头部位置、数据起点和记录大小都是 8 的倍数。文件内容也
按需补零到 8 字节，例如：

| 文件 | FDT `totalsize` | CPIO 记录大小 | 补零 |
|---|---:|---:|---:|
| `burbankoh.dtb` | 9707 | 9712 | 5 字节 |
| `overlay.dtb` | 305 | 312 | 7 字节 |

本镜像中的这些 ELF64 文件，其大小也恰好是 8 的倍数（节表按 64 字节条目
对齐）。

## 为什么使用下划线

CPIO 的名字字段以 NUL 结尾，`namesize` 包含这个 NUL。在不改变 CPIO 基本
格式的前提下，要改变数据起点只能增大名字字段的长度。`_` 是合法文件名
字符，而且加载器的查找代码明确跳过 `_`，因此打包器使用 `_` 作为填充字符，
既能调整名字长度，又不影响逻辑文件名的匹配。

下划线的数量没有类型含义，只取决于原名长度和对齐目标。`idle.elf` 只需补
1 个，`kernel.elf` 需要补 7 个，`dtb` 需要补 6 个。

## 为什么是 8 字节

Core-2 成员的内容包括 ELF64 和 DTB，按 8 字节边界访问这些结构更符合它们
通常的对齐方式。加载器的 CPIO 解析代码能够按 4 字节遍历，因此 8 字节不是
CPIO 解析器的硬性要求，而是 Core-2 这一层的打包布局约定。

生成 Core-2 CPIO 的打包工具不在 `boot.img` 内，因此无法从这个镜像直接看到
打包器的源码或选项。可以确认的是：Core-2 归档采用 8 字节布局，加载器通过
忽略 `_` 来兼容这种填充。

## 对解包工具的含义

- `kernel.elf_______` 是 CPIO 中的物理名字，逻辑名字是 `kernel.elf`。
- 解析或打包 Core-2 时，不能把尾部下划线当作文件名的一部分，也不能假定
  下划线数量固定。
- CPIO 容器文件本身保存物理名字；输出到文件系统时按加载器规则忽略填充
  下划线。
- 本项目的 `boot-img-unpack.sh` 在输出时去掉每个路径组成部分末尾的填充
  下划线，例如输出 `Core-2/kernel.elf`、`Core-2/dtb/burbankoh.dtb` 和
  `Core-2/uapps.cpio`；保留的 CPIO 容器文件内容保持原始字节不变。
- QEMU 资源重打包按原始 CPIO 布局重建容器，因此会恢复这些名字填充，
  以保持加载器使用的 8 字节对齐布局。
