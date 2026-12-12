# TW220 用的 GRUB 2.14（aarch64-efi）

给 **Robo & Kala Ntmer TW220**（SC8280XP / 8cx Gen 3，UEFI + Secure Boot 锁定）准备的
GRUB。选择 GRUB 的原因（见 `q8b/TW220与Q8B设备树对比.md`）：TW220/Q8B 走 EL2 时
systemd-boot 会校验镜像类型为 `EfiBootServicesCode`，chainload 自研载荷（如 sltest.efi）
会被挡；GRUB 的 `chainloader` 没有这个问题。

## 1. 源码与版本

| 项 | 值 |
|---|---|
| 版本 | **GNU GRUB 2.14**（ftp.gnu.org 上最新稳定版，发布日期 2026-01-14） |
| 文件 | `packages/grub-2.14.tar.xz`（7,725,668 B） |
| SHA256 | `bc8d3c73535b8838d8c8e2654d73edc4e6ae8c8acdb45d5df5dc9a1547446d43` |
| 下载 | `https://ftp.gnu.org/gnu/grub/grub-2.14.tar.xz`（分块并发下载，单连接限速同内核那次） |

## 2. 编译方式：原生 aarch64 构建

构建机是 **Debian 13 arm64**（VM 或原生），本身就是 aarch64，所以**不需要交叉
工具链**，直接用 `--target=aarch64 --with-platform=efi`：

```bash
AWK=/usr/bin/gawk ./configure --target=aarch64 --with-platform=efi --disable-werror --prefix=/var/tmp/grub-inst
make -j7 && make install DESTDIR=/var/tmp/grub-root
```

- gcc 14.2.0 / binutils 2.44，`-j7`，全量编译约 2 分钟。
- **踩到的坑**：Debian 默认 `awk` 是 **mawk**，没有 `asorti()`，GRUB 的 `genmoddep.awk`
  用到它，首轮编译在 `moddep.lst` 阶段报
  `mawk: ./genmoddep.awk: line 110: function asorti never defined` → `Error 2`。
  装 `gawk` 并在 configure 时传 `AWK=/usr/bin/gawk` 后正常。
- 另一个坑：`devicetree` 命令属于 **`fdt`** 模块（不存在 `devicetree.mod`）；
  `efi` 也不是模块（EFI 平台已内建）。

## 3. 产物

| 产物 | 说明 |
|---|---|
| `out/grubaa64.efi` | **PE32+ EFI application / Aarch64**；单文件版 = GRUB 本体 + 上面那批模块 + **内嵌引导头**（`deploy/tw220-grub.cfg`，菜单本体在 ESP 根 `/grub.cfg`） |
| `out/grub-arm64-efi-toolchain.tar.gz` | 18.7 MB，`grub-install` / `grub-mkimage` / `grub-mkstandalone` 等工具 + **243 个 `.mod` 模块**（完整 `arm64-efi` 平台目录） |

内嵌模块清单：`normal linux fdt chain search search_label search_fs_uuid part_gpt part_msdos
fat ext2 all_video gfxterm gfxmenu font serial terminal test echo ls cat configfile reboot
halt sleep date gzio xzio lzopio`。

## 4. 为什么这样算「支持 TW220」

1. **aarch64-efi 目标**：产物是 AArch64 PE32+，能被 TW220 的 EDK2 UEFI 直接加载。
2. **`fdt` 模块（`devicetree` 命令）**：TW220 固件只给 ACPI、不提供设备树。菜单里先用
   `devicetree` 装 `sc8280xp-ntmer-tw220.dtb` 到 EFI 配置表，再 `linux` 加载 EFI-stub 内核，
   内核 stub 就会取这份 FDT —— 少了这一步，内核起来后找不到硬件。
3. **`linux` 命令 + EFI-stub 内核**：`kernel/out/Image` 带 PE 头（`CONFIG_EFI_STUB=y`），
   GRUB 会把它当 EFI 应用装载。
4. **`chain` 模块**：chainload EwokOS loader、`slone.efi`（EL2 Secure Launch 引导链）、
   USB 介质与离线恢复 EFI，正好绕开 systemd-boot 的类型校验。
5. **显示与串口**：菜单走 gfxterm + 内嵌 32px 字体直出内屏；`serial` 模块保留，
   需要时可在 `grub>` 命令行切串口终端（115200，USB-C 调试口 / EUD）取证。

## 5. 上机部署（Secure Boot 锁定）

TW220 盘上是 GPT + ESP，`PK/KEK/DB` 在板载 SPI NOR 里写死，必须走 `dbupdate` + shim 链：

