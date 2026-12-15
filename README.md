# TW220（Robo & Kala Ntmer TW220 / SC8280XP）自维护 Linux

在出厂锁 Secure Boot 的 TW220 平板上跑起一套可自维护的 arm64 Linux：自编 Debian 7.2.12 内核、
Ubuntu 26.04 LTS 桌面（GNOME/Wayland，历史路线为 Debian 13.7）、GRUB + MOK 签名启动链，
默认跑在 EL2（硬件 KVM 可用），内屏由 `msm`（DPU/DSI/面板驱动）接管，与原厂 EwokOS 双系统共存。

## 目录

| 目录 | 内容 |
|---|---|
| `kernel/` | 内核源码改动（只跟踪改过的文件，见下）、编译脚本、README（配置项与踩坑记录） |
| `kernel-patchs/` | 以 7.2.12 基线整理的内核补丁序列（12 个，可 `git am` / `patch -p1`，含 README 与 `apply-all.sh`） |
| `deploy/` | ESP 布局、GRUB 菜单、部署脚本、最小 initramfs、`deploy/README.md`（完整部署记录） |
| `firmware/` | 设备固件根目录（**全部入库**）：`qcom/sc8280xp/Ntmer/tw220/` 原厂子系统固件、`ath11k`+`qca` WiFi 固件、a660 GPU 固件；索引见 `firmware/README.md` |
| `rootfs/` | Linux 系统盘构建：现行 Ubuntu 26.04 路线（`ubuntu-2604/` 00→70 脚本链）+ 历史 Debian DVD ISO 路线 |
| `grub/` | GRUB 源码获取与交叉构建（`patch-efidisk-ioalign.py` 修固件 IoAlign 问题） |
| `sign/` | MOK 密钥生成、`sbsign` 签名流程（私钥在 `sign/keys/`，**不入库**） |
| `disk-backup/` | 原厂 ESP/GPT 备份（不入库） |
| `arm64pe/` | ARM64 UEFI 救援盘构建工具箱（gaokun3 / 华为 MateBook E Go，代码 + 内核补丁；`out/` 与 vendor 预编译件不入库） |

## 关于 `kernel/linux-7.2.12/`

完整源码树约 1.7 GB（Debian `linux-source-7.2`），不进版本库。仓库里只跟踪我们真正改过的
10 个文件，因此新增改动后要用 `git add -f <path>` 显式加入：

```bash
git add -f kernel/linux-7.2.12/drivers/gpu/drm/panel/panel-sharp-n1-rm69380.c
```

当前跟踪的改动：

- `drivers/gpu/drm/panel/panel-sharp-n1-rm69380.c`（新增，Sharp N1 / RM69380 双 DSI 面板驱动）
- `drivers/gpu/drm/panel/Kconfig`、`Makefile`（`CONFIG_DRM_PANEL_SHARP_N1_RM69380`）
- `drivers/gpu/drm/msm/msm_fbdev.c`（补 `FBINFO_VIRTFB`，msm 接管后 console 才能出字）
- `drivers/net/wireless/ath/ath11k/mac.c`（固件生成 `00:03:7f:*` MAC 时改用 SoC 串号派生稳定地址，见 kernel/README 2026-11-12 节）
- `arch/arm64/boot/dts/qcom/sc8280xp-ntmer-tw220.dts`（显示节点、`vreg_l2b`、WiFi 相关）
- `arch/arm64/boot/dts/qcom/sc8280xp.dtsi`（venus 描述）、`.../dts/qcom/Makefile`（新 dtb 条目）
- `drivers/firmware/qcom/qcom_scm.c`（qseecom allowlist 加 `ntmer,tw220`；EL2 下 SMC 补 SMCCC client ID）
- `drivers/remoteproc/qcom_q6v5_pas.c`（无固件名时从 host 启动 Q6，见补丁 0011）

## 不入库的东西

`iso/`（4 GB 系统 ISO）、`kernel/packages/`、`grub/packages/`、各 `*/out/`（编译与签名产物）、
`deploy/assets/`、`disk-backup/`、`sign/keys/`（MOK 私钥）、`arm64pe/out/` 与
`arm64pe/vendor/` 里的预编译件（Image/模块/dtb，补丁与 config 仍入库）。理由见 `.gitignore` 注释。

