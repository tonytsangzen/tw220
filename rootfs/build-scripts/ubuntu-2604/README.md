# TW220 → Ubuntu 26.04.1 LTS（切换记录）

目标：把 TW220（SC8280XP / 8cx Gen 3，Robo & Kala Ntmer）的 Linux 用户态从 Debian 13.7
换成 **Ubuntu 26.04.1 LTS（Resolute Raccoon）**，内核与启动链保持不变。

## 0.0 前置条件与可复现性（先读）

仓库里只有脚本和配置片段，**不能零输入一键重建**。跑 00→40 之前要自备下面这些：

| # | 需要什么 | 是否入库 | 从哪来 |
|---|---|---|---|
| 1 | `ubuntu-base-26.04.1-base-arm64.tar.gz`（35,092,106 B，sha256 `5a190679…19fd`） | ❌ | Ubuntu 官方 cdimage（`BASE_TARBALL=` 可指定路径，默认 `/var/tmp/`） |
| 2 | 网络 + apt 镜像 | — | 基线 tarball 不含任何包，948 个包全从 `MIRROR=`（默认 aliyun，README 用 ustc）装 |
| 3 | **7.2.12 模块包** `modules-7.2.12.tar.gz`（约 1.3 GB） | ❌（体积太大，不入 git） | 自己编：见下方链条；`MODTAR=` 可覆盖，缺它 `30-kernel-modules.sh` 直接退出 |
| 4 | arm64 Linux 构建机 | — | 任意 arm64 Linux 主机（VM 或原生） + chroot；x86 需 binfmt/qemu |
| 5 | 目标盘（仅 `50-deploy-rootfs.sh` 需要） | — | 按 `PARTUUID=12646726-…` 认盘；只出 `tar.zst` 不需要 |

**模块包的生成链（仓库已自包含）**：

```bash
# 1) 宿主下载源码包（README §7 步骤 1，SHA256 见 kernel/README §1）
sudo bash kernel/build-scripts/install-build-deps.sh
# 2) 解压 + 应用 kernel-patchs/ 全部补丁 + 装仓库里的 kernel/config-7.2.12-arm64
bash kernel/build-scripts/prepare-source.sh
# 3) 编译（约 3 分钟增量；产物 kernel/out/{Image,modules-7.2.12.tar.gz}）
bash -lc 'JOBS=7 bash ~/work/tw220/kernel/build-scripts/build.sh'
```

**2026-11-16 政策变更（先看这条）**：发行版**只保留 GNOME**（gdm3 + Wayland，真机走硬件 GPU 渲染，见 §11.1）。
KDE / XFCE / lightdm 以及它们带来的 Xorg DDX 输入/视频驱动已从脚本里移除
（`25-fallback-session.sh`、`26-tweaks.sh`、`55-switch-lightdm.sh`、`62-kde-fallback.sh`、
`63-perf-software-render.sh`、`64-match-debian-xorg.sh` 全部删除，新链路见 §13）。
§5 / §7 / §8 / §9 / §10 / §12 里关于 XFCE、Plasma、lightdm 的记录是**历史**，只用于回溯。

`60/61-*.sh` 不是 00→40 链条的一部分，它们是**写盘之后**在 LINUX 分区上做的
在线修补（Xwayland 兼容层、中文输入法与常用应用）。
重放"当前盘上状态"要：00→40 出 tar → 50 写盘 → 60 → 61 → **70-customize（定制清单，见 §12，
含"只留 GNOME"的 purge 组）**。干净重建时 70 也可以放在 30 之后、40 之前跑。

## 0. 为什么这样切

| 维度 | 决定 | 原因 |
|---|---|---|
| 版本 | 26.04.1 LTS | 2026-11 发布的 LTS 点版本，桌面支持 5 年；26.10 是 9 个月过渡版 |
| 桌面 | Ubuntu 官方 GNOME | 与发行版一致，HiDPI/触摸默认体验最好 |
| 内核 | **保留自编 7.2.12** | Ubuntu 官方内核没有 RM69380 面板驱动，换过去内屏只能退回 simpledrm/fbdev |
| 分区 | 只重写 LINUX（p4） | EFI/BOOT/EWOKOS/RECOVERY 全不动；GRUB 的 `root=PARTUUID=12646726-…` 不变，菜单零改动 |
| snapd | 不装 | `ubuntu-desktop-minimal` 里 snapd 只是 Recommends，用 `--no-install-recommends` 避开；浏览器预置 Chromium（Debian 实 deb，见 §3） |

## 1. 构建方式

基线用官方 **ubuntu-base-26.04.1-base-arm64.tar.gz**（35,092,106 B，
SHA256 `5a1906794ced63a71a8119c3f211ef5f0bbe0a243001b4bbd41fdf80c5b219fd`，
与官方 `SHA256SUMS` 一致），在 arm64 构建机（推荐 Debian 13）里 chroot 装包。
**不跑 Ubuntu live installer**——那套新安装器要 GPU/DRM 完整链路，本机内屏只有 simpledrm。

