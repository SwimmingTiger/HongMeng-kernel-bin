# build-qemu.sh

`build-qemu.sh` 负责克隆、构建并安装 `run-qemu.sh` 使用的
QEMU for HongMeng kernel：

<https://github.com/SwimmingTiger/qemu-for-HongMeng-kernel>

目录约定：

```text
qemu-src/                QEMU 源码和构建目录
qemu-src/build/          Meson/Ninja 构建目录
qemu/                    QEMU 安装目录
qemu/bin/                安装后的可执行文件
qemu/share/qemu/         安装后的 QEMU 数据文件
```

## 用法

```bash
./build-qemu.sh
```

通常不需要直接运行它。`run-qemu.sh` 在 `qemu/bin/qemu-system-aarch64`
不存在时会自动调用这个脚本。

## 行为

1. 如果 `$QEMU_SRC_DIR` 下没有 QEMU 源码（没有 `configure`），执行
   `git clone --depth 1`。
2. 如果 `$QEMU_INSTALL_DIR/bin/qemu-system-aarch64` 已经存在，直接成功返回。
3. 在 `qemu-src/build` 中配置 QEMU，安装前缀固定为 `$QEMU_INSTALL_DIR`。
4. 执行 `ninja -C qemu-src/build install`。
5. 检查安装后的二进制，并检查它是否提供 `virt,xhci-sysbus` 选项。

默认配置参数：

```text
--target-list=aarch64-softmmu
--enable-kvm
--disable-werror
--enable-opengl
--enable-gtk
--enable-sdl
--enable-spice
--enable-slirp
--prefix=<项目>/qemu
```

安装前缀由脚本强制设为 `$QEMU_INSTALL_DIR`；即使通过
`QEMU_CONFIGURE_ARGS` 传入 `--prefix`，也会被替换为项目内的安装目录。

## 环境变量

| 变量 | 说明 |
|---|---|
| `QEMU_SRC_DIR` | QEMU 源码目录，默认 `./qemu-src` |
| `QEMU_INSTALL_DIR` | QEMU 安装目录，默认 `./qemu` |
| `QEMU_URL` | 克隆地址，默认使用上面的 GitHub 仓库 |
| `QEMU_REF` | 可选，克隆后检出的 commit、tag 或分支 |
| `QEMU_CONFIGURE_ARGS` | 覆盖默认的 `configure` 参数；安装前缀仍由脚本指定 |

## 依赖

需要主机提供 `git`、`ninja`、`meson`、`pkg-config` 以及 QEMU 配置参数
所需的其他开发包。启用 GTK/SDL/Spice 时，主机还需要对应的开发库。

## 重新构建

安装后的 `qemu/bin/qemu-system-aarch64` 存在时，脚本直接返回。需要重新构建
时，删除该文件后再运行；如果修改了 `QEMU_CONFIGURE_ARGS`，还需要删除
`qemu-src/build` 中的配置结果。