```
ESP/
├── grub.cfg                   # ← deploy/tw220-grub-menu.cfg（生效菜单，引导头 configfile 加载）
└── EFI/
    ├── BOOT/BOOTAA64.EFI      # 厂商签名的 shim 16.1（不是我们编的这个）
    └── tw220/
        ├── grubaa64.efi       # ← 本产物，先用 MOK 私钥签名
        └── MOK.der
```

1. 把 `MOK.der` 让 MOK manager 注册进 MOK list（`mokutil --import`，或 shim 引导时按提示 enroll）。
2. 用同一把 MOK 私钥签名 GRUB：

   ```bash
   sbsign --key MOK.key --cert MOK.crt --output grubaa64.efi.signed out/grubaa64.efi
   # 或 sbvarsign? 不需要；shim 只校验 PE 签名
   ```

3. `shim → grubaa64.efi.signed → grub.cfg` 里 `devicetree` + `linux` 加载内核；
   内核若也走 Secure Boot 校验，需同样签（通常做法是把内核+dtb+initrd 打成 **UKI** 再签，
   或用 `linux` 直接加载已签名的内核 PE）。
4. 若要 `grub.cfg` 独立于 EFI 二进制（改菜单不用重编），用工具链包里的 `grub-install`
   生成完整布局：`tar xzf out/grub-arm64-efi-toolchain.tar.gz -C /tmp/gt` 后
   `PATH=/tmp/gt/bin:$PATH grub-install --target=arm64-efi --efi-directory=<ESP> --bootloader-id=tw220`。

注意：本产物**未签名**。没 enroll 自己的 MOK 之前，Secure Boot 开着的 TW220 会拒绝加载它
（要么先 dbupdate + shim，要么临时关 SB 验证功能）。

## 6. 菜单架构（引导头 + ESP 菜单）

内嵌进 EFI 的只是**引导头** `deploy/tw220-grub.cfg`：gfxterm + 大字体、USB 键盘枚举等待、
定位 ESP 后 `configfile /grub.cfg` 加载真正的菜单；ESP 菜单缺失时走内置兜底
（Recovery / Reset / Poweroff）。

生效菜单源文件是 `deploy/tw220-grub-menu.cfg`（部署为 ESP 根 `/grub.cfg`），8 项：

| 项 | 作用 |
|---|---|
| `Ewokos` | chainload 原厂微内核系统 loader |
| `Linux`（默认） | chainload `slone.efi` → Secure Launch → EL2 内核（硬件 KVM）；失败两层自动回落 EL1 |
| `Linux (EL1)` | 同一套系统跑在 QHEE 之下的 EL1（回落路径） |
| `Boot from USB` | 扫 hd1..hd9 的 `EFI/BOOT/BOOTAA64.EFI` 并 chainload |
| `Rescue Mode (shell)` | busybox 交互 shell（initrd 自带 wifi） |
| `Recovery` | 子菜单：离线恢复 Restore KEEP /home / Restore FULL wipe |
| `Reboot` / `Shutdown` | GRUB 自带 `reboot` / `halt`，不依赖任何分区文件 |

**改菜单只改 ESP 上 `/grub.cfg`，不用重新构建/签名/刷 EFI**；只有改引导头本身
（字体、USB 等待、兜底菜单）才需要重跑 `deploy/build-scripts/build-grub-efi.sh`。

## 7. 目录结构 / 复现

```
grub/
├── README.md                       # 本文件
├── packages/grub-2.14.tar.xz       # 官方源码包
├── build-scripts/
│   ├── fetch-source.sh             # 分块并发下载（复用 kernel 那套）
│   ├── chunk-worker.sh
│   └── build-grub.sh               # 解压后：configure + make + install + mkstandalone
└── out/
    ├── grubaa64.efi
    └── grub-arm64-efi-toolchain.tar.gz
```

复现：

```bash
# 1) 下载（已完成，可跳过）
bash grub/build-scripts/fetch-source.sh "https://ftp.gnu.org/gnu/grub/grub-2.14.tar.xz" grub-2.14.tar.xz 24

# 2) 解压到 VM 本地盘（大小写敏感）
bash -lc 'cd /var/tmp && rm -rf grub-2.14 && tar -xf ~/work/tw220/grub/packages/grub-2.14.tar.xz'

# 3) 编译 + 出单文件 EFI
bash -lc 'bash ~/work/tw220/grub/build-scripts/build-grub.sh'
```

依赖：`build-essential bison flex gettext gawk pkg-config python3`（其余 GRUB 会自己跳过）。