镜像源：`http://mirrors.ustc.edu.cn/ubuntu`（实测 2.0 MB/s；阿里云约 100 KB/s，已弃用）。
> 基线 rootfs 没有 CA 证书，HTTPS 会 `certificate verify failed`；先用 http 装完
> `ca-certificates`，配置阶段再换回 https。

脚本顺序（都在 VM 里 root 跑）：

```bash
sudo bash 00-chroot-env.sh        # 展开基线 + apt 源 + bind /dev /proc /sys
sudo bash 10-install-desktop.sh   # 基础包 + ubuntu-desktop-minimal + 补齐组件
sudo bash 20-configure-system.sh  # 主机名/用户/locale/fstab/GDM/service/policy-rc.d 拆除
sudo bash 30-kernel-modules.sh    # 铺 7.2.12 模块 + depmod
sudo bash 40-package-rootfs.sh    # 打包 tar.zst + 包清单
sudo bash 50-deploy-rootfs.sh --yes   # ← 破坏性，写 LINUX 分区
```

## 2. 盘上标识（不要改）

| 项 | 值 | 出处 |
|---|---|---|
| LINUX PARTUUID | `12646726-27da-47c6-ab03-0a53ae1ede0c` | `deploy/build-scripts/disk-layout.conf` |
| LINUX fs UUID | `6bb8606a-098f-4814-8622-b119f1fc8a91` | 同上 |
| ESP FAT UUID | `A022-7755` | 同上 |
| BOOT FAT UUID | `B007-2026` | 同上 |

GRUB `Linux` 项（菜单第 1 项）从 BOOT 读 `Image` + dtb，`root=PARTUUID=…`，
**rootfs 换发行版不需要动 GRUB**。

## 3. 已知取舍 / 待验证

- **显示**：早期画面由固件 GOP → `simpledrm` 提供；`tw220-gpu.service` 在 display-manager 之前
  `modprobe msm`，**msm KMS 直接驱动内屏**并带起 Adreno 690（`/proc/fb` = `0 msmdrmfb`，
  `card1` / `card1-DSI-1` / `renderD128`）。cmdline 的 `modprobe.blacklist=msm` 仍保留，加载时机
  交给该服务。2026-11-20 之前这里是「simpledrm + `separate_gpu_kms=1` render-only GPU + kmsro」，
  当时认为 DSI1 面板硬件坏——已证伪并修复，见 `kernel/README.md` 的 2026-11-20 一节；
  本文 §11 起那些在 simpledrm / render-only 上的实测是旧方案的记录。
  该服务与 GPU 固件由 deploy 层安装（`deploy/build-scripts/deploy-gpu-render.sh`），
  **不在本 rootfs 镜像里**——镜像刷到没装服务的机器上显示留在 simpledrm、渲染回落 llvmpipe，
  不影响开机。
- **Wi-Fi**：新 rootfs 的 NetworkManager 没有预置连接（PSK 不在仓库里），首启需在
  GNOME 里连一次；Debian 那份 `home`/`M` 的明文 keyfile 在旧 rootfs 上，需要时从备份取。
- **浏览器**：~~默认没装~~ **2026-12-15 起预置 Chromium**（10 阶段从 Debian trixie 取实 deb +
  chromium-sandbox，临时源低优先级 pin、装完即撤；Ubuntu 的 chromium/firefox 是 snap 壳，
  本构建不装 snapd）。20 阶段把 Chromium 设为 tw220 默认浏览器。
- **电源/电池**：ADSP 固件问题与发行版无关，Ubuntu 下同样只有 0% 电池。
- **Secure Boot**：内核仍是 MOK 签名的 7.2.12，rootfs 不参与签名校验。
- **initramfs**：主启动项不带 initrd（ext4/nvme/xhci 均 builtin），Ubuntu 的
  `initramfs-tools` 装了但不需要为 7.2.12 生成。

## 4. 回滚

1. RECOVERY 分区（FAT32，`5EC0-2026`）里的 `rootfs.img.gz` 是旧 Debian rootfs 的完整镜像，
   GRUB → Recovery → Restore FULL 即可原样写回。
2. 或 `50-deploy-rootfs.sh` 跑之前用 `disk-backup` 流程留的旧 rootfs tar。
3. 本次切换不涉及分区表，回滚不需要碰 GPT。

## 5. 当前进度（2026-11-13 15:36）

已完成（全部在 VM 里，未动设备盘）：

