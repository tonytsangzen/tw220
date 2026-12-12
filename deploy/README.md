# 部署到 TW220 系统盘（ESP）

**状态：已完成**。SB 相关数据已备份，Secure Boot 链 + GRUB + 内核已写入 ESP，
Windows 的文件一个没动。

## 1. 挂上来的盘（实测）

| 项 | 值 |
|---|---|
| 设备 | `/dev/sda`，238.47 GiB，`RTL9210 NVME`（USB 桥接） |
| 分区表 | GPT，Disk ID `348565A1-4283-4063-9B47-23E4C91EF497` |
| sda1 | 16M，Microsoft reserved |
| **sda2** | **260M EFI System（label `SYSTEM`，FAT UUID `A022-7755`，PARTUUID `84f7fd96-fe18-401a-8451-edd023cb7cb8`）** |
| sda3 | 1000M，Windows recovery |
| sda4 | 236.4G，NTFS `Windows` |
| sda5 | 808M，Windows recovery |

ESP 原来 102M 已用（120 个文件），部署后 **147M 已用 / 110M 空闲**。

## 2. 备份（`../disk-backup/`）

| 文件 | 内容 |
|---|---|
| `esp-sda2-full.tar.gz` | ESP 全量（15 MB 压缩包，含 EFI/Microsoft/Boot、EFI/Boot/bootaa64.efi、Persisted_Capsules.bin、System Volume Information） |
| `esp-sha256.txt` | ESP 全部 120 个文件的 SHA256 清单 |
| `sb-critical/` | 单独提出来的 SB 关键件：`winsipolicy.p7b`、`BCD`、`bootmgfw.efi`、`bootmgr.efi`、`EFI/Boot/bootaa64.efi`、`Persisted_Capsules.bin`（70 MB，固件 capsule） |

没备份的：Windows 系统盘内容（用户明确说不用）、`PK/KEK/db`（在板载 SPI NOR 里，
从 PC 侧读不到）。

**回滚**：`mount /dev/sda2 /mnt && tar xzf disk-backup/esp-sda2-full.tar.gz -C /mnt`
即可把 ESP 恢复到出厂状态（另外把 `/EFI/tw220*` 目录删掉即可）。

## 3. 部署了什么

```
ESP (A022-7755)/
├── EFI/
│   ├── Boot/
│   │   ├── BOOTAA64.EFI            ← shim（原来这里是微软的 bootaa64.efi，已改名留档）
│   │   ├── grubaa64.efi            ← 我们签的 GRUB（默认路径的第二阶段）
│   │   ├── mmaa64.efi              MokManager
│   │   └── bootaa64.efi.winbak     ← 原来微软那份 Windows fallback 引导器（3.0 MB，未删）
│   ├── Microsoft/Boot/bootmgfw.efi ← 原样未动（Windows 真正的引导器，GRUB 菜单要 chainload 它）
│   ├── tw220/                       ← 正常启动链（44 MB）
│   │   ├── shimaa64.efi             Debian shim 16.1，微软双签（MS UEFI CA 2011 + CA 2023）
│   │   ├── grubaa64.efi             我们编的 GRUB 2.14，MOK 签名
│   │   ├── mmaa64.efi               MokManager（shim 加载用，Debian 签名）
│   │   ├── Image                     7.2.12 内核，MOK 签名（40.69 MB）
│   │   ├── initrd.img                最小 initramfs（busybox → shell，994 KB）
│   │   ├── sc8280xp-ntmer-tw220.dtb  TW220 设备树（130 KB）
│   │   ├── MOK.der                   enroll 用的证书
│   │   └── grub.cfg                  菜单
│   └── tw220-enroll/                ← 首次 enroll MOK 专用（1.9 MB）
│       ├── shimaa64.efi             同一个 shim
│       └── grubaa64.efi             ← 其实是 MokManager（同名骗 shim 加载它）
├── mmaa64.efi                       ← shim 验签失败时在本目录找 MokManager（0.9 MB）
└── Persisted_Capsules.bin           ← 原样未动
```

写入后逐个做了 SHA256 校验，和 Project 里的源文件**完全一致**：

| 文件 | SHA256 |
|---|---|
| Image | `2e1bc86f8caf2167bf023f3d495d9fe1b766962dcffc7699d634eb3ce07400a9`（45,142,184 B，`DRM_SIMPLEDRM=y` 版；此表其余行是更早一次部署的记录） |
| grubaa64.efi | `15d8ec943f100c0399b55c65a852a48c73a9bcbbd52ab5fb297e9faae5b6c5e9` |
| initrd.img | `622b4e0195e3b381d680de68e465d3155ba09e25880b8791c090fa2f8658d995` |
| dtb | `70d0a1d8543f90c4556b09132bcfe8353b57cd3479be1745af1a0a6d556b9c5c` |
| shimaa64.efi | `e5446d2a09dfae3fa476e7635e3d25733afefa3c821932c0684e1f57b60a4744` |
| mmaa64.efi | `5bf3d180f392dd89586441eb12cbcabe23f30519dcb5ad81dcd79a7d454a5b1c` |
| MOK.der | `59f3a38e845758e24176a3b5cc3423703bbf195c2c97f7bbea7d88c8b9bb6a9e` |
| grub.cfg | `ee4a1527748ee818cb358fb6b5fad30e3a1d1e33abd4ad17e73f59d7b16c0882` |
| EFI/Boot/BOOTAA64.EFI | `e5446d2a09dfae3fa476e7635e3d25733afefa3c821932c0684e1f57b60a4744`（= 同一个 shim） |
| EFI/Boot/grubaa64.efi | `15d8ec943f100c0399b55c65a852a48c73a9bcbbd52ab5fb297e9faae5b6c5e9`（= 同一个 GRUB） |
| /mmaa64.efi | `5bf3d180f392dd89586441eb12cbcabe23f30519dcb5ad81dcd79a7d454a5b1c`（= 同一个 MokManager） |

改动前的微软 fallback 引导器留在 `EFI/Boot/bootaa64.efi.winbak`
（`bd0a73b853e6687aefb5ffe9248cc2e938a3d75f967c0645fdffb05611283598`，和备份清单一致）。

没做的：**没建 UEFI 启动项**（NVRAM 在板载 SPI NOR，VM 里的 efibootmgr 改的是虚拟机自己的
NVRAM），要上机时用固件的 Boot Menu/Boot From File 选择。

## 4. 为什么之前还是进了 Windows

盘上原来有两处「Windows 兜底」，任何一个都能把启动带回 Windows：

1. **`\EFI\Boot\bootaa64.efi`** —— 微软 bootmgfw 的副本（3.0 MB，短名 8.3 兼容），
   是固件在**没有匹配启动项 / BootOrder 失效 / 从可移动设备启动**时唯一会去加载的默认路径。
2. **NVRAM 里的 `Windows Boot Manager` 启动项** —— 指向 `\EFI\Microsoft\Boot\bootmgfw.efi`，
   只要它排第一，正常开机永远轮不到别的 loader。

处理结果：

- 第 1 条已清理：`bootaa64.efi` 改名为 `bootaa64.efi.winbak`（没删，可随时还原），
  默认路径改成 **我们的链**：`BOOTAA64.EFI`(shim) + `grubaa64.efi`(我们的 GRUB) + `mmaa64.efi`(MokManager)，
  另外 ESP 根也放了一份 `\mmaa64.efi`（shim 验签失败时会去那儿找）。
- 第 2 条在 SPI NOR 的 NVRAM 里，**从 PC 侧改不了**（VM 里的 efibootmgr 只是改虚拟机自己的 NVRAM）。
  要么在固件 Boot Menu 里选 `Boot From File`，要么在 Windows 里用下面的 bat 改启动项路径。

## 5. 上机怎么启动

### 路线 A：啥都不改，先开机看默认路径（推荐先试这个）

开机 → 落到 `\EFI\Boot\BOOTAA64.EFI` → shim（微软双签，固件直接放行）→ 加载 `grubaa64.efi`。
此时 MOK 还没注册，shim 会显示：

```
Verification failed: (0x1A) Security Violation
```

并给出 **Shim UEFI key management / Perform MOK management** 入口 —— 按提示进去，就是 MokManager：

1. `Enroll key from disk`
2. 选 ESP → `\EFI\tw220\MOK.der`
3. `Continue` → `Yes` → `Reboot`

再开机（同样路径）→ shim 验过 MOK → GRUB 菜单 → 选第一项 → 内核启动、日志上屏。

### 路线 B：固件里手动选（Boot Menu → Boot From File）

- 第一次 enroll：选 `\EFI\tw220-enroll\shimaa64.efi`（同目录的 `grubaa64.efi` 就是 MokManager，直接进 MOK 界面）
- enroll 之后：选 `\EFI\tw220\shimaa64.efi`（或默认路径 `\EFI\Boot\BOOTAA64.EFI`）

### 路线 C：在 Windows 里改启动项路径（NVRAM 那条走不动时最有效）

`deploy/windows/tw220-boot.bat`，**管理员** cmd 里跑：

```bat
tw220-boot.bat enroll     :: 下次开机进 MokManager，注册 MOK.der
tw220-boot.bat linux      :: 下次开机进 shim → GRUB → Linux
tw220-boot.bat windows    :: 恢复原样，回 Windows（= bcdedit /set {bootmgr} path \EFI\Microsoft\Boot\bootmgfw.efi）
```

原理是把 `Windows Boot Manager` 这一项指向的 loader 换成我们的 shim（只认微软签名的 shim，
所以不能直接指 grub）；改动可逆，`windows` 一条命令就还原。

### 想回 Windows

- GRUB 菜单第三项 `Windows Boot Manager`（chainload `\EFI\Microsoft\Boot\bootmgfw.efi`）
- 或固件 Boot Menu 直接选 Windows
- 或把默认路径还原：`mv /EFI/Boot/bootaa64.efi.winbak /EFI/Boot/bootaa64.efi`

### 如果固件允许临时关 Secure Boot

那就更简单：Boot From File 直接选 `\EFI\tw220\grubaa64.efi`，跳过 shim 和 MOK（GRUB 本身
不校验内核）。

## 6. 屏幕日志是怎么来的

- 内核配置里 **`CONFIG_FB_EFI=y` + `CONFIG_FRAMEBUFFER_CONSOLE=y` + `CONFIG_VT=y`**，
  所以 `console=tty0` 会走固件留下的 GOP framebuffer（efifb），不依赖 msm/dpu 驱动
  （`CONFIG_DRM=m`，initramfs 里没加载）。
- 菜单里同时给了 `console=ttyAMA0,115200 earlycon`，屏幕不亮时从 USB-C 串口/EUD 抓同样的日志。
- `loglevel=7 ignore_loglevel`：全部级别日志都打出来。
- initramfs 起来后会打印：`uname -r`、`/proc/cmdline`、`/proc/fb`（framebuffer 名字）、
  `/sys/class/graphics`、`/sys/class/drm`，方便判断显示通路到底通到哪一步。

如果屏幕完全没输出，先看 `/proc/fb`：空的就说明固件没给 GOP framebuffer（这时只能走串口）。

## 7. 还没做的（下一步）

1. **Linux 根文件系统**：现在只到 initramfs shell，盘上还没有 Linux root 分区（要缩 Windows
   或者换盘，属于破坏性操作，等你确认）。
2. **initramfs 里装模块**（nvme/xhci/msm 等）+ 挂根分区 → 真正的可登录系统。
3. 固件层面的启动项（BootOrder）需要在机器上用 `efibootmgr` 或固件 Setup 建；
   眼下用默认路径（已换成我们的链）或 `deploy/windows/tw220-boot.bat` 都能绕过去。

## 8. 复现 / 重新部署

```bash
# 重新生成 initramfs（busybox shell）
bash ~/work/tw220/deploy/build-scripts/build-initramfs.sh

# 用部署版菜单重编 GRUB 并签名
bash ~/work/tw220/deploy/build-scripts/build-grub-efi.sh

# 内核签名（改了内核要重签）
bash -lc 'sbsign --key ~/work/tw220/sign/keys/MOK.key \
  --cert ~/work/tw220/sign/keys/MOK.crt \
  --output ~/work/tw220/deploy/out/Image ~/work/tw220/kernel/out/Image'

# 写入 ESP（ESP_DEV 可用环境变量覆盖）
sudo bash ~/work/tw220/deploy/build-scripts/deploy-to-esp.sh --dry-run
sudo bash ~/work/tw220/deploy/build-scripts/deploy-to-esp.sh
```

## 9. 黑屏排查（2026-11-10 实机反馈）

**现象**：内核日志正常打到 `0.360483] ima: No TPM chip found, activating TPM-bypass!`
然后整屏变黑，没有进 shell，也没有 panic 字样。

**从截图里读到的关键信息**（这屏之前的日志已滚出屏幕）：

```
0.114469] Console: switching to colour frame buffer device 240x75      ← 1920x1200（240*8 / 75*16）
0.116709] simple-framebuffer c6200000.framebuffer: fb? simplefb registered!
0.133310] clocksource: arch_mmio_counter ...
0.139309] arch-timer-mcio 17c20000.timer: mcio timer running at 19.20MHz (virt)
0.147000] hw perfevents: enabled with arm_pmu PMU driver, 7 counters available
0.360483] ima: No TPM chip found, activating TPM-bypass!
```

**两个可疑点**：

