# TW220 Linux rootfs

Debian 13 (trixie) arm64，带 XFCE 桌面（先用 Xorg `fbdev` 驱动跑固件帧缓冲，不依赖 MSM/DSI 驱动）。

## 0. 当前状态（2026-11-10 18:45）

**已写入系统盘，可以开机。**

- `sda5` 已 `mkfs.ext4`：UUID `6bb8606a-098f-4814-8622-b119f1fc8a91`，PARTUUID `27763913-f36c-42a4-8b6f-f8d62c8ab614`，已写入 rootfs **3.0 GB**
- 模块已装进 `/usr/lib/modules/7.2.12`：**4349 个 `.ko.xz`**，`modules.dep` / `modules.dep.bin` 已生成（depmod 1m09s）
- fstab 已按真实 PARTUUID 重写；`display-manager.service → lightdm.service` 已启用；`getty@tty0` / `getty@tty1` / `serial-getty@ttyAMA0` 都在
- ESP：Image 44,943,872 B `210c7611…daa`（`sbverify` OK）、GRUB EFI 2,270,888 B `5c43960d…9254`（`sbverify` OK）、grub.cfg `29da3493…a83c`

**首次开机建议**：先把盘留在 USB 盒子里开机（USB 通路已经实机验证过键盘可用），确认 rootfs 能挂上、XFCE 能起来；再装回机身走 PCIe NVMe（那条通路至今未实机验证）。

## 0.5 首启验证：console login 通了，lightdm 卡在 seat

实机首启现象：GRUB 第一项 → 正常挂根、systemd 起来、**tty 上出现 console login**（root 已可用），
但桌面没起。

从盘上 `/var/log/journal`（持久化）读出来的证据：

- `simple-framebuffer c6200000.framebuffer: fb0: simplefb registered!` —— framebuffer 正常
- `lightdm.service` Started，但 `lightdm.log` 停在 `Monitoring logind for seats`，**没有任何 seat/display server 创建记录**，
  之后 234 秒没动静，直到收到 SIGTERM
- 另有一条 `Could not enumerate user data directory /var/lib/lightdm/data`

根因：lightdm 1.32 上游默认 `logind-check-graphical=true`。本机现在只有 fbdev `simplefb`，
**没有 `/dev/dri/card0`**（`DRM_MSM` 还是模块、DSI 未启用），logind 因此不把 seat0 判为图形 seat，
lightdm 就一直等 seat，永不开 X。

修法（已写入盘，`install-desktop.sh` 已同步）：

```ini
[LightDM]
logind-check-graphical=false
```

外加三件配套：`/var/lib/lightdm/data` 目录、`nopasswdlogin` 组里加 `root`（lightdm 拒绝给 root 自动登录）、
`/etc/X11/Xwrapper.config` 允许 root 直跑 X。

## 0.6 默认 UI 缩放 2x（HiDPI）

XFCE 4.20 的「Window Scaling」只有 1x / 2x 两档（没有 1.5），对应 xfconf `xsettings` 通道的
`/Gdk/WindowScalingFactor`（int）。生效点有两处，优先级从高到低：

1. 个人：`/root/.config/xfce4/xfconf/xfce-perchannel-xml/xsettings.xml`
2. 系统默认：`/etc/xdg/xfce4/xfconf/xfce-perchannel-xml/xsettings.xml`

两处都已写成 `value="2"`。改完要重新登录（或 `systemctl restart lightdm`）才生效——GTK 在进程启动时读 XSETTINGS。

注意：当前 X 走 fbdev `simplefb`，分辨率 1920×1200，2x 后逻辑分辨率是 **960×600**。若觉得过大，
改回 1x 并把 `Xft/DPI` 调到 120~144（只放大文字，图标与边框不变）。

## 0.7 桌面背景空白：缺 `image-style`

现象：XFCE 起来了、面板正常，但桌面是一片底色，没有壁纸。

取证：`/root/.config/xfce4/xfconf/xfce-perchannel-xml/xfce4-desktop.xml` 里只有
`last-image` 一个属性，**没有 `image-style`**。xfdesktop 4.20 在缺少 `image-style` 时不画图，
只按 `color-style` 填底色——看起来就像"背景没设"。