| 阶段 | 结果 |
|---|---|
| 00 基线 | `ubuntu-base-26.04.1-base-arm64` 校验通过（`5a190679…19fd`） |
| 10 桌面 | 948 包，`gnome-shell` + `gdm3` 就位，**snapd 未装** |
| 20 配置 | 主机名 `tw220`、用户 `tw220`（uid 1000，sudo/video/render）、root 初始口令（`TW220_PASS`）、`LANG=zh_CN.UTF-8`、`Asia/Shanghai`、fstab 用 LINUX PARTUUID + ESP UUID、GDM 自动登录、ssh/NM/gdm3 已 enable |
| 25 回退会话 | XFCE + Xorg fbdev + `20-fbdev.conf`，AccountsService `XSession=xfce` |
| 26 打磨 | 2x 缩放、壁纸（image-style 已写）、1004 包 |
| 30 内核 | `7.2.12` 4344 个 `.ko.xz` + `depmod` 完成 |
| 40 打包 | `rootfs/out/ubuntu-2604-rootfs.tar.zst`（2.5 GiB）+ 清单 |
| 50 写盘 | **已执行**：rsync 到 `/dev/sda4`（LINUX），4.0 GiB / 1004 包，plasma 残留已清 |
| 55 显示管理器 | GDM3 换成 **lightdm + lightdm-gtk-greeter**（`logind-check-graphical=false`、自动登录 `tw220` → `xfce`），gdm3 已 disable |
| Wi-Fi | 旧 `home` / `M` 两个 keyfile 已回灌（0600 root，`autoconnect=true`，PSK 明文内联） |

## 7. 写盘后的盘上状态（2026-11-13 16:29）

| 检查项 | 实测 |
|---|---|
| `/etc/os-release` | Ubuntu 26.04.1 LTS（`forky/sid` 是 Ubuntu 26.04 的 Debian 基线标记，正常） |
| 包数 | 1004 |
| 占用 | 4.0 GiB / 216 GiB |
| fstab | root `PARTUUID=12646726-…` + ESP `UUID=A022-7755` → `/boot/efi` |
| display-manager | `lightdm.service` |
| 会话 | `xfce.desktop`（X11，fbdev）；`ubuntu.desktop`（Wayland，需 GL，仅备用） |
| 内核模块 | `/usr/lib/modules/7.2.12`（4344 个 `.ko.xz`） |
| `/boot` | 只有 `efi` 挂载点，内核/initrd 在 BOOT 分区（p2），符合现有 GRUB 菜单 |

归档（与盘上完全一致）：`rootfs/out/ubuntu-2604-rootfs.tar.zst` 2.7 GiB，
sha256 见同名 `.sha256`。旧系统备份：`rootfs/out/debian-home-backup-20261113.tar.gz`（3.3 MiB，
含 `/home/tw220`、NetworkManager 连接、`/etc/ssh`）。

## 8. 首启实测问题：lightdm 起来了但鼠标键盘全无（2026-11-13）

**根因**：精简安装只装了 `xserver-xorg-core`，没有官方 `xserver-xorg` 元包 →
`/usr/lib/xorg/modules/input/` 下只有 `inputtest_drv.so`，缺 `libinput`/`evdev`，
Xorg 没有任何输入驱动，USB 与外接触摸板都不会响应。

**处置（60-install-missing.sh）**，按官方元包补齐：
`xserver-xorg`、`xserver-xorg-input-all`（libinput/evdev/wacom）、`xserver-xorg-video-all`
（含 fbdev/modesetting）、`xserver-xorg-legacy`、`x11-xserver-utils`、`x11-utils`、`xinit`、
`dbus-x11`、`xdg-desktop-portal-gtk`、`inputattach`；并写
`/etc/X11/Xwrapper.config`（`allowed_users=anybody`、`needs_root_rights=yes`）。
结果：`/usr/lib/xorg/modules/input/` = `evdev_drv.so`、`libinput_drv.so`、`wacom_drv.so`，
`drivers/` 含 `fbdev_drv.so`、`modesetting_drv.so`。

**同时补的官方桌面差集（61-desktop-extras.sh）**——
用 `apt-get -s install ubuntu-desktop` 与现有 rootfs 求差，剔除 snap 与服务端包后取：
ibus + ibus-libpinyin + im-config（中文输入，此前整套缺失）、
libreoffice writer/calc/impress + zh-cn、gnome-calendar、shotwell、seahorse、simple-scan、
remmina、transmission-gtk、gnupg、fonts-noto-cjk/emoji/font-awesome/lato、xcursor-themes、
gsettings-ubuntu-schemas。`/etc/environment` 增加 `GTK_IM_MODULE=ibus`、`QT_IM_MODULE=ibus`、
`XMODIFIERS=@im=ibus`，并在 `/etc/xdg/autostart/` 放 ibus-daemon 自启项。
**刻意不装**：snapd / firefox / thunderbird（snap 生态）、sssd* / cloud-init / kdump-tools /
crash / sbsigntool（服务器侧）、cups / hplip（无打印机）、gnome-initial-setup（用户已预置）。

补后包数 1131。内核侧已确认：`CONFIG_HID_GENERIC=y`、`USB_HID=y`、`HID_MULTITOUCH=m`、
`GOODIX_BERLIN_SPI=m`（触摸），模块文件均在 `/usr/lib/modules/7.2.12`。

## 9. 兜底桌面由 XFCE 换成 KDE Plasma 6（2026-11-13）

用户要求：GPU 不工作时用 KDE 而不是 XFCE 兜底。