1. **有两套几何在抢同一块显存**。`Console: switching … 240x75` 是 fbcon 打印的
   **字符网格**（列×行），不是分辨率：本次内核只编进了 8×8 与 8×16 两种字体
   （`CONFIG_FONT_8x8=y`、`CONFIG_FONT_8x16=y`，6x11/7x14/10x18 都没编），
   大屏默认用 8×16 → 240×8=1920、75×16=1200，即内核拿到的 framebuffer 是 1920×1200。
   而 DT 的 `chosen/framebuffer@c6200000` 写的是 2560×1600 / stride 10240（vendor 按面板原生填的）。
   面板原生确实是 2560×1600，但**固件交给内核的 GOP 模式不一定是原生**，
   常见的做法是给一个 1920×1200 的画面由显示控制器缩放上屏。
   结论：控制台在固件的 1920×1200 那块上，DT 这份 simplefb 是第二块、几何还对不上——
   这正是要关掉它的理由。真值由菜单「① 显示信息」里的 `videoinfo` 实测给出。
2. **这段显存没有进 `reserved-memory`**。DT 的 `/memory` 节点 size 是 0（靠 EFI memmap 提供 RAM），
   显存区不在 reserved 里 → 一旦内核开始大块分配（正好是解 initramfs 的位置），
   这块内存会被页分配器收走并清零 → 屏幕直接黑，后续日志全打在“已不属于自己”的内存里，
   看不见，也就没有 panic 可看。日志停在 0.36s、紧随其后黑屏，符合这个时机。

**已做的改动**（只动 DTS，内核本身没重编）：

- `chosen/framebuffer@c6200000` 加 `status = "disabled"`：控制台本来就落在固件 `efifb` 上
  （日志里 `Console: switching … 240x75` 出现在 `simplefb registered!` 之前），
  DT 这份 simplefb 是第二块、几何还和固件不一致，关掉省得两套几何打架；
- `reserved-memory` 新增 `framebuffer-mem@c6200000`（16 MB，`no-map`），把固件显存钉死。
  16 MB 同时覆盖 1920×1200（9.2 MB）和 2560×1600（16.4 MB）两种几何，不用先赌哪个是对的；
- 菜单全部入口加 `consoleblank=0 keep_bootcon`（排除屏幕自动消隐、bootconsole 被摘掉）；
- 新增诊断入口：`initcall_debug loglevel=8` —— 卡在哪个 initcall 会直接把名字和耗时打出来；
- 新增「① 显示信息」入口：跑 GRUB `videoinfo`，直接把**固件 GOP** 的
  resolution / stride / framebuffer base 打在菜单屏上（停 30 秒可拍），
  用来把「显存基址、实际模式」从推断变成实测。

产物：dtb `70d0a1d8543f90c4556b09132bcfe8353b57cd3479be1745af1a0a6d556b9c5c`，
GRUB `15d8ec943f100c0399b55c65a852a48c73a9bcbbd52ab5fb297e9faae5b6c5e9`（已重新签名、已部署校验）。

**如果换完还黑屏**，下一步按这个顺序做：

1. 选诊断入口重开一次，拍最后一行 —— 若最后一行是某个 initcall，就按名字去修 DT/关驱动；
2. 若最后一行仍是 `ima:` 且没有更多信息，就要一条不依赖屏幕的通道：
   - 串口：DT 里 `serial0 = &uart2`（geni uart @0x988000），需要 USB-C/pogo 转串口线；
   - 或者等 Linux root 分区方案定下来后，让 initramfs 挂上 ESP 把 dmesg 写进 `bootlog.txt`，
     这样黑屏也能事后读日志（现在还缺 vfat/nvme 模块和可用根分区）。

## 10. 第二轮：为什么是「0.36s 之后整屏黑」

**先纠正一次假阴性**：上一版把 DTB（framebuffer 几何 + 保留区）和 GRUB（塞了
`videoinfo/efi_gop/video_fb` 模块和一个新入口）**一起**换了。实机反馈变成
「选完菜单跳到左上角光标，然后全黑，内核日志一条都没有」——这和上一轮
「日志打到 0.36s 才黑」不是同一个现象，变量混在一起，那次结果不能当证据。
GRUB 已回滚成原样（模块清单、菜单都恢复），`framebuffer@c6200000` 也恢复成 vendor 原值，
这一版相对「日志能打出来那次」只多了两样东西：DT 里的 16 MB `no-map` 保留区、
以及内核参数 `clk_ignore_unused pd_ignore_unused`。

**新机制假设（比「显存被抢」更贴合时间点）**：

`clk_disable_unused` 和 `genpd_power_off_unused` 都是 **late_initcall**，
时间戳正好落在 0.3～0.4s —— 也就是日志断掉的那个点。TW220 的显示是固件在扫
（本内核 `CONFIG_DRM=m`，msm/dsi 驱动根本没加载），所以 display 的时钟和电源域
**没有任何驱动认领**；内核一旦执行这两个 late_initcall，就会把「没人用」的时钟关掉、
把「没人用」的电源域断电 → 屏幕失去信号，整屏黑，而内核自己还在往下跑
（所以没有 panic、没有 oops，只是看不见）。

旁证：DTS 里 `vreg_l6b` 标着 `// always-on because of dsi` 并强制
`regulator-boot-on` + `regulator-always-on` —— vendor 已经踩过「内核把 DSI 需要的东西关掉」这个坑。

**这一版的开关**：`clk_ignore_unused pd_ignore_unused`（只加参数，不动显示代码）。
判据：
- 若日志越过 0.36s 一直往下打、最后进 initramfs 的 busybox shell → 就是时钟/电源域被关，收工；
- 若仍停在 0.36s 附近黑屏 → 换「诊断（initcall_debug）」入口，看最后一个 initcall 名字，
  按名字决定是拉黑那个 initcall 还是给它 `no-map`/保留；
- 若日志压根不出现（像上次那样）→ 那才轮到怀疑 fb 通路（`fbcon=nodefer`、`video=`、GRUB 残留模式）。

**教训**：一次只改一个变量。上一轮同时改 DTB + GRUB，直接浪费了一次实机复现。

## 11. USB 键盘（进 shell 后打不了字）

现象：日志已经一路打到底、进了 initramfs 的 busybox shell，但 USB 键盘没反应。

原因：Debian 的 arm64 配置把 USB 整条链都编成模块——`CONFIG_USB=m`、`CONFIG_USB_DWC3=m`、
`CONFIG_HID=m`、`CONFIG_USB_HID=m`。盘上没有 Linux root 分区，initramfs 里也没有 `modprobe`
（见第 7 节），**`=m` 的驱动一个也加载不了**，所以 shell 起来了但没有任何输入设备。

处理：把这条链改成 `=y` 编进内核，重编 Image（42,482,176 B，已 MOK 重签，见 `kernel/README.md` 第 3 节）。

关键依赖（这次踩到的）：DT 里 `usb_0_dwc3` 的 `phys = <&usb_0_hsphy>, <&usb_0_qmpphy QMP_USB43DP_USB3_PHY>`，
combo PHY 驱动一缺，dwc3 就永远 `-EPROBE_DEFER`；而 `PHY_QCOM_QMP_COMBO` 的 Kconfig 写着
`depends on DRM || DRM=n`，于是必须把 `DRM` 核心也编成 `=y`（只是核心，`CONFIG_DRM_MSM` 等显示驱动仍是 `=m`，
所以屏幕依旧由固件扫描输出，不会多出一个 DRM 驱动来抢 fb）。

第二轮（同样配置改完、实机仍无键盘）定位到的漏项：`usb_0` 节点上的
`interconnects = <&aggre1_noc MASTER_USB3_0 …>, <&gem_noc … &config_noc …>`，这几个 NoC provider 全在
`CONFIG_INTERCONNECT_QCOM_SC8280XP=m` 里；PHY 的 `vdd/vdda` 供电在 `CONFIG_REGULATOR_QCOM_RPMH=m` /
`REGULATOR_QCOM_SPMI=m` 里。provider 是 `=m` 在无 modprobe 的环境里等于不存在，dwc3 就永远 `-EPROBE_DEFER`。
三个都改 `=y` 后 Image = 42,582,184 B，`7f09d9c3…cadb`。

同时 initramfs 的 `/init` 改成分三屏自打印 USB 诊断（`devices_deferred` → USB 枚举/Type-C 角色/输入设备 →
`dmesg` 过滤 usb|phy|typec|glink），每屏停 20 秒，键盘不可用时拍照即可定位。

### 第三轮：三屏自诊断照片定性 —— 根因在电源树最顶上

实机三屏照片（`diag_*.jpg`）的 `[deferred]` 给出了完整因果链：

```
a600000.usb (usb_0 dwc3)  ← supplier 88e5000.phy not ready      (usb_0_hsphy = snps-hs-5nm-phy)
88e5000.phy               ← wait for regulators-2/ldo7
18200000.rsc:regulators-2 ← wait for regulators-1/bob
18200000.rsc:regulators-1 ← supplier regulator-vph-pwr not ready  ★总根因
```

`regulator-vph-pwr` 就是 DTS 里的 `vreg_vph_pwr`（`regulator-fixed`, `VPH_VCC3R9`）。而
`CONFIG_REGULATOR_FIXED_VOLTAGE=m` —— 驱动是模块，节点建了但没人 bind，于是
`regulators-1` 的 `vdd-bob-supply` 永远等不到，整棵 PMIC 电源树全部卡住，四个 usb 控制器 + 两个 pcie 一起 defer。
改 `=y` 后重编（42,582,184 B，`76a227c8…5609`）。

同屏还看到（非 USB 主因，记录备查）：
- `pmic-glink: failed to initialize pdr` —— `pdr_handle_alloc()` 失败，Type-C 角色/VBUS 上报拿不到；
  USB host 模式（`dr_mode="host"`）不一定需要它，但如果补完电源后键盘仍不上电，就先查这里。
- `qcom_aoss_qmp c300000.power-management: failed to acquire ipc mailbox` + `supplier 400000.mailbox not ready`
- `qcom-smem: failed to retrieve hwlock`（`HWSPINLOCK_QCOM` 原为 `=m`，已改 `=y`）
- `aux_bridge: failed to acquire drm_bridge`（因为 `DRM_MSM` 仍是 `=m`，属预期，不影响 fbcon）

### 第四轮：电源树通了、USB 控制器不 deferred 了，但 dmesg 里连 xhci 都没有

`=y` 修完 `REGULATOR_FIXED_VOLTAGE` 后，`devices_deferred` 里 `a600000.usb` / `88e5000.phy` /
`regulators-1,2` 全部消失，只剩 pcie / pmic-glink / aux_bridge。但 dmesg 里一条 `dwc3`/`xhci` 都没有，
`/sys/bus/usb/devices` 空。原因：`CONFIG_USB_XHCI_HCD=m`、`CONFIG_USB_XHCI_PLATFORM=m`。
dwc3 host 模式要挂 `xhci-hcd` 子设备给 `xhci-plat` 驱动，模块没加载 = 主机侧不上线。

用户侧的关键判据：**GRUB 里键盘正常**。GRUB 自带 xHCI 驱动，说明控制器硬件、供电、Type-C 链路都没问题，
纯粹是内核少编了 xHCI。改 `=y` 后 Image = `470b7121…4f3b`。

上机判据（进 shell 后）：
- `cat /proc/bus/input/devices` 能看到键盘；
- `dmesg | grep -i xhci` / `| grep -i dwc3` 能看到控制器；
- 若仍无输入：`dmesg | grep -iE "dwc3|phy|glink|ucsi"` 看是否停在 `deferred probe`——
  `cat /sys/kernel/debug/devices_deferred` 需要 debugfs，initramfs 里可能未挂，先看 dmesg 即可。

### 11.6 rootfs 首启黑屏：`BLK_DEV_SD=m`（无 initramfs 启动的静默死机）

现象：GRUB 第一项启动后，屏幕停在 10.7s 的 `sync_state() pending due to …` 刷屏，之后**再无输出**，
没有 panic、没有 `VFS: Mounted root`。

排查：`USB_STORAGE=y`、`USB_UAS=y`、`SCSI=y` 都已是 builtin，但 `CONFIG_BLK_DEV_SD=m`。
`sd` 是 SCSI 磁盘设备驱动，没有它就不会出现任何 `/dev/sdX`，`root=PARTUUID=… rootwait`
会**静默等待**（`rootwait` 不打错误），于是永远停在最后一行内核日志。

`sync_state() pending due to …` 属干扰项：`fw_devlink_sync_state` 默认 strict
（`CONFIG_FW_DEVLINK_SYNC_STATE_TIMEOUT` 没开），`1c00000.pcie`(pcie4) 永不 probe，
被它供血的 gcc/interconnect/rpmhpd 就永远不能 sync_state，每轮 deferred probe 刷一遍。
它不是 hang 的原因。

修法：`CONFIG_BLK_DEV_SD=y` → Image 44,943,872 B `558fc875…fb6e`；判据是
`grep sd_mod modules.builtin` 有输出。

顺带确认的依赖（都已 `=y`，可用于自查）：`SCSI`、`SCSI_LOWLEVEL`、`BLK_DEV_SD`、`USB_STORAGE`、
`USB_UAS`、`BLK_DEV_NVME`、`NVME_CORE`、`EXT4_FS`、`JBD2`、`EFI_PARTITION`、`MSDOS_PARTITION`。

## 11.7 显示从 `simplefb` 换成 DRM `simpledrm`

上一版内核只有 fbdev `simplefb`：`fb0` 有了，但**没有 `/dev/dri/card0`**。由此带出两个后果——
`systemd-logind` 不把 seat0 当图形 seat（lightdm 被迫用 `logind-check-graphical=false` 绕过），
X 只能用 `fbdev` 驱动、分辨率锁死在 DT 里写的值。

换成 `CONFIG_DRM_SIMPLEDRM=y` 后：

- `/dev/dri/card0` 出现，seat0 成为图形 seat，X 可走 `modesetting`；
- `CONFIG_FB_SIMPLE` 被 Kconfig 自动禁掉（`depends on !DRM_SIMPLEDRM`），两者不会抢同一个
  `simple-framebuffer` 节点；