顺带排除的怀疑：不是图像加载器缺失。gdk-pixbuf 的 PNG/JPEG 是**内置**的（`libgdk_pixbuf-2.0.so.0`
直接链 `libpng16.so.16` 和 `libjpeg.so.62`），`/usr/share/backgrounds/xfce/` 下的 loaders 目录里
没有 `libpixbufloader-png/jpeg.so` 是正常的。默认壁纸 `xfce-blue.jpg` 是 2880×1800，比 2560×1600
面板还大，够用。

修法（两处都写了，个人配置优先）：

```xml
<property name="last-image"  type="string" value="/usr/share/backgrounds/xfce/xfce-blue.jpg"/>
<property name="image-style" type="int"    value="5"/>   <!-- 5 = zoom，等比铺满 -->
<property name="color-style" type="int"    value="0"/>
```

位置：`/root/.config/xfce4/xfconf/xfce-perchannel-xml/xfce4-desktop.xml`（已改）与
`/etc/xdg/xfce4/xfconf/xfce-perchannel-xml/xfce4-desktop.xml`（系统级默认，已建）。
生效需要 `xfdesktop --reload` 或重新登录。

## 1. 盘上布局（2026-11-10 变更后）

原盘是 Windows（sda1 MSR / sda2 ESP / sda3 WinRE / sda4 NTFS Windows / sda5 WinRE）。
按用户决定删除 Windows 分区后：

| 分区 | 大小 | 标签 | 用途 |
|---|---|---|---|
| sda1 | 16M | — | MSR，未动 |
| sda2 | 260M | `SYSTEM` | ESP，FAT UUID `A022-7755`，放 shim/GRUB/Image/dtb/initrd |
| sda3 | 1000M | — | 原 WinRE，未动（已无用途） |
| sda4 | 8.0G | `EWOKOS` | 预留给 ewokos，**未格式化** |
| sda5 | 229.2G | `TW220ROOT` | Linux rootfs，ext4 |

GPT 备份：`disk-backup/sda-gpt-backup.bin`（`sgdisk --load-backup=... /dev/sda` 可回滚分区表）。

`mkfs.ext4` 属于不可逆清盘操作，由用户自己在 VM 里执行：

```bash
sudo mkfs.ext4 -L TW220ROOT -m 1 /dev/sda5
```

## 2. rootfs 内容

- 基线：`debootstrap --variant=minbase --arch=arm64 trixie`，约 300MB
- 桌面：XFCE4 + lightdm（本地自动登录）+ `xserver-xorg-video-fbdev`
- 输入：`xserver-xorg-input-libinput`（USB 键盘/鼠标，内核侧已 builtin）
- 中文：`fonts-noto-cjk` + `zh_CN.UTF-8` locale
- 网络：NetworkManager + wpasupplicant + `firmware-atheros`（WCN6855 走 ath11k）
- root 初始口令由 `TW220_PASS` 环境变量设定，主机名 `tw220`

构建脚本（都在 VM 里以 root 跑，产物落 VM 本地盘 `/var/tmp/rootfs`）：

| 脚本 | 作用 |
|---|---|
| `build-scripts/setup-rootfs.sh` | 换源（科大镜像，宿主实测 4.9MB/s vs deb.debian.org 143KB/s）、hostname、fstab、getty、串口 getty、root 口令 |
| `build-scripts/install-desktop.sh` | XFCE/Xorg/fbdev/字体/固件，写 `xorg.conf.d/20-fbdev.conf` 与 lightdm 自动登录 |
| `build-scripts/deploy-rootfs.sh` | 把 `/var/tmp/rootfs` rsync 到 `/dev/sda5`，并用真实 PARTUUID 重写 fstab |

## 3. 为什么用 fbdev 而不是 msm

内核里 `CONFIG_DRM_MSM=m`（且 DSI/面板驱动未启用），屏幕现在是固件 GOP 的 `simplefb`/`efifb`。
`xserver-xorg-video-fbdev` 可以直接在 `/dev/fb0` 上开 X，XFCE 能用，但**没有硬件加速**（滚动会慢）。
后续要做的是把 `DRM_MSM` + `SC_DISPCC_8280XP` + DSI 面板驱动编进来，那时再切成 `modesetting` 驱动。