**可行性判断**：simpledrm 没有 render node，GNOME(Mutter/EGL+GBM) 直接死；但 Xorg 走
`fbdev` 驱动时会用 Mesa 的 **llvmpipe（纯 CPU 软件光栅器）** 提供 GLX/OpenGL 4.5，
KWin(X11) 能在这条路径上跑起来。所以 Plasma X11 可用，Plasma Wayland 不可用。

**62-kde-fallback.sh 做了什么**
- 装 `kde-plasma-desktop` + `plasma-session-x11` + `kwin-x11` + `plasma-desktop` +
  `plasma-workspace`，以及 `plasma-nm`（Wi-Fi 面板）、`plasma-pa`（音量）、`konsole`、
  `dolphin`、`systemsettings`、`breeze-icon-theme`、`kde-config-gtk-style`、`kde-style-breeze`
- 装的时候 `--no-install-recommends`，因此**没有**把 `sddm`（Plasma 默认 DM）带进来，
  显示管理器仍是 lightdm；`plasma-session-wayland` 也没装
- 彻底 purge XFCE（xfce4 / session / panel / settings / terminal / thunar / appfinder /
  notifyd / power-manager / goodies），会话列表现在只剩 `plasmax11.desktop` 和 `lightdm-xsession.desktop`
- lightdm `user-session=plasmax11`，AccountsService `XSession=plasmax11`，仍自动登录 tw220
- `/etc/environment`：`LIBGL_ALWAYS_SOFTWARE=1`（强制 llvmpipe）、`QT_SCALE_FACTOR=2`（2x 缩放）、
  ibus 三件套；`/home/tw220/.Xresources` 记 `Xft.dpi 192`
- Xorg 仍是 `/etc/X11/xorg.conf.d/20-fbdev.conf`（Driver fbdev + /dev/fb0）

**包数** 1568。**若 KWin 在 llvmpipe 上仍不亮屏**，可临时加 `KWIN_COMPOSE=Q`
（QPainter 合成器）或 `LIBGL_ALWAYS_SOFTWARE=1 KWIN_OPENGL_IS_EGL=0` 排查。

## 10. 「比 Debian+KDE 卡」的定位（2026-11-13，对照 RECOVERY 里的 Debian 镜像）

把 RECOVERY 的 `rootfs.img.gz`（6.0 GiB，`09:53` 快照）解开放到 `/var/tmp/debian-rootfs.img`
loop 挂载后逐项比对，差异是硬的，不是猜测：

| 项 | Debian 13.7（当时不卡） | Ubuntu 26.04（卡） |
|---|---|---|
| Xorg 驱动 | `20-modesetting.conf`：`Driver modesetting` + `AccelMethod none` + `PageFlip true` | `20-fbdev.conf`：`Driver fbdev`，`/dev/fb0`，无 PageFlip/Present |
| fbdev 配置 | 已改名 `.bak` / `.disabled`（弃用） | 生效中 |
| Xorg 日志 | `modeset(0): Modeline "2560x1600"x60.0`、`Output None-1`、`AIGLX not DRI2 capable` → `DRISWRAST GL provider` | fbdev 无 DRM/Present 路径 |
| `/etc/environment` | 空（无 `LIBGL_ALWAYS_SOFTWARE`、无 `QT_SCALE_FACTOR`） | `LIBGL_ALWAYS_SOFTWARE=1`、`QT_SCALE_FACTOR=2`、`QT_QUICK_BACKEND=software`、`KWIN_X11_NO_SYNC_TO_VBLANK=1` |
| UI 缩放 | `~/.config/kcmfonts`：`forceFontDPI=144`（1.5 倍字体，布局仍 1x） | `QT_SCALE_FACTOR=2`（每个控件按 2x 面积重新光栅） |
| KWin 后端 | `kwinrc` 无 `[Compositing]` 段，由 KWin 自选 | 被人为设成 `Enabled=false` + `Backend=QPainter` |
| fstab | `ext4 defaults,noatime` | `rw,relatime`（每次读都写 atime） |
| 显示管理器 | `sddm`（`DisplayServer=wayland`，`Session=plasma`） | `lightdm` + gtk greeter（不影响帧率） |
| Plasma / Qt | 6.3.6 / Qt 6.8.2 | **6.6.6 / Qt 6.10**（QML 更重，无法在不换版本的前提下回退） |

**处置（64-match-debian-xorg.sh + fstab）**：fbdev 配置改名 `.disabled`，写入与 Debian 逐字相同的
`20-modesetting.conf`；`/etc/environment` 只保留三行 ibus 变量；删掉 `QT_SCALE_FACTOR`、
`QT_QUICK_BACKEND`、`KWIN_X11_NO_SYNC_TO_VBLANK`；缩放改用 `kcmfonts forceFontDPI=144`；
删掉人为的 `kwinrc` 与 `~/.Xresources`；fstab 改 `noatime`。