- `CONFIG_DRM_FBDEV_EMULATION=y` 让 `drm_fbdev_shmem` 继续注册 `/dev/fb0`，conhost/fbdev
  客户端照旧可用，`console=tty0` 的日志输出不受影响。

新版内核：`deploy/out/Image` = **45,142,184 B**，SHA256
`2e1bc86f8caf2167bf023f3d495d9fe1b766962dcffc7699d634eb3ce07400a9`（MOK 已重签、`sbverify` OK，
已写入 `EFI/tw220/Image`，盘上复算一致）。未签名的原始 `kernel/out/Image` = 45,140,480 B
`9e968308fd7a4f21569c937a2b452b72fead48ce823a5c5f38d17838c97ff7a1`。

验证要点（开机后）：

```bash
ls -l /dev/dri/card0            # 应有
cat /sys/class/drm/card0-*/modes | head    # 期望看到 2560x1600
dmesg | grep -i -E "simpledrm|drm" | head  # 期望 [drm] Initialized simpledrm ...
```

如果 `card0` 在但 X 还是 fbdev，把 `/etc/X11/xorg.conf.d/20-fbdev.conf` 挪走，让 X 自动选
`modesetting` 即可（`modesetting_drv.so` 已在 rootfs 里）。

## 12. EwokOS 启动项（GRUB chainload）

来源：`~/work/ewokos/machines/q8b/efi`。那套 EwokOS 的 UEFI loader（`main.c` → `BOOTAA64.EFI`）
按固定顺序在同一分区里找 payload：

```
\q8b\KERNEL.BIN    →  \KERNEL.BIN    →  \EFI\BOOT\KERNEL.BIN
\q8b\INITRAMFS.IMG →  \INITRAMFS.IMG →  \EFI\BOOT\INITRAMFS.IMG
（ROOTFS.IMG 同理；本次没有这个文件，走 initramfs 模式）
```

所以 payload **不能**放 `/EFI/BOOT`——那里已经是 shim（`BOOTAA64.EFI`），同名会顶掉
Secure Boot 链。改用它的**首选路径** `/q8b/`：

| ESP 路径 | 内容 | 大小 | SHA256 |
|---|---|---|---|
| `/EFI/EWOKOS/BOOTAA64.EFI` | EwokOS loader，**已 MOK 签名** | 23,720 B | `12164485a12659e09832df3e41c441dc885399b15fdc8f4b8fc137b809ce5d45` |
| `/q8b/KERNEL.BIN` | EwokOS 内核 payload | 754,024 B | `99031da018c37a243bac343979a99490200eeeec1c45c40cb7bda50548cdb18a` |
| `/q8b/INITRAMFS.IMG` | 16 MiB ext3 initramfs | 16,777,216 B | `9f73fab95926365d1c18a19732022920f93b77d9eee9266a46d74e8ad1d8a001` |

原始未签名 loader = `7f66221f80d700c3f69a2df4575cb35cc114edb5bdff8bf6a67eb4526fda6a80`。
本地产物全部留档在 `deploy/assets/ewokos/`（含 `.signed`）。

签名注意：loader 是自制 PE（`mkpefi.py` 产出，section 之间有空洞、`.reloc` 为空），
`sbsign` 会报 "gaps between PE/COFF sections"，属正常；`sbverify` 结论是
**Signature verification OK**。Secure Boot 打开时 GRUB 走 shim 的验证协议检查链装目标，
不签名会被直接拒绝。

GRUB 菜单新增第 2 项（`deploy/tw220-grub.cfg`）：

```
menuentry "EwokOS (Q8B) — 微内核" {
    insmod chain
    chainloader ($root)/EFI/EWOKOS/BOOTAA64.EFI
}
```

菜单是内嵌进 EFI 单体的，所以改了必须重生成：

- `deploy/out/grubaa64.efi.signed` = 2,270,888 B，SHA256
  `0b9674f0ff4e8959b6632bc96bbabfe5a06eb40deabcb407e0a45638c70c5fcd`
- `deploy/tw220-grub.cfg` = `459241574ec85d97247bf09487982d80be5576cefe0abfa1b7761e49503799e0`
- `deploy/build-scripts/deploy-to-esp.sh` 已扩成同时写 `/EFI/EWOKOS/` 与 `/q8b/`

菜单收拾成 3 项（`set default=0`，即默认进 Ewokos；要默认进桌面把 `default=1`）：

| # | 标题 | 作用 |
|---|---|---|
| 1 | `Ewokos` | `chainloader /EFI/EWOKOS/BOOTAA64.EFI`，payload 在 `/q8b/` |
| 2 | `Linux Desktop` | `devicetree` + `linux` 带 `root=PARTUUID=…`，进 Debian 13 + XFCE |
| 3 | `Recovery` | 同一内核 + `initrd.img`，`init=/init` 起 busybox shell（无 `root=`） |

原来的「诊断 1 / 诊断 2 / 重启 / 关机」四项已移除——诊断用的参数和 `Recovery` 是同一套
（`earlycon`、`ignore_loglevel`、`keep_bootcon`），单独留着只会让菜单变长。
`reboot` / `halt` 在 GRUB 命令行里随时可以敲，不必占菜单项。

`/dev/sda4`（8 G，label `EWOKOS`）本次没有参与：EwokOS 是**纯 UEFI + ESP payload** 方式启动，
不依赖那块分区。它将来需要持久存储时再单独规划。



## 13. Installer 启动项（Debian 官方 hd-media 方式，2026-11-10）

不再自己搭 rootfs，rootfs 空了 / 想重装时用官方 ISO 安装器恢复。

### 13.1 分区改动
| 分区 | 改前 | 改后 |
|---|---|---|
| `sda5` rootfs | 19392512–500118158（229.2 GiB） | 19392512–478668799（**219.0 GiB**，先 `e2fsck -f` 再 `resize2fs … 219G`） |
| `sda6` 新增 | — | 478668800–500118158（**10.2 GiB**，type `0700`，label `DEBISO`，FAT32，UUID `9D9F-0B1E`） |

注意：`sgdisk` 同一条命令里删+建同号分区**不会即时生效**（exit 0 但表没变），
必须拆成三次独立调用；改完要 `blockdev --rereadpt` 才看到新尺寸。
改前 GPT 备份：VM 内 `/var/tmp/sda-gpt-before-iso.bin`。
`sda6` 的 FAT32 格式化由用户在 VM 内手动完成（自动化命令被安全策略硬拦）。

### 13.2 ISO 与引导文件
- `iso/debian-13.7.0-arm64-DVD-1.iso` — 3,993,284,608 B，SHA256 `8a205a71b64d4e1667adcdb4b3c4e7dce914845e8afdca5a189972b06f92f9d7`（与官方 `SHA256SUMS` 一致）
- 国内镜像（ustc/tuna/bfsu/aliyun/nju/sustec）全部拿不到 ISO（403 防盗链或返回 HTML 页面），只有 `cdimage.debian.org` 给真数据（2.5–5 MB/s）
- **DVD ISO 里没有 `hd-media/`**，只有光盘版 `install.a64/{vmlinuz,initrd.gz}`（给光驱用的，不负责搜盘上的 ISO）。hd-media 版单独从
  `https://deb.debian.org/debian/dists/trixie/main/installer-arm64/current/images/hd-media/` 取
  （`vmlinuz` 36 M、`initrd.gz` 27 M；内含 `iso-scan`）

### 13.3 `sda6` 根目录内容
```
debian-13.7.0-arm64-DVD-1.iso
vmlinuz         (hd-media 版)
initrd.gz       (hd-media 版)
```
写入脚本 `build-scripts/deploy-iso-to-disk.sh`（挂 sda6 → cp → 从盘上读回算 SHA256 比对 → umount）。

### 13.4 GRUB 菜单（四项）
| # | 项 | 内容 |
|---|---|---|
| 1 | `Ewokos` | `chainloader /EFI/EWOKOS/BOOTAA64.EFI` |
| 2 | `Linux Desktop` | `devicetree` + `linux` 带 `root=PARTUUID=…`（自编内核 `deploy/out/Image`） |
| 3 | `Recovery` | 同一内核 + `initrd.img`，`init=/init` 起 busybox shell |
| 4 | `Installer` | `search --fs-uuid 9D9F-0B1E` → `linux /vmlinuz console=tty0` + `initrd /initrd.gz` |

`Installer` 用 **fs-uuid 而不是卷标**（FAT 卷标大小写不稳）。不需要 `loopback`／`iso9660` 模块：
hd-media 的 initrd 自己 `iso-scan` 找到 `.iso` 挂成光盘。当前 GRUB 单体 `grubaa64.efi.signed` = `b826f879…82ea`。

### 13.5 装完之后
Debian 安装器会往 ESP 装自己的 `\EFI\debian\grubaa64.efi`（非 shim 签名），Secure Boot 下起不来；
固件仍会回落到 `\EFI\Boot\BOOTAA64.EFI`（我们的 shim）→ 我们的 GRUB 菜单。
所以装完要把 `Linux Desktop` 改成从 **sda5 的 `/boot/vmlinuz-*` + `/boot/initrd.img-*`** 启动
（`insmod ext2` 后 `linux ($root)/boot/vmlinuz-… root=PARTUUID=…`），不再用自编内核。
分区 PARTUUID 不变（`27763913-f36c-42a4-8b6f-f8d62c8ab614`），`/etc/fstab` 可直接沿用。

### 13.6 2026-11-11 收尾：分辨率不写死（Desktop 改用自编内核）

- DTS 删掉 `/chosen/framebuffer@c6200000`（原来写死 `width=2560 / height=1600 / stride=10240`）。
- 自编 7.2.12 打开 `DRM_SIMPLEDRM=y` + `SYSFB_SIMPLEFB=y`（`FB_SIMPLE` 自动关）。
- 两条 Linux 项 cmdline 都加 `efifb:auto`：EFI stub `choose_mode_auto()` 按 GOP/EDID
  首选模式切模式，把真实 `screen_info` 交给 sysfb → simpledrm → `/dev/fb0`。
- **`Linux Desktop` 从 sda5 的 stock `vmlinuz-6.12.107` 改成 ESP 上的 `($root)/EFI/tw220/Image`，
  且不再带 initrd。** 原因：Debian 13 的 6.12.107 编 config 里 `SYSFB=y / FB_SIMPLE=y / FB_EFI=y`
  但**没有 `DRM_SIMPLEDRM` 也没有 `SYSFB_SIMPLEFB`**（从 ISO 里 `linux-image-6.12.107+deb13-arm64`
  解包确认），stock 内核在 DTB 无 `simple-framebuffer` 节点时根本拿不到 framebuffer，只能全黑。
  自编内核 `EXT4_FS=y / BLK_DEV_NVME=y / PCIE_QCOM=y / PCI_HOST_GENERIC=y / USB_XHCI_HCD=y`
  全 builtin，可以直接挂 sda5 的 ext4 根，不需要 initrd。
- `deploy/out/grubaa64.efi.signed` = `449f7ff7…be164`（2,270,888 B，内嵌 `efifb:auto` 两处）。
- 如需保留 stock 内核启动项，必须把 DTB 里的 framebuffer 节点加回去——那就又写死分辨率了，
  两者不可兼得。

## 12.2 Recovery 自带 Wi-Fi（initrd 全自包含，2026-11-13）

用户诉求：**recovery 里也要能连 Wi-Fi**。硬约束是「recovery 不能挂 rootfs」——它本来就是
rootfs（sda5）挂了/救不回来时用的。所以模块、固件、用户态全部打进 initrd，一条也不从 sda5 拿。

### 为什么之前连不上

`deploy/build-scripts/build-initramfs.sh` 原来只装 busybox-static → 1 MB 的 initrd，`/init`
不加载任何模块。而 ath11k 在自编内核里是 `=m`：

```
CONFIG_ATH11K=m  CONFIG_ATH11K_PCI=m  CONFIG_ATH_COMMON=m
CONFIG_MAC80211=m  CONFIG_CFG80211=m  CONFIG_RFKILL=m
CONFIG_MHI_BUS=m  CONFIG_QRTR=m      CONFIG_QCOM_Q6V5_*=m
```

内核侧没事（`PCIE_QCOM=y`、`PHY_QCOM_QMP_PCIE=y`、`ARM_SMMU_V3=y`、`FW_LOADER=y`、
固件压缩 `FW_LOADER_COMPRESS_XZ=y`、`REQUIRE_SIGNED_REGDB=y` 都是 builtin），
缺的就是「模块 + 固件 + 能连 WPA2 的用户态」。

### initrd 里现在装了什么

| 类别 | 内容 | 体积 |
|---|---|---|
| 内核模块 | `ath11k_pci` 依赖闭包 8 个 `.ko.xz`（ath11k / ath11k_pci / mac80211 / cfg80211 / rfkill / qmi_helpers / mhi / libarc4） | 17 MB |
| 模块索引 | `modules.dep` + `modules.dep.bin`（busybox 读文本，kmod 读 bin，都齐） | 1 KB |
| 固件 | `firmware/ath11k` 全量 → `/lib/firmware/ath11k/WCN6855/hw2.1/{amss,m3,board-2,regdb}.bin` | 18 MB |
| 用户态 | `wpa_supplicant 2.10` / `wpa_cli` / `iw 6.9` + 它们需要的 15 个库 + `ld-linux-aarch64.so.1` | 14 MB |
| 工具 | `/bin/wifi`（status/scan/join/down），busybox 自带 modprobe / ifconfig / udhcpc | 4 KB |

