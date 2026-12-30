# build-qcow2.sh

`build-qcow2.sh` 下载鸿蒙全量更新包，解开其中的分区镜像，直接在一个
qcow2 内创建 ext4 根文件系统，并把各分区内容解压进去。

生成的 qcow2 可以通过 `run-qemu.sh --usb-root` 作为 USB 根磁盘挂载，
配合 `kernel/` 下选择的内核启动，进入固件用户态的命令行终端。

**目前只启动命令行终端，不支持图形界面。** 启动时仍然是所选内核先启动，
再由 K7 的 USB 启动脚本 chroot 到 qcow2 中的固件根；固件的正常 init、
图形服务、网络管理服务等不会作为 PID 1 运行，也不会显示图形界面。

## 用法

`build-qcow2.sh` 的 OTA 地址由用户通过 `--url` 提供。比如下面的例子是鸿蒙PC Matebook Pro 7.0.0.130 SP9 固件，
你也可以换成实际抓包得到的其他全量更新包地址（抓包方法: https://hu60.cn/q.php/bbs.topic.107217.html#nav）：

```bash
./build-qcow2.sh \
  --url 'http://update.dbankcdn.com/download/data/pub_13/HWHOTA_hota_900_9/3e/v3/bcvgNVr4SCy6skxeUUOaYw/full/update_full_base.zip'
```

如果已经下载了全量包：

```bash
./build-qcow2.sh --zip update_full_base.zip
```

默认输出：

```text
img/rootfs.qcow2
```

ext4 根文件系统的默认虚拟容量为 100G，为后续下载和保存文件预留空间；
可以用 `--size` 调整。

`update.bin` 的解包使用
[update_unpackaging_tools](https://github.com/hu60t/update_unpackaging_tools)。
脚本会自动克隆到 `update_unpackaging_tools/`；也可以用 `--unpack-tool DIR` 指定
已有目录。该工具的解包方法见
[鸿蒙固件更新包 update.bin 解包工具](https://hu60.cn/q.php/bbs.topic.107055.html)。

## 启动（启用网络）

构建完成后，可用下面的命令启动并启用 QEMU 用户态网络：

```bash
./run-qemu.sh --kernel 1.13.0/k7 \
  --usb-root \
  --usb-disk img/rootfs.qcow2 \
  --usb-net
```

- `--usb-root` 把 qcow2 作为 USB 根磁盘挂载；
- `--usb-net` 添加 USB 网卡，必须和 `--usb-root` 一起使用；
- 启动后只是进入命令行终端，**目前不支持图形界面**；
- 客户机网卡是 `usb0`，QEMU user net 地址为 `10.0.2.15/24`，网关
  `10.0.2.2`，DNS `10.0.2.3`。这些由 K7 的 USB 启动脚本配置。

示例中进入 root shell 后，提示符为 `#`。可以执行：

```text
# id
uid=0(root) gid=0(root) groups=0(root)
# ifconfig usb0
usb0      Link encap:Ethernet  HWaddr 52:54:00:12:34:56  Driver rndis_host
          inet addr:10.0.2.15  Bcast:10.0.2.255  Mask:255.255.255.0
```

启动使用的内核来自 `kernel/` 下选择的内核目录，不是更新包里的
`boot.img`。更新包只提供用户态根文件系统。

## 依赖

Debian/Ubuntu 上可以安装：

```bash
sudo apt install curl unzip git python3 python3-xmltodict \
    python3-cryptography python3-asn1crypto \
    erofs-utils e2fsprogs util-linux kmod sudo
```

- `fsck.erofs` 来自 `erofs-utils`；脚本用它把 EROFS 直接解到挂载点。
- `mke2fs`、`debugfs`、`e2fsck` 来自 `e2fsprogs`。
- `qemu-img` 和 `qemu-nbd` 优先使用 `build-qemu.sh` 构建到 `qemu/bin/`
  的版本；找不到时再回退到 PATH（例如安装 `qemu-utils`）。
- 写入 qcow2 需要 sudo、`qemu-nbd` 和内核 nbd 模块，以及
  `qemu-nbd`/`mount` 所需的权限。
- `run-qemu.sh` 需要项目构建的 QEMU；缺少时 `run-qemu.sh` 会调用
  `build-qemu.sh`。

## 参数

| 参数 | 说明 |
|---|---|
| `--url URL` | 全量更新包地址；下载 `update_full_base.zip` |
| `--zip FILE` | 使用已经下载的全量包，不再下载 |
| `--output FILE` | 输出 qcow2，默认 `img/rootfs.qcow2` |
| `--work-dir DIR` | 下载和构建目录，默认 `ota-work` |
| `--unpack-tool DIR` | 使用已有的 `update_unpackaging_tools` 目录 |
| `--size SIZE` | ext4 虚拟容量，默认 `100G` |
| `--label LABEL` | ext4 卷标，默认 `firmware` |
| `--keep` | 构建成功后保留中间文件 |

`--url` 和 `--zip` 必须指定一个。下载的压缩包按 URL 哈希缓存到
`<work-dir>/downloads/<hash>/update_full_base.zip`；其他中间文件位于
`<work-dir>/build/`，构建成功后默认删除，`--keep` 会保留它们。

## 从镜像到根文件系统

脚本会识别 EROFS、ext2/ext3/ext4 文件系统，按下面的表合并。`system.img`
必须存在，其他镜像不存在时跳过：

| 源镜像 | 合并到 |
|---|---|
| `system.img` | `/` |
| `vendor.img` | `/vendor` |
| `chip_prod.img` | `/chip_prod` |
| `cust.img` | `/cust` |
| `patch.img` | `/patch_hw` |
| `sys_prod.img` | `/sys_prod` |
| `anco_hmos.img` | `/anco_hmos` |

构建时先用 `qemu-img create` 创建 qcow2，再用项目构建的 `qemu-nbd` 把
它映射成 `/dev/nbdN`，在设备上创建 ext4 并挂载。随后直接在该挂载点用
`fsck.erofs --extract`（或 `debugfs rdump`）展开各个分区镜像。因为
写入以 root 身份进行，文件属主、权限和时间戳会直接保留；完成后卸载、
用 `e2fsck -fn` 检查并断开 nbd。整个过程不需要 staging tree、
`mke2fs -d` 或 raw→qcow2 转换。

## 限制

- **只提供命令行终端，目前不支持图形界面。**
- 写入 qcow2 需要 sudo、`qemu-nbd` 和内核 nbd 模块；没有这些权限/模块
  的环境无法使用这个构建流程。
- 不是完整的固件启动：固件 init 不作为 PID 1 运行，图形、网络管理等
  运行时服务没有启动；K7 内核自己的 init 和内存根文件系统仍然先运行。

  更新包里的 `boot.img` 和内核不会被使用，启动使用的是 `kernel/` 下
  选择的内核。
- 生成的 qcow2 是单个 ext4 根文件系统，没有分区表，不是完整的设备磁盘。
- `preload`、`version`、`ai_model`、`modem_vendor`、`modem_driver`、
  `eng_system` 等分区没有合并；`/data` 不是固件的 HMFS userdata。
- 源镜像的扩展属性（例如 SELinux/hmmac 标签）没有保留；属主、权限和
  时间戳会保留。
- 运行时 param 服务没有启动。K7 USB 启动脚本会让 `param get const.*`
  从固件静态的 param 文件读取；这不等于完整运行时参数服务。
- 启动日志中可能看到 `HiLogBase: Can't connect to server. Errno: 2`；完整
  固件的 hilog/服务没有正常运行，但不影响命令行终端和网络。