**尚未消除的结构性差异**只有 Plasma/Qt 版本（6.6.6/Qt 6.10 vs 6.3.6/Qt 6.8.2）。
如果对齐后仍明显更卡，下一步应量运行态：`top` 里 `kwin_x11`/`plasmashell` 的 CPU、
`qdbus6 org.kde.KWin /Compositor` 的合成状态、`glxinfo -B` 的 renderer（应为 llvmpipe）。

## 11. GNOME + 软光栅 实机验证结果（2026-11-13 17:38）

> 后续复验（greeter、GPU/Chrome、DNS 缺陷）见 §11.1 / §11.2（2026-11-16）。

前提：GNOME 50 已无 Xorg 会话（`/usr/share/xsessions` 里没有 GNOME），只有
`/usr/share/wayland-sessions/ubuntu.desktop`，所以只能走 **Wayland**。

调试脚本 `test-gnome-wayland.sh`（已删除，当时在设备 `/home/tw220/`）的现场输出：

```
Running GNOME Shell (using mutter 50.1) as a Wayland display server
Using Wayland display name 'wayland-0'
Xwayland glamor: GBM Wayland interfaces not available
Failed to initialize glamor, falling back to sw
gnome-shell  PID 4960  %CPU 4.3  RSS 295 MB  ELAPSED 00:20
```

**结论：可用。** Mutter 没有报 `Failed to initialize EGL`，它会话建立成功、Xwayland
自动回落到 sw（软件 glamor），`card0`（simpledrm / simple-framebuffer）被正常占用。
即“simpledrm 没有 render node → GNOME 一定起不来”的说法不成立，Mesa 26 的
`kms_swrast` 路径是通的。

已知无害噪音（不影响使用）：
- `org.gnome.evolution.dataserver.Sources5` 缺失（我们没装 evolution）
- `RealtimeKit1` 未提供（没装 rtkit，portal 报警告）
- `bolt.enroll` 动作未注册（没装 fwupd/bolt 服务）
- 裸跑测试时 ibus 未连上（正式会话由 autostart 拉起）

注意：首次裸跑失败过一次，原因是 `XDG_RUNTIME_DIR` 未设（`sudo -u` 不继承登录会话），
脚本已补 `XDG_RUNTIME_DIR=/run/user/1000` 并先建目录。

性能预期：Mutter 全屏 GL 合成在 llvmpipe 上，2560×1600 会比 KWin(X11 + modesetting
PageFlip) 更吃 CPU；空闲 20 秒采样 4.3% 尚可，交互帧率需实机手感判断。






## 11.1 复验：gdm greeter 与 Chrome GPU（2026-11-16，第二台设备）

**设备状态**：Ubuntu 26.04.1 / 内核 7.2.12，`gdm3` active，自动登录进 `ubuntu` 会话，已连续运行
2h35；GNOME Shell 50.1 + Xwayland。`/dev/dri` 三个节点：`card0` = `simple-framebuffer.0`（simpledrm），
`card1` = `3d00000.gpu`（msm），`renderD128`（render-only）。

**greeter 能不能起**（上一版遗留的"未实测"项）：

- 方法：临时 `AutomaticLoginEnable=false` + `systemctl restart gdm`，12 秒后取证，脚本 trap 恢复自动登录。
- 结果：`gnome-shell --mode=gdm` 起来了，日志 `gnome-shell[6616]: Registering display with GDM`；
  `gdm-launch-environment` 建立 `gdm-greeter` 会话，portal / ibus 子进程齐全；boot 日志里
  `Failed to initialize EGL`、`kms_swrast` 相关报错为空。
- 恢复：autologin 写回并重启 gdm，`gnome-shell --mode=ubuntu` 回来并 `Registering session with GDM`。
- 结论：**greeter 与会话两条路径都在 simpledrm 上成立**，§13 的"greeter 未实测"保留意见撤销。

**GPU 是否真的在用**：

```
$ eglinfo -B          # GBM 与 Wayland 两个平台都测
EGL version string: 1.5
OpenGL core profile renderer: FD690
OpenGL core profile version: 4.6 (Core Profile) Mesa 26.0.8-1ubuntu0.3
```

`gnome-shell --mode=ubuntu` 同时持有 `card0`、`renderD128` 的 fd，并加载了
`/usr/lib/tw220-egl-nobufferage.so`（4 处映射）；它自己的 maps 里 `swrast` 出现 0 次。

**Chrome GPU**（现场装 Google Chrome 157.0.8103.78 arm64，`--ozone-platform=wayland`）：

| 证据 | 值 |
|---|---|
| GPU 进程 cmdline | `--type=gpu-process --ozone-platform=wayland --render-node-override=/dev/dri/renderD128` |
| GPU 进程 maps | `libEGL_mesa.so.0.0.0` + `libgallium-26.0.8-1ubuntu0.3.so`；`swiftshader` 出现 0 次 |
| 打开的设备 fd | `/dev/dri/renderD128`（多个） |
| WebGL2（CDP `Runtime.evaluate`，运行中实例） | `ANGLE (angleisbroken, FD690, OpenGL ES 3.2)`，vendor `Google Inc. (angleisbroken)` |
| 去掉 `LD_PRELOAD` 对照 | 同样 FD690、无 SwiftShader → 不依赖 kmsro shim |
| 反例（与桌面无关） | `--headless=new --use-gl=angle --use-angle=gl` → `NO_WEBGL`；`--headless=new --disable-gpu` → `SwiftShader` |