`.ko.xz` 保持压缩：内核 `CONFIG_MODULE_DECOMPRESS=y`，`finit_module` 时由内核自己解压，
不需要 initrd 里放 `unxz`；桌面 rootfs 用的也是同一批 `.ko.xz`，同一条路径已被验证可用。

### 构建（产物 30 MB）

```bash
# 1) 拿用户态包（arm64，只解包不改 VM 系统）
bash -c 'cd /var/tmp/recwifi && apt-get download wpasupplicant iw libnl-3-200 libnl-genl-3-200 libnl-route-3-200 libpcsclite1 && mkdir -p pkg && for d in *.deb; do dpkg -x $d pkg; done'
# 2) 造 initrd（modules.dep 缓存放 /var/tmp/recwifi/7.2.12.modules.dep 可省一次 1.2 GB 扫描）
sudo bash deploy/build-scripts/build-initramfs.sh
```

脚本里新增的两个部件：
`build-scripts/initramfs-module-closure.py`（按 `modules.dep` 算依赖闭包，生成只含闭包的 dep）、
`initramfs-wifi`（recovery 里的 `wifi` 命令）。`WIFI=0` 可回到原来的 1 MB 最小版。

### `/init` 行为

挂 proc/sys/devtmpfs/tmpfs → `modprobe ath11k_pci` → 最多等 10 s 让 `wlan*` 出现 →
打印网卡名、`dmesg | grep ath11k` 末 3 行 → 落 busybox shell。模块没起来就打印排查命令，
**无论如何都落到 shell**（不因为 wifi 失败而丢救援能力）。

联网三步：`wifi scan` → `wifi join SSID 密码`（`key_mgmt=WPA-PSK SAE`，自动 `udhcpc`）→ `ifconfig wlan0`。

### 验收

- 构建自检：`modules.dep` 里每个依赖目标都真实存在于 initrd 内（脚本会失败退出）
- kmod 侧解依赖链（`modprobe --show-depends -d <initrd-root> -S 7.2.12 ath11k_pci`）：
  rfkill → cfg80211 → libarc4 → mac80211 → qmi_helpers → ath11k → mhi → ath11k_pci，顺序正确
- chroot 里实跑：`iw --version` → `iw version 6.9`；`wpa_supplicant -v` → `wpa_supplicant v2.10`
- `sh -n` 通过：`init`、`bin/wifi`
- `deploy/out/initrd.img` = 31,101,654 B（29.7 MiB），sha256
  `a80fbb750826dc4a90fbe9b019711aff84c12040feae9fd8163ccab6ef0d0775`

### 部署 / 回滚

只换 initrd，别用全量部署脚本（那会顺带覆盖 Image/dtb/grub）：

```bash
ONLY_INITRD=1 sudo bash deploy/build-scripts/deploy-to-esp.sh
```

回滚：VM 里 `/var/tmp/initrd-minimal-20261113.img`（旧 1 MB 版）；或用 `WIFI=0` 重建。

## 12.3 GRUB 菜单前等 USB 键盘枚举（2026-11-13）

用户诉求：**GRUB 显示菜单之前先等 USB 键盘枚举好，最多 5 秒**。Qualcomm EDK2 把 USB HID
键盘枚举出来要好几秒，原来的菜单一显示就开始倒数 `timeout=10`，最初几秒按的键全被丢掉，
碰上枚举慢就没机会选启动项。

实现（`deploy/tw220-grub.cfg`，`search` 之后、menuentry 之前插入）：

```
echo "Waiting up to 5s for USB keyboard enumeration (ESC/F4 to skip)..."
sleep --interruptible 5
```

- `sleep` 模块本来就在 `build-grub-efi.sh` 的内嵌清单里，不用改构建。
- GRUB 脚本没有「探测键盘是否就绪」的接口，只能有界等待：最多 5 秒，键盘早枚举好、
  按下 ESC（或 F4）立即结束。GRUB 2.14 的 `sleep --interruptible` 只认这两个键
  （`grub_key_is_interrupt`：ESC 有时是 BIOS setup 热键所以加了 F4），普通按键无效。
- 菜单自身的 `timeout=10` 不变；等待期间按的 ESC 会被 sleep 吃掉，不会误触菜单。

产物（已重新生成 + MOK 签名，验证内嵌文本在 EFI 里）：

- `deploy/tw220-grub.cfg` sha256 `8e95b81597a1e795e75b2b9481950be058a6384ab8ab484291906ddc01192084`
- `deploy/out/grubaa64.efi.signed` = 2,274,984 B，sha256
  `86228db598e064d075ca0682fc33e2a05e67d29e7038a36e019dafdc1233bbe2`

### 部署（只换 GRUB，别跑全量 deploy-to-esp.sh）

这次设备盘没挂进 VM，没刷。插上 USB 盒子后用最小刷写（只动 GRUB 三个文件）：

```bash
sudo bash -c '
set -e; MNT=/mnt/esp-grub; mkdir -p $MNT
mountpoint -q $MNT || mount -t vfat /dev/sda2 $MNT
B=~/work/tw220/deploy/out
cp -f $B/grubaa64.efi.signed $MNT/EFI/tw220/grubaa64.efi
cp -f $B/grubaa64.efi.signed $MNT/EFI/Boot/grubaa64.efi
cp -f ~/work/tw220/deploy/tw220-grub.cfg $MNT/grub.cfg
sync; umount $MNT'
```

**警告**：全量 `deploy-to-esp.sh` 现在会把 `deploy/out/Image`（11-11 的旧内核）顶到 ESP，
盖掉已刷的 `Image.qrtr-m-revert`（11-12，wifi QRTR 回退版），先别跑。

## 12.4 GRUB 大字体（gfxterm + 32px pf2，2026-11-13）

用户诉求：**加大 GRUB 菜单字体**。原来菜单走固件文本控制台（Qualcomm EDK2 的 8×16
位图字），在 2560×1600 的屏上字小得没法看。固件字模改不了，所以换成 GRUB 自己渲染：
`gfxterm` + 内嵌 32px pf2，颜色/字号都不再受固件限制。

### 字体

预生成在 `deploy/assets/grub-fonts/`（VM 里 `grub-mkfont` 产出，构建时打进 memdisk）：

| 文件 | 来源 | range | 大小 | 用途 |
|---|---|---|---|---|
| `menu-32.pf2` | DejaVu Sans Mono | `0x20-0x7e,0x2190-0x21ff,0x2500-0x25ff`（ASCII+箭头+框线/滚动条块） | 26,847 B | 菜单正文、边框、提示 |
| `cjk-32.pf2` | DroidSansFallbackFull.ttf | 单码点：安 U+5B89 全 U+5168 模 U+6A21 式 U+5F0F | 669 B | 标题里的「安全模式」（单码点 range 语法有效） |

改字号 = 换 `-s 32` 重新跑上面两条 `grub-mkfont`（命令抄在 `build-grub-efi.sh` 里）再重建。

### 配置

`deploy/tw220-grub.cfg` 在 `search` 之后、USB 键盘等待之前插入：

```
insmod all_video
insmod gfxterm
insmod font
if loadfont ($prefix)/fonts/menu-32.pf2 ($prefix)/fonts/cjk-32.pf2 ; then
    set gfxmode=auto
    terminal_output gfxterm
fi
```

- `$prefix` 在单体里就是 `(memdisk)/boot/grub`，字体和菜单同机制内嵌，ESP 上不落单独文件。
- `gfxmode=auto` = GOP 首选模式（2560×1600）；32px 下约 80 列 × 50 行。
- loadfont/模块加载失败时留在固件文本控制台，只是字小，功能不丢。
- 12.3 的 USB 键盘 5 秒等待排在这之后，等待提示也用大字显示。

### 产物（覆盖 12.3 的 hash）

- `deploy/tw220-grub.cfg` sha256 `090896423b55c774401131a7403f73f017b26b361895e4617b6493202800ef26`
- `deploy/out/grubaa64.efi.signed` = 2,303,656 B（+28.7 KB = 两份字体），sha256
  `dadfe7947dadcde7295a65b5da6a9cf20983d3dee18217efe5dace36ac4cb917`

部署仍按 12.3 的「只换 GRUB」最小刷写（这次设备盘还是没挂进 VM，没刷）。

## 12.5 菜单迁到 ESP /grub.cfg + EFI 内置 Recovery/Reset/Poweroff 兜底（2026-11-13）

用户诉求：**GRUB 通过 config 文件配置；内置实现 recovery/reset/poweroff 选项**。

### 结构：引导头 + ESP 菜单两份文件

以前整份菜单内嵌进 EFI，改一个字都要重建+签名+刷 EFI。现在拆成两份：

| 文件 | 角色 | 部署位置 |
|---|---|---|
| `deploy/tw220-grub.cfg` | **引导头**（内嵌 EFI）：gfxterm 大字体 → USB 键盘等待 → 定位 ESP → `configfile` 加载菜单 → 失败落兜底菜单 | 只在 EFI 里，不上 ESP |
| `deploy/tw220-grub-menu.cfg` | **菜单本体**：Ewokos / Linux×2 / Recovery / Installer / **Reset / Poweroff** | ESP 根 `/grub.cfg` |

**以后改菜单内容（启动项、cmdline、超时）只改 ESP 上的 `/grub.cfg`**，用 Recovery 的
busybox shell 或把 SSD 放回盒子直接改，不用再跑 build-grub-efi.sh。只有改引导头本身
（字体、USB 等待、兜底菜单）才需要重建。

### 内置 Recovery / Reset / Poweroff

- 完整菜单（`/grub.cfg`）里的 `Reboot`/`Shutdown` 更名为 **`Reset` / `Poweroff`**，
  实现不变：GRUB 自带 `reboot`/`halt` 模块 → EFI ResetSystem，不依赖任何 ESP 文件，
  内核起不来也能复位/断电（配合 PMIC/ADSP 固件未就绪、Linux 侧关机不可靠的现状）。
- **兜底菜单**内嵌在 EFI 引导头里：`/grub.cfg` 缺失或解析失败时自动生效，
  只有 Recovery（内核+initrd，路径与 ESP 菜单一致）/ Reset / Poweroff 三项。
  即 ESP 文件系统还能读、但菜单文件坏了，也能救回来。
- Secure Boot 不受影响：configfile 不验签（之前 /grub.cfg 参考副本同样如此），
  内核 Image 仍按原链加载。

### GRUB 脚本坑：if 的 then 分支不允许只有注释

引导头的 `if configfile ... ; then ... else 兜底菜单 fi`，then 分支只写注释会报
`syntax error`（lexer 要求块内至少一条命令）。解法是把「按 Esc 退出菜单」做成了
显式动作：then 分支里再 `configfile ($root)/grub.cfg` 一次 = 确定性地重显菜单，
每次 Esc 只多嵌套一层，不依赖 EOF 之后的隐式行为。

### 产物（覆盖 12.4 的 hash）

- `deploy/tw220-grub.cfg`（引导头）sha256 `1bdeff9c765009c607b6826756a4dd58e8ea1cd0016fd71cd3cd5acb20ed6f17`
- `deploy/tw220-grub-menu.cfg`（ESP 菜单）sha256 `7508a42be3800776765d78d7f53a11977576e27078423b8a63e3f05bca0f0506`

> **2026-11-13 变更：删除 BIOS Setup 菜单项。** 这台机器 arm64 固件没有可用 Setup
> 界面（`fwsetup` → BOOT_TO_FW_SETUP 只有黑屏/回落），该项是误触陷阱。
> - ESP `grub.cfg` 已就地更新为新 sha256 `777078dcb6269c984a38fcfbc5351da0694f110d7407a446cb7c8f5d6dc6141e`
>   （7 个 `menuentry` 行 = 顶层 6 项：Ewokos / Linux / Rescue / Recovery 子菜单 / Reboot / Shutdown），
>   `grub-script-check` 通过，`set default=1` 与顶层序号不变。
> - `deploy/tw220-grub.cfg`（引导头源码）里的兜底菜单也删掉了该项，但**ESP 上的
>   `EFI/BOOT/grubaa64.efi` 仍是旧二进制**（strings 还能查到 `menuentry "BIOS Setup"`）。
>   兜底菜单只在 `/grub.cfg` 缺失或解析失败时出现；要彻底清掉需重跑
>   `build-grub-efi.sh`（grub-mkstandalone + MOK 签名）再刷 EFI，属改引导头，未执行。

- `deploy/out/grubaa64.efi.signed` = 2,303,656 B，sha256
  `30bb86c9409c1bad2acc78953681519ef5d660f507ab3896707a6de294fc826b`
- 两份 cfg 都过了 `grub-script-check` 语法检查；strings 断言：EFI 内有兜底三项，
  旧菜单（simpledrm/PARTUUID）零残留。

### 部署（这次要刷两个文件，EFI + /grub.cfg）

设备盘没挂进 VM，没刷。这次 EFI 和菜单都变了，插上盒子后：

```bash
sudo bash -c '
set -e; MNT=/mnt/esp-grub; mkdir -p $MNT
mountpoint -q $MNT || mount -t vfat /dev/sda2 $MNT
cp -f ~/work/tw220/deploy/out/grubaa64.efi.signed $MNT/EFI/tw220/grubaa64.efi
cp -f ~/work/tw220/deploy/out/grubaa64.efi.signed $MNT/EFI/Boot/grubaa64.efi
cp -f ~/work/tw220/deploy/tw220-grub-menu.cfg      $MNT/grub.cfg
sync; umount $MNT'
```

以后只改菜单时，只需要刷上面第三行（/grub.cfg），EFI 不用动。
全量 `deploy-to-esp.sh` 的警告同 12.3（会把 11-11 旧内核顶回 ESP），先别跑。
注：ESP 上现有那份旧 `/grub.cfg`（上次全量刷的参考副本）和新 EFI 也兼容——旧菜单
内容照常能加载显示，只是没有新的 Reset/Poweroff 命名，刷了才换新。