## 4. 内核侧依赖（本轮已全部改成 builtin）

rootfs 能被挂载、能被读取的前提：

| 符号 | 值 | 作用 |
|---|---|---|
| `CONFIG_EXT4_FS` | y | 根分区文件系统 |
| `CONFIG_BLK_DEV_NVME` + `CONFIG_NVME_CORE` | y | 设备内是 PCIe NVMe SSD |
| `CONFIG_PHY_QCOM_QMP_PCIE` + `CONFIG_PHY_QCOM_PCIE2` | y | PCIe PHY，缺了 PCIe 控制器一直 `-EPROBE_DEFER` |
| `CONFIG_PCIE_QCOM` | y | DesignWare PCIe host（原本就是 y） |
| `CONFIG_USB_STORAGE` / `CONFIG_USB_UAS` | y | 备选：rootfs 放 USB 盒子里时也能起 |
| `CONFIG_EXT4_FS=y` 之外，`CONFIG_USB_HID`/`HID`/`XHCI` | y | 见 `kernel/README.md` 第 3 节 |

`Image` 44,943,872 B，SHA256 `210c7611…daa`（已 MOK 重签）。

## 5. 启动方式

GRUB 菜单直接 `linux ... root=PARTUUID=<sda5 的 PARTUUID> rw`，**不需要 initramfs**：
ext4 / nvme / pcie 都在内核里，内核自己能挂载根分区。

⚠️ 设备内部走的是 PCIe NVMe（`nvme0n1p5`），VM 里通过 RTL9210 USB 桥看到的是 `sda5`。
所以 fstab 和 `root=` 都必须用 **PARTUUID**，不能用 `/dev/sdx`。

## 6. 待办

- **首次开机验证**：USB 盒子路径（已通）→ 再装回机身走 PCIe NVMe（未验证）
- `CONFIG_DRM_MSM` + DSI 面板驱动（真·硬件加速显示、亮度、背光）；现在 `DRM_MSM=m` 但 DSI/面板驱动没启用，所以只能用 fbdev
- WiFi：`ath11k`、`qrtr`、`wcnss` 的模块已在 `/usr/lib/modules/7.2.12` 里（4349 个），但设备树/WCN6855 firmware 加载还没验证
- 蓝牙（`bt_qca`）
- 电源/电池：根因=ADSP 固件从未部署（驱动侧全部健康）;X13s 替代固件 PAS 认证被拒(-22),待取得 TW220 自家 Ntmer/tw220 固件族,详见 `kernel/README.md` 2026-11-12 PMIC 一节
- `sda3`（1000M WinRE 残骸）是否删除
- `sda4`（8G EWOKOS）首扇区仍有旧 NTFS 签名，`blkid` 会误报 `Windows`；装 ewokos 时重新格式化即可

## 7. 2026-11-11：改用 Debian 官方 ISO 的包重装 rootfs（不走 d-i，分区表零改动）

手搭的 rootfs 废弃，改成「只用 DVD ISO 里的包」装出来的标准 Debian 13.7 桌面系统。
**没有跑 debian-installer**——`sda1`–`sda6` 全是原样，只把 `sda5` 的内容替换掉。

### 7.1 构建过程（在 arm64 构建机上，原生）
1. `mount -o loop,ro iso/debian-13.7.0-arm64-DVD-1.iso /mnt/iso`（ISO 本身就是完整 apt 仓库：4535 个 deb）
2. `debootstrap --arch=arm64 --variant=minbase --no-check-gpg trixie /var/tmp/newroot file:///mnt/iso`
3. chroot 里 `sources.list` 只写 `deb [trusted=yes] file:///mnt/iso trixie main contrib`，`apt-get install`：
   `task-xfce-desktop`、`linux-image-arm64`、`initramfs-tools`、`lightdm`、`xorg`、
   `xfce4-terminal/thunar`、`sudo vim less rsync usbutils pciutils iproute2 iputils-ping`、
   `locales tzdata console-setup keyboard-configuration`、`fonts-dejavu-core fonts-noto-core`、
   `alsa-utils network-manager` → 共 **451 个包，1.3 G**