`angleisbroken` 是 Chromium 在拿不到 EGL vendor 时用的占位串，不代表失败——renderer 里的 **FD690**
才是结论：Chrome 的合成/WebGL 走 Adreno 690，不是软件光栅。

**硬件视频解码不可用（结构性，不是少装包）**：GPU 进程日志 `vaInitialize failed: unknown libva error`。
2026-11-16 顺着查了一圈，三层全断：

| 层 | 现状 |
|---|---|
| 用户态驱动 | `libva2 2.23.0` 已装，但 Mesa 只提供 `d3d12/nouveau/r600/radeonsi/virtio_gpu` 的 `*_drv_video.so`，**没有 `msm_drv_video.so`**（freedreno 没有 VA-API 后端） |
| V4L2 节点 | `ls /dev/video*` 不存在，`videodev` 未加载 |
| 内核/DT | 仓库 `kernel/config-7.2.12-arm64` 里 **没有 `CONFIG_VIDEO_VENUS`**；真机 DT 顶层也没有 `venus`/`vidc` 节点（`ls /proc/device-tree | grep -c` = 0） |

也就是说这块板子的 mainline 侧根本没有暴露编解码器，Chrome 无论装什么包都不会走硬解（Chromium 在
Linux 上只认 VA-API，V4L2 解码只在 ChromeOS 路径）。真要做，前置条件是三件事一起上：DT 补 `venus`
节点、内核开 `CONFIG_VIDEO_VENUS`（设备上 `/lib/firmware/qcom/venus-5.2` 固件倒是齐的）、确认
venus 在 SC8280XP 上可用；之后还得等 Mesa 有 msm 的 VA-API 后端给 Chrome 用。
**当前阶段按"视频一律软解"接受**，不进定制清单。

**由此修正**：README 早先"Chrome 在 simpledrm 上要关 GPU"没有实测依据，§12 已按实测改写。

## 11.2 DNS 解析不通：根因与修复（2026-11-16）

**现象**：`getent hosts dl.google.com` 失败、`apt update` 走不通；但 `nmcli` 显示 WiFi `activated`、
DHCP 地址正常、`223.5.5.5:53` TCP 可达 —— 网络是通的，只是没有解析器。

**根因**：

- `/etc/resolv.conf` → `../run/systemd/resolve/stub-resolv.conf`（软链在，目标不存在）
- rootfs 里**没装 systemd-resolved**：`systemctl is-enabled systemd-resolved` → `not-found`
- 于是这是个悬空软链。更要命的是各脚本里 `printf > /etc/resolv.conf` 这种写法也会 ENOENT，
  `install-desktop.sh` 的 `cp -f` 同理

**修复（选定方案：让 NetworkManager 直接接管，不装 systemd-resolved）**：

```
sudo rm -f /etc/resolv.conf && sudo systemctl restart NetworkManager
# → NM 立即整份重写该文件
# # Generated by NetworkManager
# search <DHCP 下发的搜索域>
# nameserver <DHCP 下发的 DNS 1>
# nameserver <DHCP 下发的 DNS 2>
$ getent hosts dl.google.com        # 立刻可解析
```

NM 的 `rc-manager=auto` + 默认 `dns=default`，在没有 resolved / resolvconf 的情况下就是自己写
`/etc/resolv.conf`，用 DHCP 下发的 DNS。少一个 daemon，也不用把公共 DNS 写死。

**落到仓库**：

- `customize.list` 第 7 组：`rm /etc/resolv.conf` + `file .../files/resolv.conf /etc/resolv.conf`，
  删链后放一份兜底解析器（223.5.5.5 / 1.1.1.1），NM 连上后会整份覆盖，兜底只对首启/断网有意义。
  这一组刻意放在清单最后——前面的 apt 步骤还要用构建期写进去的 nameserver
- 构建期五处写 DNS 的地方都补了 `rm -f` 前置（悬空软链会让 `>` / `cp` 直接失败）：
  `00-chroot-env.sh`、`60-install-missing.sh`、`61-desktop-extras.sh`、`install-desktop.sh`，
  以及 `70-customize.sh` 盘上分支

## 12. 定制清单（官方包装完之后执行，清单驱动）

官方清单 = `10-install-desktop.sh`(BASE/DESKTOP/EXTRA) + `25/26` + `55/60/61/62` 脚本里内联的包集合。
**定制层不改这些脚本**，只在其之后声明增量：`customize.list`（清单）+ `70-customize.sh`（执行器）。

```bash
# 盘上模式（修已写好的 LINUX 分区，在 62 之后）
sudo bash 70-customize.sh /dev/sda4
# chroot 模式（干净重建时，在 30 之后、40 打包之前）
sudo bash 70-customize.sh
# 只验证清单语法，不装不卸（宿主上也能跑）
bash 70-customize.sh --dry-run
```