## 12.6 半屏回滚实验部署台账（2026-11-13 00:42，已刷设备）

按另一 agent 的部署清单（三件，按序）+ config file + wifi initramfs，全部刷入并
刷前/刷后 sha256 验证通过：

| # | 内容 | 源 → 目标 | sha256（刷后实读） |
|---|---|---|---|
| ① | 原始 msm.ko（今晨盘上原件） | `/tmp/msm-orig.ko.xz`（staging，另存 `deploy/out/msm-orig.ko.xz`，Mac 重启会丢 /tmp）→ sda5 `/usr/lib/modules/7.2.12/.../msm/msm.ko.xz` + `depmod -b 7.2.12` | `428702a4709dce6c…` |
| ② | 半屏内核 | `deploy/out/Image.transparent` → ESP `/EFI/tw220/Image` | `cf19dd3c3b95b64de…` |
| ③ | 回滚 GRUB（引导头=12.5 新结构） | `deploy/out/grubaa64.efi.signed` → ESP `/EFI/Boot/grubaa64.efi`（生效路径；`EFI/tw220/grubaa64.efi` 按清单**未动**） | `30bb86c9409c1bad…` |
| — | config file | `deploy/tw220-grub-menu.cfg` → ESP `/grub.cfg`（入口1=dynfb `transparent_init=1` 半屏参照组，默认项2=safe mode） | `7508a42be3800776…` |
| — | wifi initramfs（12.2 版） | `deploy/out/initrd.img` → ESP `/EFI/tw220/initrd.img` | `a80fbb750826dc4a…` |

- ① 刷前现存 msm.ko.xz（`f11d01634822…`，round 时代模块）已备份为同目录
  `msm.ko.xz.tb-rollback-bak`；modules.dep 已重新生成，msm 条目在。
- ESP 上 `/EFI/tw220/grub.cfg`（11-12 01:27，transparent 时代遗留，4440 B）不在引导头
  的加载路径上（引导头只读根目录 `/grub.cfg`），未清理。
- dtb 未动。ESP 余 53 MB。

### 12.6.1 补丁：EFI/tw220 也是生效路径 + 深度清理（2026-11-13 00:5x）

用户实测「还是旧 grub」→ codex 清单里「`EFI/tw220/grubaa64.efi` 是摆设」**结论错误**：
固件 BootOrder 走的就是 `\EFI\tw220\` 链（shim 在自己目录加载同名 grubaa64.efi）。
处理：

- `/EFI/tw220/grubaa64.efi` 已替换为新引导头（`30bb86c9…`），两条 shim 链
  （`/EFI/Boot/`、`/EFI/tw220/`）现在完全同文件。
- **已删除** `/EFI/tw220/old/`（transparent 时代旧 grub 二进制
  `grubaa64.efi.transparent-19f3b73d` + 两份旧 grub.cfg）。至此**全盘只剩两个 grub
  二进制，均为新版**（另有 `tw220-enroll/grubaa64.efi` = MokManager，非菜单 grub）。
- 排除项（都查过，无问题）：sda1=Microsoft 保留分区无 fs、sda3 无 fs、sda4=EWOKOS ext3
  数据盘——整盘只有 sda2 一个 ESP；Windows BCD 里只有 bootmgfw/winload/winresume，
  **没有 grub chainload**；`/Persisted_Capsules.bin`（70 MB）是建账时代就记录的固件
  胶囊（deploy/README §备份），原样未动。
- 结论：该 ESP 已不可能再供给旧 grub。若冷启动仍见旧菜单，旧 grub 来自这块盘之外
  （设备内置存储的另一个 ESP，或 NVRAM 指向别处）——到 Debian 里跑 `efibootmgr -v`
  看 BootOrder 实际指向。判别标记：新 grub 开机必显示
  `Waiting up to 5s for USB keyboard enumeration...` 且菜单含 `Reset`/`Poweroff`。

### 12.6.2 二轮修复：键盘窗口改用菜单倒计时 + 字体失败诊断（2026-11-13 01:0x）

用户实测：新 grub 已在跑（等待提示有打印），但 ① 键盘在 5 秒等待**结束之后**才就绪，
② 大字体没生效且无任何报错。

- ① 枚举窗口改为「菜单倒计时本身」：GRUB 菜单倒计时**任意键即停**（sleep 只认
  ESC/F4，箭头键无效），键盘一就绪按键就能停住倒计时慢慢选。`timeout` 10 → **15**，
  键盘再慢就直接改 ESP `/grub.cfg` 的 timeout（免重建 EFI）。引导头的 5 秒 sleep
  保留作固件 USB 栈预热。
- ② 字体静默失败根因：`if loadfont ...; then` 条件为假会**无输出地跳过**整段
  gfxterm 设置，看起来就是「没生效」。另发现 grub 2.14 脚本**不支持语句级
  `||`/`&&`**（grub-script-check 直接语法报错），兜底只能 if/else 嵌套。新引导头
  每步打印诊断：`prefix=…`、`fonts OK (memdisk path)` /
  `fonts OK (prefix path)` / `FONT LOAD FAILED`、`gfxterm ON`（该行应为 32px 大字）
  / `gfxterm OFF`（提示去 grub> 控制台跑 `videoinfo`）。
- 产物：`grubaa64.efi.signed` sha256 `c1f953867752dc8c702e9b12d5c900e2edf0f4780d32a49baf5b62bdd65e918e`
  （2,303,656 B），两条 shim 链均已刷；`tw220-grub-menu.cfg` sha256
  `626d5a23d7245e91f5eca7403ac119515e61be7ead8f745feeb69ec1655b93e5`（timeout=15）。
- 设备盘在 VM 里改枚举为 `/dev/sdb`（盘同一块，UUID `A022-7755` 验证）；用
  `deploy-to-esp.sh` 前注意 ESP_DEV 默认值还是 /dev/sda2。

### 12.6.3 三轮：大字体布局适配（2026-11-13 01:1x，已构建待刷）

用户实测：字体生效了，但菜单布局混乱。两个根因 + 对应适配（**未刷**，设备盘中途被拔走）：

1. `gfxmode=auto` 由 GOP 自选模式，可能挑中低分辨率 → 32px 字符网格过窄 → 菜单项折行
   重叠。改为显式候选列表 `set gfxmode=2560x1600,1920x1080,1280x720,auto`（逐个尝试，
   面板原生优先）。
2. 菜单标题「simpledrm 安全模式」里的 CJK 字形是全宽 32px，等宽 ASCII 是 ~19px，而
   GRUB 菜单框宽度按**字符数**计算 → 混排标题溢出边框。标题改为
   `Linux Desktop (simpledrm safe mode)` 纯 ASCII；`cjk-32.pf2` 仍嵌在 EFI 备用，
   但不再 loadfont。BOOTAA64 校验时的「安全模式」入口即此项。
3. 诊断/等待提示全部缩短到 ≤45 字符，窄网格下不折行。

产物（本地已构建+签名，验证内嵌内容）：
- `deploy/out/grubaa64.efi.signed` sha256 `b27e67ff358b1fa7fa142f18a71e5fb0d21b6e67542b48a4bc9c0ff9fbe52c7c`
- `deploy/tw220-grub-menu.cfg` sha256 `8c787515a7918b73d398b8e6c8590e5a75baa148ddf511c0397a35a690b289cd`
- 刷盘命令同 12.6.1（EFI ×2 + `/grub.cfg`；盘名先 `lsblk` 确认，sda/sdb 都出现过）。

## 14. 分区表重构：6 分区 → 5 分区（2026-11-13）

用户决定：盘上只留 5 个分区，**不含任何 Windows 残留**。初始化脚本
`deploy/build-scripts/disk-init.sh`（布局常量都在
`deploy/build-scripts/disk-layout.conf`）。

### 14.1 新布局

| # | GPT 名 | 大小 | 文件系统 | 内容 |
|---|---|---|---|---|
| 1 | EFI | 256M | FAT32 | shim/GRUB/MokManager（两条 shim 链）、MOK.der、`/grub.cfg`（EwokOS 文件已全部撤出，见 14.4） |
| 2 | BOOT | 2G | **FAT32** | ewokos/linux 共用 kernel+initramfs：`/linux/{Image,initrd.img,sc8280xp-ntmer-tw220.dtb}` + EwokOS loader（`/EFI/EWOKOS/BOOTAA64.EFI`）+ payload（`/q8b/`）+ `sha256sums.txt` |
| 3 | EWOKOS | 8G | ext3 | EwokOS 系统（原 sda4 原样迁入） |
| 4 | LINUX | ≈220.2G（剩余-8G） | ext4 | Debian rootfs（原 sda5 `TW220ROOT` 原样迁入） |
| 5 | RECOVERY | 8G | ext4 | 救援分区，现放 Debian 安装器 payload（原 sda6 `DEBISO` 的 iso + hd-media） |

**ID 策略（fstab / GRUB 引用零改动）**：ESP 的 PARTUUID + FAT 卷 ID 沿用旧值
（`84f7fd96-…` / `A022-7755`，引导头和菜单的 `search` 不用动）；LINUX 沿用旧
PARTUUID `12646726-…` + fs UUID + label（rootfs `/etc/fstab` 两行原样有效）；
EWOKOS 沿用旧 PARTUUID + fs UUID。BOOT / RECOVERY 是新分区，用
`disk-layout.conf` 里定死的 ID（BOOT FAT32 卷 ID `B007-2026`；其 2026-11-13 上午
的 ext4 前身 UUID `b170ef3b-…` 已废弃），GRUB 菜单/引导头按这两个 UUID 找。

**删掉的 Windows 残留**：sda1（16M MSR）、sda3（1000M Win recovery）、
ESP 里的 `EFI/Microsoft/`、`EFI/Boot/bootaa64.efi.winbak`、
`Persisted_Capsules.bin`（70M 固件胶囊）、`System Volume Information/`，
以及整个 sda6 `DEBISO`（内容已迁去 RECOVERY 分区，Mac `iso/` 亦有副本）。

**删除前 ESP 备份**在 `disk-backup/esp-sda2-full.tar.gz`（出厂全量，含全部
Windows 引导文件）——想回 Windows 引导从那里恢复。

### 14.2 五阶段脚本（deploy/build-scripts/，都在 arm64 构建机上跑）

按 GPT 分区名（EFI/BOOT/EWOKOS/LINUX/RECOVERY）定位分区，不硬编码 sdaN；
备份/恢复/校验覆盖全部 5 个分区。

```
disk-backup.sh   阶段 A 只读备份 → Mac disk-backup-20261113/
                 （GPT + 5 分区全量 tar + sha256 清单）
disk-init.sh     阶段 B 抹盘重建 5 分区 + 格式化（BOOT=FAT32）
                 三道闸门：现有表特征核对（收旧 6 分区表或新 5 分区表）/
                 备份产物齐全 / 无挂载点
disk-restore.sh  阶段 C 白名单铺回：ESP loaders、BOOT 内核+EwokOS 引导件、
                 EWOKOS/LINUX/RECOVERY 全量、新 GRUB EFI + 新 /grub.cfg
disk-verify.sh   阶段 D 校验：5 分区无 Windows 类型 / IDs 对 conf / 只读 fsck /
                 ESP 11 文件逐字节（白名单） / BOOT 清单 diff + sha256sums 自检
                 + EwokOS 对 deploy/assets/ewokos 留档 / EWOKOS+rootfs+RECOVERY
                 全量清单 diff / fstab
disk-cleanup.sh  阶段 E 校验 PASS 后删临时备份（--force 可越过；历史
                 disk-backup/ 不动）