4. 配置沿用旧 rootfs：root 初始口令（`TW220_PASS`）、lightdm 自动登录 root 进 xfce、`WindowScalingFactor=2`、
   `xfce-blue.jpg` + zoom、`20-fbdev.conf`、`serial-getty@ttyAMA0` 覆盖、hostname `tw220`、
   `/etc/fstab` 用原 PARTUUID `27763913-…8ab614` + ESP `UUID=A022-7755`
5. `rsync -aHAX --delete --numeric-ids /var/tmp/newroot/ /dev/sda5 挂载点/`

脚本：`build-scripts/{chroot-do.sh, iso-stage1-sources.sh, iso-stage2-install.sh, iso-stage3-config.sh}`

### 7.2 内核与启动链的变化
- 内核换成 ISO 自带的 **`6.12.107+deb13-arm64`**（`linux-image-arm64`），带 Debian 生成的 initramfs（36.5 MB）
- initramfs 里已确认含 `usb-storage`、`uas`、`sd_mod`、`ext4`、`nvme`、`xhci-*`、`dwc3`、`phy-qcom-qmp`
  （官方内核里这些多是 `=m`，靠 initramfs 加载；`BLK_DEV_SD=m`、`EXT4_FS=m` 必须靠 initrd，不能省）
- GRUB 的 `Linux Desktop` 项改成从根分区取内核：
  `linux ($rfs)/boot/vmlinuz-6.12.107+deb13-arm64 … rw rootwait` + `initrd ($rfs)/boot/initrd.img-…`
- ESP 上的自编 7.2.12 `Image` + `initrd.img` 仍保留，只给 `Recovery` 项用

### 7.3 已知差异 / 遗留
- 官方内核 **没有 `CONFIG_DRM_SIMPLEDRM`**（只有 `CONFIG_FB_SIMPLE=y`），显示走 `fbdev` + `/dev/fb0`，
  与早前 fbdev 阶段一致；分辨率由固件模式决定，不是 simpledrm 的 2560×1600
- ISO 是 DVD-1，**没有 non-free-firmware**，WCN6855 WiFi 固件不在里面 → WiFi 依旧起不来
- 系统默认离线：`/etc/apt/sources.list` 里的 `file:///mnt/iso` 源已注释掉，装包前先把 `sda6`（DEBISO）挂到 `/mnt/iso`

## 8. 2026-11-12：Wi-Fi 免登录自动连接（PSK 内联，不再依赖 KWallet）

盘上现状（本次实测 `/mnt/j11`，与第 7 节记录不同）：Debian 13 + **KDE Plasma + sddm + plasma-nm + KWallet**
（`plasma-desktop`/`plasma-nm`/`sddm` 已装，`lightdm`/`xfce4` 不在），NetworkManager 1.52.1。

`/etc/NetworkManager/system-connections/` 里原本两条 wifi：

| 连接 | 改前 | 结果 |
|---|---|---|
| `home`（家庭 WiFi，SSID/BSSID 略） | `psk-flags=1` + `permissions=user:tw220:;` | 密码只存在 KDE 钱包 `~/.local/share/kwalletd/kdewallet.kwl`（加密，磁盘无明文）；连接又只归属 tw220，未登录时 NM 判定不可用 → 必须登录解锁钱包才连得上 |
| `M` | psk 明文内联、无 `permissions` | 本身就能开机即连 |

改法（目标：连接系统级、密码明文内联，NM 自己就是 root，不需要任何 secret agent）：

```bash
# 在线系统上的等价命令
nmcli connection modify home -permissions '' wifi-sec.psk-flags 0 wifi-sec.psk '<PSK>'
nmcli connection modify M -permissions '' connection.autoconnect true
nmcli connection reload
```

离线改盘（本次做法）：编辑 `/etc/NetworkManager/system-connections/{home,M}.nmconnection`