当前清单八组条目：

| 组 | 动作 | 内容 | 为什么 |
|---|---|---|---|
| 卸载 Office | `purge libreoffice-* ure uno-libs3` + `autoremove` | 61 阶段装进来的 LibreOffice 全家桶 | 2560×1600 软渲染下太重，按需改在线文档 |
| 装 Chrome | `deburl …google-chrome-stable_current_arm64.deb` | 官方 arm64 deb（Google 2026-03 起提供，实测 URL 200） | Ubuntu 的 firefox 是 snap，Chrome 给实 deb 更直接；deb 缓存在 `/var/tmp/tw220-debs` |
| 电源脚本 | `file` ×3 + `enable` | `tw220-powerkey.py` → `/usr/local/bin/`、service → `/etc/systemd/system/`、logind drop-in → `/etc/systemd/logind.conf.d/tw220-powerkey.conf` | 短按 s2idle、长按出关机对话框；logind 侧 `HandlePowerKey=ignore` 让出处理权 |
| 换字体 | `install fonts-noto-mono` + `font` ×3 | 生成 `/etc/fonts/conf.d/45-tw220-fonts.conf`：`sans-serif/serif/monospace` 走 prefer（Noto Sans / Noto Sans CJK SC / Noto Sans Mono），并改写硬写 `Ubuntu`/`Cantarell`/`Ubuntu Mono` 的匹配 | Ubuntu 字体在中文场景字重偏轻；换 Noto 与 CJK 同族，回退链最短 |
| 只留 GNOME | `purge kde-* plasma-* lightdm* xfce4* xserver-xorg*` + `enable gdm3` + `session -` + `rm` | 清 KDE/XFCE/lightdm/Xorg DDX 与残留配置，保留 `xserver-xorg-core` 给 Xwayland | 政策：只发 GNOME；依据 §11 / §11.1 的实机结果 |
| 清理 | `autoremove` | purge 后变孤儿的自动安装包 | 别让镜像带着半个 KDE 走 |
| DNS | `rm /etc/resolv.conf` + `file files/resolv.conf` | 删指向未安装 `systemd-resolved` 的悬空软链，放一份兜底解析器；NM 连上后整份重写 | 见 §11.2：软链悬空 → `getent`/`apt` 全废 |
| 休眠省电 | `file` ×2 + `enable tw220-nvme-apst.service` | APST 主力态门槛 15000 → 55000，让系统盘进 ps4 0.25W | 见 `deploy/README` §17：默认门槛下 SN520 死卡 ps3=2.5W |

清单语法（每一行一个动作，`#` 之后是注释）：`purge` / `install` / `deburl` / `aptkey` / `repo` /
`file` / `enable` / `font` / `autoremove` / `note`。家族名带空格的 `font` 行用 `|` 分隔。
要加条目直接往 `customize.list` 里加行，例如：

```
install mpv ffmpeg
aptkey vscode https://packages.microsoft.com/keys/microsoft.asc
repo vscode "deb [arch=amd64,arm64 signed-by=/etc/apt/keyrings/vscode.gpg] https://packages.microsoft.com/repos/code stable main"
install code
```

注意几点：

- **Chrome 直接用 GPU，不要加 `--disable-gpu`**（2026-11-16 实测，见 §11.1）：GPU 进程
  `--render-node-override=/dev/dri/renderD128`，WebGL renderer 为 `ANGLE (…, FD690, OpenGL ES 3.2)`，
  SwiftShader 没被加载。硬件视频解码是结构性缺失（VA-API 初始化失败，三层原因见 §11.1），视频走软解。
- **字体在 GNOME 下已离线固定**：`25-gnome-session.sh` 的 dconf 默认项里写了
  `font-name='Noto Sans 11'`，登录即生效（不再需要会话里 `gsettings set`）；KDE 相关条目已随
  "只留 GNOME" 的 purge 组清掉。
- **电源键**：`power-button-action='nothing'` 同样在 dconf 默认项里，logind drop-in 保证
  重启后 logind 不再抢电源键。
- `purge` 的通配会先在 rootfs 里 `dpkg-query` 展开，未安装的名字只告警不中断；`deburl` 复用
  `/var/tmp/tw220-debs` 缓存，重跑不重下 100 MB+。

## 13. 只保留 GNOME：KDE / XFCE / lightdm 的移除（2026-11-16）

**政策**：以后发行的 rootfs 只用 GNOME（gdm3 + Wayland）。依据是 §11 的实机结果——mutter 50.1
在 simpledrm 上走 Mesa 26 的 `kms_swrast` 能正常建会话，"simpledrm 没有 render node 所以只能用
XFCE/KDE"这个前提不成立。KDE/XFCE 那套 `Xorg fbdev + llvmpipe` 是过渡方案，连带 lightdm 一起退出。

**脚本层变化**