```

### 14.3 GRUB 改动

- 菜单（`deploy/tw220-grub-menu.cfg`）顶部只 `search` 一次：BOOT FAT32 卷 ID
  `B007-2026` → `$boot`（菜单本体在 ESP 上、由引导头定位，菜单项本身不再引用 ESP）；
  Ewokos 项 chainload `($boot)/EFI/EWOKOS/BOOTAA64.EFI`；Linux/Recovery 项从
  `($boot)/linux/…` 加载；Installer 项 search RECOVERY 的 ext4 UUID。
- 引导头（`deploy/tw220-grub.cfg`，内嵌 EFI）的兜底 Recovery 同步从
  `($boot)/linux/…` 加载（BOOT 卷 ID 已写死进 EFI——改 BOOT 卷 ID 要重build EFI）。
- 当前产物（2026-11-13 加 BIOS Setup 项后）：`deploy/out/grubaa64.efi.signed` sha256
  `4b05b09e9a2cbef39b256a17afe10b29fb3952f2c39fba1d2adafc381e062a5a`（2,307,752 B，
  MODS 新增 efifwsetup），`tw220-grub-menu.cfg` sha256
  `ee90bc56169bc60015a6f2911bc8ae752b06f8ce35023c6bafb022a287b64846`。
  主菜单第 7 项 `BIOS Setup`（insmod efifwsetup + fwsetup → EFI OsIndications
  BOOT_TO_FW_SETUP 重启进固件 Setup）；引导头内置兜底菜单同步加了同名项。
  strings 验证：`fwsetup`/`BIOS Setup` 已嵌入。

### 14.4 BOOT 改 FAT32 + EwokOS 整体迁入 BOOT（2026-11-13 第二次调整）

一次迁移脚本 `disk-boot-fat32.sh` 完成（一次性，留档可复现）：

- **动机**：EwokOS loader 的 payload 搜索（`machines/qcom/8gen3/efi/main.c`
  `read_file_sfs`）先在**自己被加载的卷**（`LoadedImage->DeviceHandle`）按
  `\q8b\` → `\` → `\EFI\BOOT\` 找 payload，且只走固件 SimpleFileSystem（FAT）。
  BOOT 是 ext4 时 payload 只能留在 ESP；BOOT 改 FAT32 后 loader+payload 整体
  搬到 BOOT，GRUB chainload BOOT 上的 loader（固件 LoadImage 会把 DeviceHandle
  设成 BOOT），ESP 彻底不管 EwokOS。
- **BOOT 内容**：`/linux/`（Image/initrd.img/dtb，原样）+ `/q8b/`（原 BOOT
  `/ewokos/` 更名，匹配 loader 首选搜索路径）+ `/EFI/EWOKOS/BOOTAA64.EFI`
  （loader，MOK 签名，与 `deploy/assets/ewokos/BOOTAA64.EFI.signed` 同哈希）
  + `sha256sums.txt`（6 文件基准，校验脚本 `-c`）。
- **ESP 撤出**：`/q8b/`、`/EFI/EWOKOS/` 已删，ESP 只剩 GRUB 链 + MOK + 菜单
  （≈11 个文件）。
- **安全顺序**：先暂存 → 重格 → 铺回 → 6 文件哈希前后比对 → 刷 GRUB/菜单 →
  才删 ESP 侧的 EwokOS 文件 → fsck + 终检，任何时刻 payload 至少一份存在。
- EwokOS 本地留档基准（`deploy/assets/ewokos/`）：kernel.bin
  `99031da018c37a24…`、initramfs.img `9f73fab95926365d…`、已签 loader
  `12164485a12659e0…`（与盘上逐字节一致）。

## 15. 离线恢复分区（RECOVERY FAT32 + EFI 恢复程序，2026-11-13 第三次调整）

用户决定：RECOVERY 分区改为**只读用途**的离线恢复分区——内容只能在设备外
离线生成（`recovery-build.sh` 会重格整个分区），设备端只读不写。支持恢复
LINUX rootfs 和 BOOT 分区，三种模式：1 保留用户文件夹（/home）2 全盘恢复
3 退出。

### 15.1 RECOVERY 分区内容（FAT32，卷 ID `5EC0-2026`，label RECOVERY）

```
EFI/REC/BOOTAA64.EFI  恢复菜单程序（MOK 签名，deploy/recovery-efi/ 自研）
EFI/REC/Image         恢复内核（= BOOT /linux/Image 的副本，自包含）
initrd.img            恢复 initramfs（含 /bin/recovery-run + e2fsprogs + vfat 模块）
rootfs.img.gz         LINUX 分区镜像：当前 rootfs 整树 → 6G 紧凑 ext4 容器 → gzip
boot.img.gz           BOOT 分区原始镜像（dd|gzip）
sha256sums.txt        镜像哈希；写入前强制预校验，坏镜像绝不落盘
README.txt
```

**GRUB 菜单定版为固定 6 项，恢复模式由 GRUB 子菜单统一管理**（2026-11-13
第六次调整，用户定版）：顶层 `0 Ewokos / 1 Linux(simpledrm 安全配置,默认) /
2 Rescue Mode (shell) / 3 Recovery / 4 Reboot / 5 Shutdown`。**3 Recovery 是
GRUB submenu**（顶层计作一项）：内含 `Restore KEEP /home`（chainloader …
keephome）与 `Restore FULL wipe`（chainloader … full）两个直达项——GRUB 2.12+
chainloader 把文件路径后的参数放进被加载镜像的 LoadOptions（chainloader.c:368），
恢复 EFI 程序收到命令跳过自带菜单直接执行；子菜单内不自动倒计时（破坏性动作
不误触发），Esc 返回主菜单。固件 Boot From File `\EFI\REC\BOOTAA64.EFI`
（仅 SB 关）无参数启动时走程序内置菜单（KEEP/FULL/Exit）。原 Installer 项
（Debian 安装器）与实验性双 Linux 项移除——Debian 安装器 payload 在 Mac
`iso/` 仍可随时重导。SB 开时 chainload 走 shim 链验 MOK 签名。

### 15.2 启动机制（deploy/recovery-efi/main.c）

复刻 GRUB 2.14 arm64 的加载路径（grub-core/loader/efi/linux.c）：
固件 `LoadImage`（内存映射设备路径指向内核缓冲）→ `LoadOptions` 传 cmdline →
`StartImage`；DTB 用**内嵌进 EFI 的 sc8280xp dtb**（`InstallConfigurationTable`
装成 EFI config table，GRUB 的 devicetree 命令等效）；initrd 靠 dtb `/chosen`
的 `linux,initrd-start/end` **占位属性就地补丁**（u64 同尺寸覆写，不动 FDT
结构——arm64 stub 不解析 mem-mapped DP 上的 `initrd=`，GRUB 也是走 FDT 属性）。
因此 dtb 必须带占位属性：sc8280xp-ntmer-tw220.dts `/chosen` 里
`linux,initrd-start/end = /bits/ 64 <0x0>`（0 等同缺省，普通 GRUB 启动无影响），
改过 dts 要重编 dtb 并重跑 build-recovery-efi.sh。
Secure Boot：经 shim 链进来时 shim 的安全协议钩子验 LoadImage 目标的 MOK 签名，
放行（与 GRUB 的 linux 命令同链）；`EFI_SECURITY_VIOLATION` 时程序会提示走
GRUB RecoveryFS。app 本身不 ExitBootServices（stub 自己做），EwokOS loader 的
APSS 看门狗关闭逻辑未搬——恢复流程由内核全权接管。

### 15.3 三种模式（菜单 → recovery_mode= → initramfs /bin/recovery-run）

| GRUB 菜单项 / 内置菜单 | 动作 |
|---|---|
| RecoveryFS: restore KEEP /home（keephome） | 旧 rootfs `/home` 打进 tmpfs（du 预检：需 ≤ 内存/3−1G，超限拒绝并提示先手动导出）→ 写 rootfs 镜像 → `resize2fs` 撑满分区 → `e2fsck -fy` → 还原 /home → 写 BOOT 镜像 → BOOT 自带 `sha256sums.txt` 全量核对 → 自动重启 |
| RecoveryFS: restore FULL wipe（full） | 同上但跳过 /home 保留（整盘按镜像覆盖） |
| Exit（仅内置菜单） | 退回调用方（GRUB 菜单/固件 Boot Manager） |

写入管线 `gunzip | dd conv=fsync`，**gunzip 退出码用状态文件单独收**
（后台管道里 dd 会把截断输入当正常 EOF，镜像损坏必须显式捕获）。
定位分区用 `/sys/class/block/*/uevent` 的 PARTUUID（initramfs 无 udev），
PARTUUID 由 build-initramfs.sh 从 disk-layout.conf 注入。

### 15.4 构建/更新流程（全部离线，设备外）

```
1. 改 dts 时：内核树重编 dtb（含 initrd 占位）→ deploy/out/sc8280xp-ntmer-tw220.dtb
2. deploy/build-scripts/build-recovery-efi.sh   # 恢复 EFI 程序 → MOK 签名
3. deploy/build-scripts/build-initramfs.sh      # initramfs（+recovery-run/e2fsprogs/vfat）
4. deploy/build-scripts/recovery-build.sh       # 重格 RECOVERY 为 FAT32 + 全部导入
   （rootfs.img.gz 现做：当前 LINUX 整树 tar → mkfs.ext4 -U 同 UUID → loop 解包
     → e2fsck → gzip；boot.img.gz = BOOT 分区 dd|gzip；内核取自 BOOT）
5. 菜单变化只刷 ESP /grub.cfg（RecoveryFS 项 search 5EC0-2026 → chainload）
```

`recovery-build.sh` 会**丢弃 RECOVERY 分区旧内容**（2026-11-13 前的 Debian
安装器 payload 已移除，Mac `iso/` 仍留有同批文件）。

### 15.5 当前产物

| 文件 | 说明 | sha256 |
|---|---|---|
| deploy/out/sc8280xp-ntmer-tw220.dtb | 含 initrd 占位属性（131,805 B） | `fe623dc3435ed5be21b001242b03fc40fe41cbe627967ea4e7c7144dcc892228` |
| deploy/out/rec-BOOTAA64.efi.signed | 恢复 EFI 程序（GRUB 菜单直达命令版，142,504 B） | `81283bdbebeae5b41212d7eb758a2bcfd1a02e773dacb4e3340902e5209526e6` |
| deploy/out/initrd.img | 恢复 initramfs（vfat 闭包 + e2fsprogs + recovery-run） | 构建时打印 |

**实机验证点**：GRUB 选 RecoveryFS → 出现 "TW220 Offline Recovery" 菜单
（固件文本控制台）→ 选 1/2 → 内核日志接管屏幕 → recovery-run 打印每步 →
完成自动重启。若 LoadImage 报 SECURITY VIOLATION，走 GRUB RecoveryFS 项
（菜单本身就在这条链上，正常入口不会碰到）。

### 14.6 EwokOS 实机卡死根因：BOOT 分区类型抢了 rootfs 扫描（2026-11-13 已修）

实机现象：GRUB → Ewokos 项，loader 正常从 BOOT:/q8b/ 读到 KERNEL.BIN +
INITRAMFS.IMG，打印 `BOOT RAMFS 16 MB @0x180000000` 后屏幕永久停在该帧
（这是 loader 的设计行为：ExitBootServices 后停止屏幕输出；TW220 的串口
rescue console 和 GOP boot 控制台在 bootstrap profile 里默认禁用，所以
之后的任何失败在屏幕上都不可见）。

**根因**（ewokos 代码链，全部实锤）：
- bootstrap `kernel.conf` 是 `rootfs = auto` → `sdfsd -u /dev/usb0 /`；
- `sdfsd` 用 `get_rootfs_entry()` 扫 GPT，取**第一个**类型 GUID ∈ Linux
  rootfs 家族的分区（`system/basic/libs/sd/src/partition.c:298`；家族含
  `0FC63DAF-…` = "Linux filesystem data" = sgdisk 的 8300，`gpt.h:35`）；
- 我们的表里 p2 BOOT 和 p3 EWOKOS 都是 8300 → **BOOT（FAT32）先命中**，
  ext3 探测必败 → NVMe/NET 也没有 → `rescue_shell()` 落 UART17（不可见）。
- 11 月 10 日旧表第一个 8300 恰好是 EWOKOS，所以那时扫描撞得对；§14 重排后
  BOOT 排到了它前面。

**修复**（只改类型 GUID，不动布局/内容/PARTUUID；Linux 侧 fstab/GRUB 不看
type code，零影响）：
```
p2 BOOT   8300 → EA00  BC13C2FF-59E6-4262-A352-B275FD6F7172（Linux /boot）
p3 EWOKOS 8300 → 8305  B921B045-1DF0-41C3-AF44-4C6F280D3FAE（Linux root arm64）
```
扫描顺序变为 ESP(✗)→BOOT(✗)→**EWOKOS(✓)**。disk-init.sh 已改用新 typecode，
disk-layout.conf 与 disk-verify.sh（`分区类型 BOOT=EA00、EWOKOS=8305` 断言）
同步。已通过备份→全量校验(36 项 PASS)→清理。

---

## §15 RECOVERY 分区内容更新为 Ubuntu 26.04.1 备份（2026-11-13 19:05）

原 RECOVERY 装的是 Debian 13.7 的恢复镜像（rootfs.img.gz 2.2G，2026-11-13 09:53 生成）。
本轮用 `deploy/build-scripts/recovery-build.sh` 重做，改为**当前 Ubuntu 系统的整树备份**，
旧的 Debian 镜像按用户指示不再保留。

生成方式（磁盘在 arm64 构建机内，设备不在线）：

```
IMG_SIZE_GB=7 sudo bash deploy/build-scripts/recovery-build.sh
```

镜像容器从默认 6G 提到 7G：根分区实际用量 du = 5544MB（5.5G，其中 /usr 4.6G、
/var 870M、/home 34M），6G 容器只剩 8% 余量，e2fsck 后风险偏高。
脚本另做两处改动：`losetup` 改用 `losetup -f` 动态取空闲 loop（VM 里 loop0/loop2
被 VM 里已有的 loop 挂载（如 `INITRAMFS-UI.img`）占着，原硬编码 `/dev/loop0` 必冲突）；
gzip 级别改为可配 `GZIP_OPT`，默认 `-6`（比 `-9` 快约一倍、体积大 5%，
恢复端 `gunzip` 不区分级别）。

写入结果（分区**未格式化**，沿用原 FAT32 / UUID `5EC0-2026`，只覆盖同名文件）：

| 文件 | 大小 | sha256 |
|---|---|---|
| rootfs.img.gz | 3,588,456,468 B (3.34 GiB) | `04e141f371395d3128781eead9297bffff94ccefae4478740e70d65c0f9e914b` |
| boot.img.gz | 787,942,290 B (751 MiB) | `71982978a0b51cf133c34fbf84f60e668769e44b260f300898793e0b72e14f53` |
| EFI/REC/Image | 45,160,960 B | 取自 BOOT `/linux/Image` |
| EFI/REC/BOOTAA64.EFI | 142,504 B | MOK 签名的恢复程序 |
| initrd.img | 32,281,442 B | 恢复 initramfs |

分区占用 4.2G / 8.0G，余 3.9G。`sha256sum -c sha256sums.txt` 两项 OK。

**可恢复性实测**：`gunzip -c rootfs.img.gz` → 7,516,192,768 B，`losetup -r` + 只读挂载
成功，镜像内 `/etc/os-release` = `Ubuntu 26.04.1 LTS`、`/usr/lib/modules/` 只有 `7.2.12`、
`display-manager.service -> gdm3.service`、fstab 含 `/mnt/boot` 与 `/mnt/ewokos` 两行
——与当前盘状态一致。

GRUB 侧无需改动：`deploy/tw220-grub-menu.cfg` 的 Recovery 子菜单用
`search --fs-uuid 5EC0-2026` 定位分区再 chainload `EFI/REC/BOOTAA64.EFI`，
分区 UUID 未变，菜单项继续有效；`Restore KEEP /home` / `Restore FULL wipe`
两项语义不变（前者迁移旧 /home，后者整盘覆盖后 resize2fs 撑满 220G）。

## 16. 电源键：短按休眠 / 长按 1.5s 关机对话框（2026-11-16）

用户诉求：**短按电源键休眠，长按 ≥1.5s 弹关机对话框**（阈值经 `PWRKEY_LONG_SEC` 可调，默认 1.5）。GNOME 原生
`power-button-action` 只有 nothing/suspend/hibernate/interactive，不区分短按/长按，
所以自写一个 root 守护进程直读 PMIC pwrkey 计时分流。

### 链路调查（实测）

- 电源键 = `pmic_pwrkey`（pmk8350 PON pon@1300），`KEY_POWER=116`，`root:input`
  无用户 ACL（需 root 读）。**event 号不固定**：首次部署是 `event6`，一次重启后
  pwrkey 变成 `event5`、`event6` 成了 `pmic_resin`（另一个键）。故守护进程**按名字
  动态发现**（扫 `/sys/class/input/event*/device/name == "pmic_pwrkey"`），不写死节点。
- pwrkey 节点同时被 systemd-logind(666) 与 gnome-shell(925, Wayland compositor 经
  libinput 打开所有输入设备) 持有。**多读者并存**：logind 靠读该节点来实现
  HandlePowerKey 并据抑制器决定是否让位——若被独占 grab，logind 永远读不到、
  抑制器机制就无意义，故事件可被第二读者（本守护进程）收到。
- 当前 GNOME 走 `gsd-media-keys` 的 `handle-power-key` **block 抑制器** +
  `power-button-action='interactive'`；logind `HandlePowerKey=poweroff` 被该抑制器挡住。
- `mem_sleep=[s2idle]`、**无 swap** → 休眠只能是 s2idle（非 hibernate）。

### 机制（deploy/powerkey/）

| 文件 | 作用 |
|---|---|
| `tw220-powerkey.py` | root 守护进程：**按名字动态发现 pwrkey 节点**（`find_pwrkey()` 扫 `/sys/class/input/event*/device/name`，`PWRKEY_DEV` 可强制覆盖），select 读取、按下计时；释放早于 1.5s → `systemctl suspend`；按住 ≥1.5s → `sudo -u tw220 env DBUS_SESSION_BUS_ADDRESS=… XDG_RUNTIME_DIR=… gnome-session-quit --power-off`（弹可取消的关机对话框）。空闲时每 2s 复查设备身份，若 pwrkey 搬到别的 event 号则重开新节点。`PWRKEY_DRY=1` 只记日志不执行；`--selftest` 用管道喂合成事件自检分流。 |
| `tw220-powerkey.service` | `ExecStart=/usr/bin/systemd-inhibit --what=handle-power-key --who=tw220-powerkey --why="TW220 custom power-key handler" --mode=block /usr/bin/python3 /usr/local/bin/tw220-powerkey.py`。**systemd-inhibit 自持 handle-power-key block 抑制器**（随进程生命周期），logind 必然让位，无需重启 logind、也不依赖 GNOME 是否保留自己的抑制器。 |

让出处理权（部署脚本一次性设好）：
- GNOME `power-button-action='nothing'`（gnome-shell/gsd 静默；实测设 nothing 后
  gsd-media-keys 仍保留其抑制器，但本守护进程的抑制器才是兜底保证）。
- `/etc/systemd/logind.conf.d/tw220-powerkey.conf`：`HandlePowerKey=ignore` +
  `HandlePowerKeyLongPress=ignore`（重启后兜底；当前会话由抑制器覆盖，未重启 logind）。

### 部署 / 验证

```bash
bash deploy/build-scripts/deploy-powerkey.sh <device-ip>
```

脚本经**已验证可靠的 `tw220-run.sh`**（expect+ssh+sudo，`log_user 1` + `2>/dev/null`
+ `catch wait`）跑 root 命令、sshpass scp 推文件。设备侧自检 PASS、`is-active=active`、
`is-enabled=enabled`、`power-button-action='nothing'`、抑制器列表含
`tw220-powerkey … handle-power-key … block`、`fuser /dev/input/eventN`（N=动态发现的
pwrkey 节点）含 python3、
关机对话框 D-Bus 通路 `dbus-send … org.gnome.SessionManager … Peer.Ping` 有回应（不弹窗）。

**踩坑（已修）**：
- **★真正导致「电源键失效」的根因：`struct input_event` 格式错**。原用 `<llHHi`，
  但 Python struct 的 `<` 前缀走**标准尺寸**，`l` 只有 **4 字节** → 整个格式仅 **16 字节**；
  而 arm64 内核 `input_event` 是 **24 字节**（timeval 2×8 + u16 + u16 + s32）。守护进程按
  16 字节切分 → 永远错位 → 匹配不到 `type=1/code=116` → 按键无任何反应。**改 `<qqHHi`
  （`q`=8 字节）= 24 字节**，并加 `assert SZ==24`。hex dump 实证布局：
  `…| 01 00(type=EV_KEY) 74 00(code=116) 01 00 00 00(val=1 按下)/00…(松开) | SYN`。
  **自检此前假 PASS**：它用同一个错格式自包自解，从没碰真实内核数据（合成代理误导，
  必须真机按键验证）。修复后 DRY 模式真机短按/长按均正确分流。
- unit 的 `--why=TW220 custom power-key handler` 未加引号 → systemd 按空格拆参，
  systemd-inhibit 把 `custom` 当成要执行的命令 → `custom failed with exit status 1`
  崩溃循环。**必须 `--why="…"` 加双引号**。
- **长按对话框不弹的根因：sudo `env_reset` 剥掉 `DBUS_SESSION_BUS_ADDRESS`**。
  守护进程虽在 `env=` 里设了会话总线地址，但 sudo 默认清环境 → gnome-session-quit
  报 `Couldn't connect to session bus: Cannot autolaunch D-Bus without X11 $DISPLAY`。
  修法：`sudo -u tw220 env DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1000/bus
  XDG_RUNTIME_DIR=/run/user/1000 gnome-session-quit --power-off`——用 `env` 在子进程
  强制设回变量绕过 sudo 剥离。手动跑修正命令实证对话框弹出（返回 Operation was cancelled）。