`firmware/` **全部入库**（Ntmer 原厂子系统固件 + ath11k/qca WiFi + a660 GPU，约 43 MB；
跨 OEM 实验副本已于 2026-11-16 移出），索引与校验见
`firmware/README.md`、`firmware/SHA256SUMS`。

## 完整部署方案（裸盘 → EwokOS + Linux 双系统）

整盘重建/迁移的标准流程。所有磁盘脚本都在 **arm64 Linux 构建机（VM 或原生，推荐 Debian 13）上以 root 跑**，
设备 NVMe 盘经 USB 盒子挂进构建机（出现为 `/dev/sdX`）；脚本按 GPT 分区名认盘，绝不默认 sda。
细节台账见 `deploy/README.md`，本节只给顺序和入口。

### 0. 前置：外部输入与构建环境

仓库只有脚本/补丁/配置，以下输入需自备（均不入库）：

| 输入 | 用途 | 来源 |
|---|---|---|
| `linux-source-7.2` deb | 内核源码 | `kernel/build-scripts/fetch-source.sh`（URL/SHA256 见 kernel/README §1） |
| `ubuntu-base-26.04.1-base-arm64.tar.gz` | Linux 基线 rootfs | Ubuntu 官方 cdimage（`BASE_TARBALL=` 指定） |
| 厂商签名 shim 16.1 + MokManager | Secure Boot 链第一环 | 原厂盘/厂商包，留档 `deploy/assets/`（Fedora shim 在本机不可用） |
| EwokOS loader + payload | 原厂系统引导 | EwokOS 项目（q8b 机器）构建，留档 `deploy/assets/ewokos/` |
| `tcblaunch.exe`（**必须 26100.9457**） | EL2 Secure Launch TCB 载荷 | 本地留档 `.buildlog/tcblaunch/`，打包时强制校验哈希 |
| slbounce 上游源码 + gnu-efi | EL2 引导链构建 | 本地留档 `.buildlog/slbounce/` |
| MOK 密钥 | 签名 GRUB/内核/EwokOS loader | `sign/build-scripts/gen-mok-key.sh` 自生成（私钥绝不入库） |

```bash
sudo bash kernel/build-scripts/install-build-deps.sh   # 内核构建依赖
sudo bash sign/build-scripts/install-sign-tools.sh     # sbsign/mokutil 等
bash sign/build-scripts/gen-mok-key.sh                               # MOK.key/crt/der
```

### 1. 磁盘备份（阶段 A，只读）

```bash
sudo bash deploy/build-scripts/disk-backup.sh
```

产出到 `$BACKUP_DIR`（disk-layout.conf 定义）：`gpt-backup.bin`、分区表/blkid 快照、
5 个分区全量 tar（esp/boot/ewokos/rootfs/recovery）+ 逐文件 sha256 清单。**全程只读，不动盘。**
原厂 ESP/GPT 的历史存档在 `disk-backup/`，任何时候不要删。

### 2. 格式化 / 创建分区表 / 创建分区（阶段 B，★破坏性★）

```bash
sudo bash deploy/build-scripts/disk-init.sh
```

抹旧表 → 重建 5 分区 GPT → 格式化。三道闸门缺一不执行：现有表特征核对（扇区数/磁盘 GUID/
分区名）、阶段 A 备份产物齐全、盘上无挂载点。目标布局（`disk-layout.conf`）：

| 分区 | 大小 | 文件系统 | 内容 | 关键标识 |
|---|---|---|---|---|
| p1 EFI | 256M | FAT32 | shim/GRUB/MokManager + `/grub.cfg` 菜单 | 卷 ID `A022-7755` |
| p2 BOOT | 2G | FAT32 | 两系统共用 kernel/initramfs + EwokOS loader/payload | 卷 ID `B007-2026`，类型码 **EA00** |
| p3 EWOKOS | 8G | ext3 | 原厂 EwokOS 系统 | 类型码 **8305**（Linux root arm64） |
| p4 LINUX | 剩余-8G | ext4 | Linux rootfs | PARTUUID `12646726-…`（fstab/GRUB 引用） |
| p5 RECOVERY | 8G | FAT32 | 离线恢复镜像（见第 7 步） | 卷 ID `5EC0-2026` |