| 动作 | 文件 | 说明 |
|---|---|---|
| 删除 | `25-fallback-session.sh` | 装 XFCE + Xorg fbdev + 20-fbdev.conf |
| 删除 | `26-tweaks.sh` | XFCE 缩放/壁纸/xsettings |
| 删除 | `55-switch-lightdm.sh` | GDM3 → lightdm（无 GL 猜测） |
| 删除 | `62-kde-fallback.sh` | Plasma 6 + purge XFCE |
| 删除 | `63-perf-software-render.sh` | KWin 关合成、QT_QUICK_BACKEND 等 X11 调优 |
| 删除 | `64-match-debian-xorg.sh` | 对齐 Debian 的 Xorg modesetting 配置 |
| 删除 | `systemd/gdm-fallback.service`、`systemd/tw220-dm-fallback.sh` | gdm 失败就切 lightdm 的旧兜底（现在只重启 gdm） |
| 新增 | `25-gnome-session.sh` | 清历史 Xorg 配置 / AccountsService 会话=ubuntu / dconf 默认项（1.5x 缩放、字体、壁纸、电源键动作）/ gdm3 接管 / timesyncd |
| 改写 | `60-install-missing.sh` | 从"补 Xorg 输入+视频 DDX"缩成"Xwayland + X 工具 + portal" |
| 改写 | `61-desktop-extras.sh` | 去掉 LibreOffice 全家桶，ibus 自启只面向 GNOME |
| 改写 | `10-install-desktop.sh` | `EXTRA_PKGS` 里去掉 `xserver-xorg-core`/`xserver-xorg-video-fbdev` |
| 改写 | `systemd/gdm3-dropin.conf` | 去掉 `OnFailure=gdm-fallback.service` |
| 改写 | `switch-to-gnome.sh` | 去掉 `--revert`（回滚到 lightdm+Plasma 的路径已不存在） |

**包委员会（`customize.list` 第 5 组，盘上/新盘都跑）**：`purge kde-* plasma-* kwin-* libkf6* libkf5*
qml-module-org-kde* sddm* lightdm* xfce4* thunar tumbler xfwm4 xfdesktop4 greybird-gtk-theme
elementary-xfce-icon-theme xserver-xorg xserver-xorg-input-* xserver-xorg-video-* xserver-xorg-legacy
inputattach`，随后 `enable gdm3`、`session -`（清掉 AccountsService 里 `xfce`/`plasmax11` 的残留）、
`rm` 掉 `20-fbdev.conf`/`20-modesetting.conf`/`Xwrapper.config`/`/etc/lightdm`/`/etc/xdg/xfce4`
与 `~/.config/{kwinrc,kdeglobals,ksplashrc,kcmfonts}`、`writeenv` 重写 `/etc/environment`（只剩
ibus 三件套，清掉 `LIBGL_ALWAYS_SOFTWARE`/`QT_SCALE_FACTOR`/`QT_QUICK_BACKEND`/`KWIN_X11_*`）。
**保留** `xserver-xorg-core` 与 `Xwayland`——Wayland 里跑 X 应用仍然需要它们，但不需要输入/视频 DDX。

**旧盘迁移顺序**（设备或 USB 盒子都行）：

```bash
sudo bash switch-to-gnome.sh          # 备份 DM 配置 → gdm3 + 自动登录 ubuntu 会话 + 1.5x 缩放
sudo bash 70-customize.sh /dev/sda4   # 跑清单：purge KDE/XFCE/lightdm + 清残留 + 电源/Chrome/字体
sudo bash cleanup-kde.sh              # 设备上收尾：autoremove（会先模拟，避免牵连 GNOME）
```

**风险与回滚**：删掉的不只是包，还有可回退的显示路径——现在没有 Xorg 会话。好消息是
greeter 与会话两条路径都已在真机上验证（§11.1，2026-11-16）；坏消息是万一哪天 gnome-shell
真起不来，只剩 `tw220-dm-watchdog.timer` 重启 gdm 这一手。要回到 KDE/XFCE 时代只能靠 git 历史
（`git log --diff-filter=D -- rootfs/build-scripts/ubuntu-2604`）把脚本取回来重跑。

## 6. 首启检查清单（写盘后按这个走）

1. 盘装回机身（或先留 USB 盒子），GRUB 选 **1 = Linux**（现有菜单，`root=PARTUUID` 不变）。
2. 看到 gdm3 → 自动登录 `tw220` → 进 GNOME（Wayland，kms_swrast 软件渲染，文字 1.5x 缩放）。
3. `ip a` 看 `wlP6p1s0` 是否起来；Wi-Fi 用 GNOME/`nmcli` 连一次（PSK 不随 rootfs 走）。
4. `systemctl --failed` 应为空；`journalctl -b -p err` 无面板/DRM 报错。
5. GNOME 是唯一会话（没有 Xorg/XFCE/KDE 可切）。若 gnome-shell 迟迟不起来，
   `tw220-dm-watchdog.timer` 会在开机 2 分钟后回检并重启 gdm；排查看 `journalctl -u gdm -b`。
6. 电池仍显示 0%（ADSP 固件缺失，与发行版无关）。