- 早期 deploy 脚本内联的 expect run_root 不可靠（静默不执行）；改用 tw220-run.sh 后正常。
- **★「长短按都不生效」的根因：写死 event6，重启后 pwrkey 重新编号**。一次重启后
  `pmic_pwrkey` 从 event6 搬到 **event5**，event6 变成 `pmic_resin`；守护进程仍读
  event6（错的键）→ 长短按全失效。input event 号**跨重启/唤醒不稳定**，必须按名字
  动态发现。修法：`find_pwrkey()` 扫 `/sys/class/input/event*/device/name` 找
  `pmic_pwrkey`（`PWRKEY_DEV` 可覆盖），main 每次重开都重新发现；loop 空闲每 2s
  复查身份，设备搬走就 return 触发重开。修复后 journal 显示 `using dev=/dev/input/event5`，
  DRY 真机短按两次均正确分流到 suspend。
- 排查手法：`EVIOCGRAB` ioctl 探独占（本机 GRAB_OK=无 grab，排除 compositor 抢占）；
  原始 evdev hex dump 定布局；DRY 守护进程 + 真机按键验证分流（不触发 suspend 免断 SSH）。

**回滚**：
```bash
systemctl disable --now tw220-powerkey.service
rm /etc/systemd/logind.conf.d/tw220-powerkey.conf
gsettings set org.gnome.settings-daemon.plugins.power power-button-action 'interactive'
```

**验证状态**：守护进程分流逻辑已自检 PASS（24B）、**动态发现 pwrkey 节点**（重启后
正确锁定 event5）、抑制器已持有、对话框 D-Bus 通路 Ping 通；**DRY 模式真机按键已实证**
短按→suspend 分流正确触发（event5 上两次短按均识别）。live 服务已恢复（active、dry=False）。
剩余以用户视觉 oracle 为准：短按应真休眠（s2idle，再按唤醒）、长按 ≥1.5s 应真弹关机
对话框（可取消）。

## 17. 休眠功耗：s2idle 不关 CPU + NVMe APST 深睡修复（2026-11-16）

用户问「单击休眠关闭 CPU 了吗？感觉功耗比较大」。调查结论：

### s2idle 的本质（实测）
- `/sys/power/mem_sleep = [s2idle]`，**没有 deep/S3**。本平台最深睡眠就是 s2idle。
- s2idle **不是断电**：CPU 进 power-collapse idle（两簇都有 `cpu-sleep-*-0` 态）、
  SoC 落 RPMh/AOSS 睡眠，但**内存始终供电自刷新**、唤醒设备保持上电。
- SoC 确实睡着了：`/sys/kernel/debug/sleep_time` 那次休眠进了 `0–1s` 桶（count=1）。
  但用户那次只睡 ~1.9s 就按醒（dmesg `PM: suspend entry`→`exit`），样本太小测不出稳态。

### 功耗大头：系统盘 NVMe 卡在浅睡态（已修）
- root 在 NVMe 上（`/dev/nvme0n1p4`，**WDC PC SN520 256G**，fw 20110000）。
- 用 Python 直发 NVMe admin ioctl（`NVME_IOCTL_ADMIN_CMD=0xC0484E41`，Identify
  Controller opcode 0x06/CNS=1）读出（无需 nvme-cli，当时 DNS 坏了装不了）：
  - **APSTA=1**（支持 APST）、**APSTE=1**（控制器侧 APST 已启用）。
  - 电源态：`ps0=2.60W`、`ps2=1.70W`、`ps3=2.50W`(enlat5/exlat9ms)、
    **`ps4=0.25W`(enlat5/exlat44ms，总延迟 49ms)**。ps3/ps4 flags=0x03（非操作态）。
- **症状**：get-feature 0x02 读实际态，空闲时**死卡 ps3=2.5W**，6s 后仍 ps3，
  始终够不到 ps4=0.25W。内核 runtime PM 显示 `disabled/unsupported`（那是 PCIe
  D3cold，另一回事；APST 是控制器自主转态，仍在工作，只是只降到 ps3）。
- **根因**：内核 `apst_primary_latency_tol_us=15000`(15ms)。ps3 总延迟 14ms 够格当
  **主态**（100ms 空闲即进）；ps4 总延迟 49ms 超门槛，只能当**次态**（需 2000ms
  连续空闲，`apst_secondary_timeout_ms=2000`）。桌面后台 I/O（ext4 日志等）让盘很少
  连续空闲满 2s → 总停在 ps3。
- **修法**：把 `apst_primary_latency_tol_us` 抬到 **55000**(>49ms)，让 **ps4 直接当
  主态**，100ms 空闲即进 0.25W。代价：I/O 唤醒延迟 9ms→44ms（桌面无感，远小于
  io_timeout=30s）。写 `default_ps_max_latency_us`（回写原值）触发内核 setter 重配 APST。
- **实证**：改后读实际态 = **ps4**（再读回 ps3 是因为读取动作本身发 admin 命令唤醒了盘，
  空闲后又落回 ps4）。**空闲约省 2.25W**（2.5W→0.25W），休眠期间盘空闲同样受益。

### 持久化（deploy/nvme-apst/）
| 文件 | 作用 |
|---|---|
| `tw220-nvme-apst.sh` | 写 `apst_primary_latency_tol_us=55000` + 回写 `default_ps_max_latency_us` 触发重配；参数不存在则 exit 0。装到 `/usr/local/sbin/`(0755)。 |
| `tw220-nvme-apst.service` | oneshot + RemainAfterExit，`After=local-fs.target`（NVMe 已 probe），`WantedBy=multi-user.target`。装到 `/etc/systemd/system/`(0644)。 |

nvme_core 是 builtin，modprobe.d 不生效，故用开机服务（不碰签名启动链、可逆）。
**验证**：先把参数重置回 15000（模拟开机默认）→ `enable --now` → 服务设回 55000 →
实际态 ps4。`is-enabled=enabled`、`is-active=active`。

**回滚**：`systemctl disable --now tw220-nvme-apst.service; rm /etc/systemd/system/tw220-nvme-apst.service /usr/local/sbin/tw220-nvme-apst.sh`
（或运行时 `echo 15000 > /sys/module/nvme_core/parameters/apst_primary_latency_tol_us` 再回写 default_ps_max_latency_us）。

### 其余功耗因素（记录，未动）
- USB 键盘 `Robo&Kala KB051`(3-3) 一直 active——它是唤醒源，必须上电才能按键唤醒，
  连带 xHCI/USB 总线不能全睡。必要开销。
- 诊断工具留档 `.buildlog/nvme-apsta.py`：Identify Controller 读 APSTA/电源态 +
  get-feature 0x0c(APST 启用) + 0x02(当前态)。只读，安全。
- 定量稳态功耗仍需较长休眠（rtcwake 自动醒）读 sleep_time 桶分布 + wakeup 计数。

### 受控 rtcwake 实测：充电是睡眠碎片化的主因（2026-11-16）

用 `rtcwake -m mem -s 60`（RTC 自动醒，`rtc wakeup=enabled` 确认可用）做受控测试，
脚本 `.buildlog/sleep-test2.sh` 抓睡前/睡后 `qcom_stats` 深睡计数器 + sleep_time 桶 + 供电态。