PARTUUID/卷 ID 多数沿用旧值，所以 GRUB 菜单和 rootfs fstab 一行不用改；**改了必须同步**
`deploy/tw220-grub-menu.cfg`、引导头 `deploy/tw220-grub.cfg`（BOOT 卷 ID 写死在 EFI 里，改它要重编 EFI）
和 rootfs `/etc/fstab`。

### 3. 构建启动链与内核

```bash
bash kernel/build-scripts/prepare-source.sh    # 解压源码 + 打全部补丁 + 装 config
bash kernel/build-scripts/build.sh             # EL1 Image + dtbs + 模块包
bash kernel/build-scripts/build-el2.sh         # Image-el2 + EL2 dtb（EL2 默认项需要）
bash deploy/build-scripts/build-grub-efi.sh    # GRUB EFI（内嵌引导头）+ MOK 签名
bash deploy/build-scripts/build-initramfs.sh   # 救援/恢复 initramfs（busybox+wifi）
bash deploy/build-scripts/build-sl-efi.sh      # slone/slbounce 等 EL2 引导链 EFI
bash sign/build-scripts/sign-efi.sh \
    kernel/out/Image deploy/out/Image                        # 内核签名（改了内核要重签；该脚本默认签 GRUB）
```

`build.sh` 与 `build-el2.sh` **必须一起重跑**（两个 Image 共用一棵模块树，只跑一个会旧内核配新模块）。
首次上机还要把 MOK.der enroll 进固件：shim 首启进 MokManager `Enroll key from disk`，
或已有 Linux 时 `mokutil --import MOK.der` 后重启确认。

### 4. 拷贝文件 / 恢复分区（阶段 C→D→E）

```bash
sudo bash deploy/build-scripts/disk-restore.sh   # C：白名单铺回 + 刷新 GRUB/菜单
sudo bash deploy/build-scripts/disk-verify.sh    # D：分区表/IDs/fsck/逐字节核对
bash deploy/build-scripts/disk-cleanup.sh        # E：校验 PASS 后才删临时备份
```

铺回映射：ESP ← 白名单（shim/GRUB/MokManager/MOK.der + 新 `/grub.cfg`，**不进** Windows 残留）；
BOOT ← `/linux/{Image,initrd.img,dtb}` + `/q8b/` payload + `/EFI/EWOKOS/` loader；
EWOKOS/LINUX/RECOVERY ← 备份全量。
**从零装系统**（没有备份可恢复）时：阶段 B 后跳过本步的全量恢复，ESP/BOOT 按上面映射手工铺
（或从另一块已备好的盘拷贝），再走第 5、6 步装系统。
注意 `deploy-to-esp.sh` 是旧布局时代脚本（内核/EwokOS 放 ESP），现行布局以 `disk-restore.sh`
为准，前者仅作存档；`ONLY_INITRD=1` 单刷 initrd 的用法仍有效。

### 5. 安装 EwokOS 系统