- 删掉 `permissions=user:…:;` 整行（留空 = 对所有用户/系统可用，开机就能自动激活）
- `[wifi-security]` 里去掉 `psk-flags=1`（即回到默认 `0` = 密码存在连接文件里）、写入 `psk=<明文>`
- `[connection]` 显式 `autoconnect=true`
- `chown root:root`、`chmod 600`（NM 拒绝读权限过宽的 keyfile）

验证：

- `nmcli -f connection.autoconnect,wifi-sec.psk-flags connection show home` → `yes` / `0`
- 未登录状态验证：停掉 sddm（`systemctl stop sddm`）后 `journalctl -u NetworkManager -b | grep -i "Connected to wireless"`，
  `nmcli dev status` 里 `wlP6p1s0` 应为 `connected`
- 本次离线校验：两份 keyfile 用严格 INI 解析通过，`psk` 均为明文、无 `permissions` 键；`/var/lib/systemd/rfkill/*` 为 `0`（未软禁），
  `NetworkManager.state` 里 `WirelessEnabled=true`

注意：以后用 Plasma 托盘连新 Wi-Fi 仍会把密码塞进钱包（`psk-flags=1`）。要让新网络也免登录连，
用 root 跑 `nmcli dev wifi connect <SSID> password <PSK>`，或建完补一条
`nmcli con mod <id> wifi-sec.psk-flags 0`。钱包本身没动（其它程序仍在用），只是 wifi 不再依赖它。

改前备份：VM `/var/tmp/nmconf-backup-20261112-010545/`（两份 keyfile，600）。

### 8.1 同一轮：KWallet（密码本）彻底停用

**为什么不能 `apt remove kwallet6`** —— 先查了 dpkg 的硬依赖，`kwallet6` 被下面这些**已装**包
`Depends` 着：

```
plasma-workspace   kwallet6 + libkf6wallet6
plasma-nm          kwallet6 + libkf6wallet6
kio6               kwallet6 + libkf6wallet6
drkonqi            kwallet6 + libkf6wallet6
```

也就是说删包会把 **Plasma 桌面本体（plasma-workspace/plasma-nm）和 KIO 一起带走**，桌面直接起不来。
所以改成“运行时卸载”：包留着（只是让依赖满足），钱包的运行链路全部拆掉。

做了三件事：

1. **配置文件全部删掉**（用户原先要求写过，现按指示删净）：
   `/home/tw220/.config/kwalletrc`、`/etc/xdg/kwalletrc`、`/root/.config/kwalletrc` 已不存在，
   `find / -name 'kwalletrc*'` 为空。
2. **钱包数据搬出用户目录**：`/home/tw220/.local/share/kwalletd/{kdewallet.kwl,kdewallet.salt}`
   → VM `/root/wallet-removed-backup-20261112/`（root only，可回滚）。用户目录下已无 `kwalletd/`。
3. **封掉 kwalletd 的 D-Bus 自动激活**：`org.kde.kwalletd5/6` 服务文件在
   `/usr/local/share/dbus-1/services/` 以及 `/home/tw220/.local/share/dbus-1/services/`、
   `/root/.local/share/dbus-1/services/` 三处被同名影子文件覆盖：

```ini
[D-BUS Service]
Name=org.kde.kwalletd6
Exec=/bin/false
Hidden=true
```

`Hidden=true` 让总线直接忽略这个服务（不再按 `/usr/share/dbus-1/services/` 里那份拉起
`/usr/bin/kwalletd6`）；就算某个总线实现不认 `Hidden`，`Exec=/bin/false` 也会让它立刻退出。
二进制本身留着，`dpkg -S` 一类的完整性检查不受影响。

效果：系统里再也起不来 wallet 守护进程，也没有任何钱包数据；依赖钱包的 KDE 程序会表现为
“不保存密码/每次询问”，不会再弹解锁框。wifi 完全不受影响——第 8 节已把 PSK 内联进 NM 系统连接。

想恢复钱包：删掉那三处影子 service 文件、把 `/root/wallet-removed-backup-20261112/` 里的
`.kwl`/`.salt` 搬回 `~/.local/share/kwalletd/`、按需重写 `kwalletrc` 的 `Enabled=true`。