**先纠正一个误判**：`/sys/kernel/debug/sleep_time` 的桶主要是 **ADSP/子系统**睡眠
（adsp Count 几百），不是主 SoC 深睡。主 SoC 深睡看 `qcom_stats/{aosd,cxsd,ddr}`。
**dmesg 时间戳在 s2idle 时失真**（arch timer 停摆）：一次真实 48s 休眠（journal 墙钟
14:10:39→14:11:27）在 dmesg 里只显示 ~2s 间隔。判睡眠时长要用 journal 墙钟或 rtcwake，别信 dmesg 差。

**充电 vs 电池对比（各 60s rtcwake）**：
| 指标 | 充电时 | 电池供电 |
|---|---|---|
| sleep_time 0–1s 桶增量 | **+52**（碎片化） | **+0**（不碎） |
| 32–64s 长睡桶 | 无 | **+1**（连续睡满 ~60s） |
| 唤醒 IRQ | 反复浅醒 | 276=RTC 准时 |

**结论（用户假设证实）**：充电时 USB-C/UCSI/battmgr 充电管理活动约 1Hz 把 SoC 浅醒，
60s 被切成 ~52 段短睡；**拔充电器后 SoC 连续睡满 60s**。要休眠省电就别插着充电器睡。
所有 wakeup_source 的 wakeup_count 全程=0（没有源终止休眠，只是让 SoC 浅醒又睡回）。

**仍待厘清（更深的平台 PM 问题）**：即便电池供电连续睡 60s，`qcom_stats` 的
**aosd=0、cxsd=0、ddr=0、ddr_stats LPM 全 0**，DDR Freq 1555MHz count=152 睡前睡后不变，
apss 文件全空。两种可能：(a) 连续睡眠落在 retention 级而非 CX collapse+DDR 自刷新最深态；
(b) 这几个计数器在本内核(7.2.12)/平台没被正确填充。需查 RPMh active 投票归属才能定论
（display 嫌疑最大：`modprobe.blacklist=msm` 显示由固件扫描，内核没接管 display 电源投票；
cmdline `clk_ignore_unused pd_ignore_unused` 也可能让轨一直 voted-on）。**未盲改**——
动显示电源/去黑屏修复参数有黑屏风险。

**唤醒键重复计数（小瑕疵，记录）**：按电源键唤醒时，powerkey daemon 把这次「唤醒按键」
又当成「短按→suspend」试了一次，被 systemd 以 `Action suspend already in progress` 拒绝
（journal 可见）。未造成实际重复休眠，但属可优化点。

### 2026-11-16 复测：「默认配置卡在 ps3」未复现，结论调整（决定仍保留启用）

用 `nvme get-feature -f 0x02 -s 0` 读当前电源态，全程 `systemd-inhibit --what=sleep:idle`
挡住自动挂起（电池供电空闲 5 分钟会挂起，WiFi 跟着掉，上一轮就是被这个打断的）：

| 场景 | `tol=15000`（内核默认） | `tol=55000`（本仓库脚本） |
|---|---|---|
| 完全空闲 90 秒 | PS4（0.25 W） | PS4 |
| 4K 写 / 1 s 间隙，连续 6 次 | PS4（6/6） | PS4（6/6） |
| 4K 写 / 0.2 s 间隙，连续 6 次 | PS4（5/6，另 1 次 PS0） | PS4（6/6） |

**默认配置并没有死卡 ps3**：ps4 作为次态（需 2000 ms 连续空闲）在真实空闲下照样能进，
连 0.2 s 的 I/O 间隙也能进。原文「桌面后台 I/O 很少让盘连续空闲 2 秒 → 死卡 ps3」的推断
**没能复现**，可能是当时桌面负载更重（会话正在跑、journald 高频写），也可能是读数方式的问题。

脚本的实际效果因此收敛为：**把进 ps4 的门槛从「2 秒空闲」降到「100 毫秒空闲」**，
代价是每次唤醒多 44 ms（9 ms → 44 ms）。

**决定：仍保留启用**（用户确认）。理由是不介意这点唤醒延迟，而更快进深态对
「I/O 间隙在 100 ms–2 s 之间」的负载确实有效；`deploy/nvme-apst/` 与 `customize.list` 第 8 组
维持现状。回滚：`echo 15000 > .../apst_primary_latency_tol_us` 后重触发
`default_ps_max_latency_us`，或直接 `systemctl disable --now tw220-nvme-apst.service`。

**读数两个坑（记下来省得重踩）**：

1. `nvme-cli` 打印的 `mp:` 列有缩放问题（显示 ps3 = `0.0250W`），**不可信**。要算实际功率得读
   IDENTIFY 原始字节：`nvme id-ctrl /dev/nvme0 -b`，PSD 从偏移 2048 开始、每项 32 字节，
   `mp` 为前 2 字节 le16，按 0.01 W/unit 换算 → ps0/ps1 = 2.60 W、ps2 = 1.70 W、
   **ps3 = 2.50 W**、**ps4 = 0.25 W**（与 §17 原文一致）。
2. 改 `apst_primary_latency_tol_us` 只是改了门槛，**必须**再写一次
   `default_ps_max_latency_us`（写回原值即可）触发内核重跑 APST 配置，否则读到的还是旧表；
   这也是 `tw220-nvme-apst.sh` 末尾那一步的原因。

## 18. 默认 Linux 项改跑 EL2（2026-11-22）

默认的 "Linux" 菜单项改为经 `slone.efi` → Secure Launch 进 EL2（硬件 KVM 可用）；原来的 EL1
启动方式留作 "Linux (EL1)"。**只有这一项跑 EL2**，Rescue / Recovery / USB 仍是 EL1。

### 组成

| 文件 | 位置 | 来源 |
|---|---|---|
| `slone.efi` | ESP `/EFI/tw220/` | `deploy/slboot/slone.c`，`build-sl-efi.sh` |
| `slbounce.efi`、`tcblaunch.exe` | ESP `/EFI/tw220/`、ESP 根 | Secure Launch 驱动和 TCB 载荷（之前已装，本次未动） |
| `Image-el2`、`sc8280xp-ntmer-tw220-el2.dtb` | BOOT `/linux/` | `kernel/build-scripts/build-el2.sh` |
| `tw220-boot-ok.service` | `/etc/systemd/system/` | `deploy/el2-default/` |
| 菜单 | ESP `/grub.cfg` | `deploy/tw220-grub-menu.cfg` |

`Image-el2` 与 `Image` 是同一源码树的两次构建，配置只差 `kernel/config-el2.fragment`
（TZMEM 走 SHM bridge）；模块共用 `/lib/modules/7.2.12`。**内核升级包（§19）已覆盖全套**：
`Image` + `Image-el2` + 两个 dtb + grub 菜单 + `tw220-boot-ok.service` + 整棵模块树一次换齐，
两个 Image 的预期 uname 分别记录（构建号/时间戳不同）。升级内核时 `build.sh` 与 `build-el2.sh`
要一起重跑，否则默认项会用旧内核配新模块。

### 回落（这台机器没有键盘就选不了菜单）

1. slone 在启动内核之前出错（文件缺失、装载失败）会返回 GRUB，"Linux" 项的后半段接着按 EL1 启动。
2. 交棒之后才失败（Secure Launch 复位、内核起不来）：该项启动前在 grubenv 写 `el2_pending=1`，
   系统起来后由 `tw220-boot-ok.service` 清掉；标志还在时下一次启动改走 "Linux (EL1)" 并清标志，
   再下一次重新尝试 EL2。没装这个服务的系统会在两项之间交替启动（都能进系统）。

单次改走 EL1：`sudo python3 /usr/local/bin/tw220-grub-env.py set /boot/efi/grubenv next_entry "Linux (EL1)"`
后重启。长期改回 EL1 默认：把菜单里的 `set default=1` 改成 `set default="Linux (EL1)"`。

### 部署

```bash
bash deploy/build-scripts/build-sl-efi.sh       # slone.signed.efi
bash kernel/build-scripts/build-el2.sh          # Image-el2.signed + EL2 dtb
deploy/build-scripts/deploy-el2-default.sh <ip>               # 备齐文件，不改默认项
deploy/build-scripts/deploy-el2-default.sh <ip> --menu        # 换菜单，下次启动默认 EL2
```

### 真机实测（2026-11-22）

| 场景 | 结果 |
|---|---|
| 普通重启 | 进 EL2：`/dev/kvm`、ADSP 约 3.9 s 起来、电量可读、msm KMS / DSI / render 节点正常；标志被服务清掉 |
| 禁用服务后重启两次 | 第一次 EL2 且 grubenv 留下 `el2_pending=1`（GRUB 写入）；第二次进 "Linux (EL1)"，标志被 GRUB 清掉 |
| 临时改名 `slbounce.efi` 后重启 | slone 标记 `0x410e`（读驱动 NOT_FOUND）返回 GRUB，同一项内以 EL1 启动成功 |
| `next_entry="Linux (EL1)"` | 单次进 EL1，标志被消费，再重启回 EL2 |
| EL2 下 `pm_test` 休眠自测 | freezer / devices / platform 三级和 `systemctl suspend` 全通过，恢复后 ADSP 仍在运行、电量可读 |
| EL2 下电源键短按休眠、再按唤醒（人工） | 正常唤醒，电量读数正确 |

QEMU（同一份 GRUB 二进制）另测：ESP 上没有 `slone.efi` 时默认项照样落到 EL1。

### EL2 下的已知限制

- ~~**没有 RTC**~~（2026-11-22 作废）：`qcom_qseecom` 在 EL2 下 -22 的原因是 SMC 的 a7（SMCCC
  client ID）没有 hypervisor 替它填，TZ 因此拒收带缓冲的 QSEE 调用 → 没有 EFI 变量 →
  `rtc-pm8xxx` 一直 deferred。补丁 0012 修好，实测 EL2 下 `efivars` 注册、42 个变量可读、
  `rtc-pm8xxx` 注册为 rtc0 且 `/proc/driver/rtc` 时间正确。
- CDSP / SLPI 不运行（PAS 初始化 -22，节点没有 `iommus`），因此没有 `/dev/fastrpc-cdsp`、
  `/dev/fastrpc-sdsp`；`qcomtee` 在 EL2 多一条 -22（EL1 那边 `QTEE version` 也是 0.0.0，
  两边都不可用）。本机没有用到这些的用户态组件，暂不处理。
- ADSP 停止或崩溃后要重启整机才能恢复电量（见 `kernel-patchs/README.md`）。

## 19. 离线内核升级包：EL2 全套（2026-11-23）

`make-kernel-package.sh` 出的升级包从「只换 Image + 模块」扩为**一次换齐十类**：
`Image`（EL1）、`Image-el2`（EL2，MOK 签名）、两个 dtb、`slone.efi` / `slbounce.efi` /
`tcblaunch.exe`（EL2 引导链，tcblaunch 打包时校验必须是 26100.9457）、ESP `/grub.cfg`、
`tw220-boot-ok.service`、整棵 `/lib/modules/7.2.12`。补上 §18 记过的缺口（旧包不换
Image-el2，默认项会旧内核配新模块），且对没装过 EL2 链的设备自包含。细节见包内
`KERNEL-README.txt`，要点：

- **双预期版本**：两个 Image 来自不同 `O=` 目录，UTS_VERSION 不同；`VERSION.txt` 记
  `expected_version_el1/el2`，`verify.sh` 按检测到的 EL 比对。
- **菜单默认项可配**：`MENU_DEFAULT` 环境变量改 else 分支的 `set default=1`（仓库原件
  不动）。`MENU_DEFAULT=0` = Ewokos 优先（2026-11-23 给第二台设备出的包），
  Linux EL2 留作手动/next_entry 选项；这种包装完重启进 EwokOS，验证 EL2 要先写
  `next_entry="Linux"` 再重启。
- **verify.sh 默认按 EL2 验证**：EL2 + `/dev/kvm` + ADSP running + 电池 + efivars/rtc0
  （0012 效果）+ DSI + render。起到 EL1 视为默认项回落，判失败；手动选 EL1 时加
  `--expect-el1`（按 EL1 版本 + 三 DSP 验证）。CDSP/SLPI 在 EL2 下 -22 是已知缺口，不算失败。
- **grub.cfg 整份替换**：设备上手工追加的实验菜单项会丢，旧菜单备份在
  `/boot/efi/grub.cfg.bak-<TS>`，回滚即恢复。
- **前提检查**：grubenv + grub-env 工具不在位就中止（deploy-reboot-ewokos.sh 装的）；
  slone/slbounce/tcblaunch 由包自带自装，不要求在位。
- 备份/回滚/清理/dry-run 沿用旧机制并扩到全部十类：`rollback.sh --dry-run`、
  `cleanup.sh --dry-run` 新增；升级前不存在的文件（state `*_NEW=1`）回滚时删除。
- 打包自检：pas ko 含 0011（`qdsp6ss`）、两个 Image 都比 0012 源码新、菜单含 EL2 入口、
  tcblaunch 哈希 = 26100.9457。

```bash
bash kernel/build-scripts/build.sh              # EL1 Image + dtbs + modules
make -C /var/tmp/linux-7.2.12 O=/var/tmp/kbuild ARCH=arm64 \
    INSTALL_MOD_PATH=/var/tmp/kinstall-0012 modules_install   # 全模块树（xz CRC32）
bash kernel/build-scripts/build-el2.sh          # Image-el2.signed + EL2 dtb
bash deploy/build-scripts/make-kernel-package.sh
# Ewokos 默认的变体（第二台设备用）：
MENU_DEFAULT=0 bash deploy/build-scripts/make-kernel-package.sh
bash deploy/build-scripts/push-package.sh deploy/out/tw220-kernel-<date>.tar.gz
# 设备侧：解包 → update.sh --dry-run → update.sh --reboot → verify.sh →（稳定后）cleanup.sh
```