- **引导件放 BOOT（FAT32）**：`/EFI/EWOKOS/BOOTAA64.EFI`（loader，MOK 签名）+
  `/q8b/KERNEL.BIN`、`/q8b/INITRAMFS.IMG`（payload）。loader 只在**自己被加载的卷**按
  `\q8b\` → `\` → `\EFI\BOOT\` 找 payload，且只认固件 SimpleFileSystem（FAT）——所以
  BOOT 必须 FAT32，ESP 不放任何 EwokOS 文件。GRUB `Ewokos` 项 chainload BOOT 上的 loader。
- **p3 EWOKOS**：原厂 EwokOS 系统分区，内容来自阶段 A 备份（`ewokos.tar.gz`）或原厂盘。
- **类型码是硬约束**：EwokOS sdfsd 按「第一个 Linux rootfs 家族类型 GUID」选 rootfs 分区。
  p2 必须 EA00（Linux /boot）、p3 必须 8305（Linux root arm64）；p2 若用 8300 会被抢先
  命中，EwokOS 把 FAT32 的 BOOT 当 ext3 挂载失败 → 卡死在 loader 尾帧（实机踩过）。
- loader 是自制 PE，`sbsign` 报 "gaps between PE/COFF sections" 属正常，以 `sbverify`
  结论为准。基准哈希留档 `deploy/assets/ewokos/`，`disk-verify.sh` 会对账。

### 6. 安装 Linux 系统

**现行路线：Ubuntu 26.04.1 LTS + GNOME**（`rootfs/build-scripts/ubuntu-2604/`，VM 里 root 跑）：

```bash
sudo bash 00-chroot-env.sh        # 展开 ubuntu-base + apt 源 + bind /dev /proc /sys
sudo bash 10-install-desktop.sh   # ubuntu-desktop-minimal + 补齐组件（约 948 包）
sudo bash 20-configure-system.sh  # 主机名/用户/locale/fstab/GDM（需 TW220_PASS 环境变量）
sudo bash 30-kernel-modules.sh    # 铺 7.2.12 模块 + depmod（MODTAR= 指定模块包，缺它直接退出）
sudo bash 40-package-rootfs.sh    # 打包 tar.zst + 包清单
sudo bash 50-deploy-rootfs.sh --yes   # ★破坏性★ 按 PARTUUID 认盘，只重写 LINUX(p4)
# 写盘后在线修补：60-install-missing.sh → 61-desktop-extras.sh → 70-customize.sh（定制清单）
```

只重写 p4，EFI/BOOT/EWOKOS/RECOVERY 全不动，GRUB 菜单零改动。内核保留自编 7.2.12
（Ubuntu 官方内核没有 RM69380 面板驱动）。首启检查清单见 ubuntu-2604/README §6。

**历史路线：Debian 13.7 DVD ISO**（`rootfs/build-scripts/` 的 `chroot-do.sh` +
`iso-stage1~3`，ISO 当本地 apt 仓库 debootstrap，见 rootfs/README §7）：依赖旧 6 分区布局的
DEBISO 分区（`deploy-iso-to-disk.sh`），现行 5 分区布局下仅作存档参考。

**EL2 默认启动**（当前出厂默认）：

```bash
deploy/build-scripts/deploy-el2-default.sh <设备IP>          # 备齐 slone/Image-el2/dtb/服务
deploy/build-scripts/deploy-el2-default.sh <设备IP> --menu   # 换菜单，默认项改 EL2
```

无键盘也能安全回落：slone 启动前出错 → 同一菜单项内直接按 EL1 启动；交棒后失败 →
grubenv `el2_pending` 标志让下次启动改走 `Linux (EL1)`（`tw220-boot-ok.service` 负责清标志）。

### 7. 备份 Linux 系统（离线恢复分区）

```bash
bash deploy/build-scripts/build-recovery-efi.sh  # 恢复 EFI 程序（MOK 签名）
bash deploy/build-scripts/build-initramfs.sh     # 含 recovery-run/e2fsprogs
sudo bash deploy/build-scripts/recovery-build.sh # ★重格 RECOVERY★ 导入全部镜像
```

产出到 RECOVERY(p5)：`rootfs.img.gz`（当前 LINUX 整树紧凑 ext4 镜像）、`boot.img.gz`
（BOOT 原始镜像）、恢复内核/initrd、`sha256sums.txt`（写入前强制预校验）。
系统起不来时 GRUB `Recovery` 子菜单 → `Restore KEEP /home`（保用户数据）或
`Restore FULL wipe`（整盘重铺），全程离线、不依赖网络。
**recovery-build.sh 会丢弃 RECOVERY 旧内容**，系统大改后记得重做。

日常内核升级走离线升级包（防断网，断点续传 + 全量哈希 + 自动回滚）：

```bash
bash deploy/build-scripts/make-kernel-package.sh     # 十类一次换齐（双 Image/dtb/引导链/菜单/模块树）
bash deploy/build-scripts/push-package.sh deploy/out/tw220-kernel-<date>.tar.gz <设备IP>
# 设备侧：解包 → update.sh --dry-run → update.sh --reboot → verify.sh →（稳定后手动）cleanup.sh
```

### 8. 注意事项

- **认盘**：所有磁盘脚本按 GPT 分区名/扇区数特征认盘（VM 自己的根盘是 vdb，认错 = 抹掉 VM）；
  破坏性步骤前仍建议人工 `sgdisk -p` 核对一遍。
- **备份先行**：disk-init 拒绝在备份不全时执行；disk-cleanup 拒绝在校验未 PASS 时删备份。
  历史存档 `disk-backup/`（原厂 ESP + SB 关键件）永远不动。
- **UUID/PARTUUID 三方同步**：disk-layout.conf ↔ GRUB 菜单/引导头 ↔ rootfs fstab，改一处必须同步其余。
- **Image 与 msm.ko 成对更新**：面板驱动内建在 Image 里，DSI PHY 修复在 msm.ko 里，只换一个会黑屏/半屏。
- **固件唯一份**：`firmware/qcom/sc8280xp/Ntmer/tw220/` 是从原厂 Windows 盘提取的唯一副本，
  不可丢；其它 OEM 的 ADSP 固件 PAS 认证会被拒（error -22），别再试。
- **MOK 私钥**在 `sign/keys/`，绝不入库；重建密钥后必须重新 enroll，否则整条启动链被拒。
- **无键盘场景**：不要拆 EL2 两层自动回落和引导头兜底菜单（Recovery/Reset/Poweroff），
  这台机器没键盘就选不了菜单。
- **设备传输**：scp/SFTP 在本机会挂起，推文件用 `push-file.sh` / `push-package.sh`
  （ssh-exec 流式 + sha256 校验）；设备凭据一律走 `TW220_USER` / `TW220_PASS` / `TW220_IP` 环境变量。
- **EL2 已知限制**：CDSP/SLPI 不运行（本机用户态无依赖）；ADSP 崩溃后需整机重启恢复电量读数。

## CI 磁盘镜像（新版本触发，Etcher 刷写）

`.github/workflows/disk-image.yml`：**推送 `v*` tag**（或手动 workflow_dispatch）触发，
在 GitHub **arm64 原生 runner** 上走完 内核（源码+12 补丁）→ GRUB → 救援 initrd →
Ubuntu 26.04 rootfs（00→40 脚本链）→ `deploy/build-scripts/make-disk-image.sh` 组装整盘
GPT 镜像，产出 `tw220-disk-<版本>.img.xz` + sha256 + `MOK.der` + `FLASH-README.txt`
（workflow artifact；<2GB 时同时附到 GitHub Release）。

**刷写**：[balenaEtcher](https://etcher.balena.io/) → Flash from file → 直接选 `.img.xz`
（无需解压）→ 选目标盘 → Flash。镜像布局与 `disk-layout.conf` 一致（5 分区、UUID 沿用），
刷完装回设备即可启动。

**镜像边界（自包含 CI 拿不到的非公开输入）**：
- 默认 **EL1**（无 EL2/KVM）：`tcblaunch.exe` 不入库；需要 EL2 时按 `deploy/README` §18
  在设备上部署引导链并换回主菜单
- **EwokOS 启动已预置**：菜单含 Ewokos 项，EWOKOS 分区（ext3/8305）格式化就绪，
  BOOT 已建 `/q8b/` 与 `/EFI/EWOKOS/` 目录——用户装入 EwokOS loader（BOOTAA64.EFI，
  SB 开启时 MOK 签名）+ KERNEL.BIN/INITRAMFS.IMG + 系统文件系统即可启动（指引在各分区 README）
- **RECOVERY 为空占位分区**：可后续 `recovery-build.sh` 填充离线恢复镜像
  （菜单换回 `deploy/tw220-grub-menu.cfg` 的 Recovery 子菜单）
- shim/MokManager 用 **Ubuntu shim-signed**（Canonical 签名）——本机兼容性**待实机验证**
  （文档记载厂商 shim 16.1 是验证过的；设备 SecureBoot=0/SetupMode=1 时未签名链也能起）
- MOK 密钥每次构建临时生成：SB 开启时按 FLASH-README enroll 随附的 `MOK.der`
- rootfs 默认用户 `tw220` / root 密码 `tw220`（仓库 secret `IMAGE_PASSWORD` 可覆盖），
  GDM 自动登录；**登录后请立即改密码**
- 预置 **Chromium** 浏览器（Debian trixie 实 deb + sandbox，非 snap；tw220 默认浏览器）
- 救援 initrd 为 WIFI=0 最小版（rescue shell 无 wifi 栈）

CI 菜单变体在 `deploy/tw220-grub-menu-ci.cfg`（Ewokos 预置入口 + EL1 Linux，无 EL2/Recovery 项），
改主菜单时同步。本地复现：在 arm64 构建机上按 workflow 的步骤顺序跑同一批脚本即可。
