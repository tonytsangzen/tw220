# TW220 / SC8280XP 内核源码与编译产物

目标平台：**Robo & Kala Ntmer TW220**（Qualcomm Snapdragon 8cx Gen 3 / SC8280XP，arm64）；
同源设备树同时覆盖 Microsoft Arcata、Huawei Gaokun3 等 SC8280XP 机型。

## 1. 源码来源

| 项 | 值 |
|---|---|
| 发行版 | Debian 13 (trixie) + **trixie-backports** |
| 源码包 | `linux-source-7.2` |
| 版本 | **7.2.12-1~bpo13+1**（上游 stable 7.2.12 + Debian 补丁） |
| deb | `packages/linux-source-7.2_7.2.12-1~bpo13+1_all.deb`（164,744,800 B） |
| deb SHA256 | `73ca6c22599ba411ab3179642d33501ca2c90174e13c3c8d86e996ea1cbf2a8f`（已校验通过） |

为什么选这个版本：Debian 官方渠道里当前最新的**稳定**内核源码。trixie 本体自带 `6.12.116`
（较旧），backports 提供 7.2.12；对 SC8280XP 的支持（DPU/DSI、WCN6855、USB-C、热管理等）
比 6.12 更完整。

## 2. 已应用的补丁（现行入口：`kernel-patchs/`，来源 `q8b/robo-kala-ntmer-tw220/devicetree/`）

> **2026-11-16 起**：所有补丁已按 7.2.12 基线整理进 `kernel-patchs/`（9 个 `git format-patch`，
> `apply-all.sh` / `series` 可一键应用）。`prepare-source.sh` 现在直接消费那份序列，
> **不再依赖仓库外的 `q8b/` 目录**；下面的旧表仅作历史对照（004–006 已从源码树回滚）。
> 编译配置也从 `kernel/out/` 提升为入库文件 `kernel/config-7.2.12-arm64`。
>
> **2026-11-20**：序列变为 10 个补丁，`series` = 0001–0008 + 0010（0009 EL2 仍是可选项）。
> 0003（面板驱动）按真机验证过的上电时序重新生成，新增 0010（7nm DSI PHY 的 PLL bias mux）。
> 这两条让 msm KMS 直接驱动内屏，见文末「2026-11-20」一节。

| 补丁 | 内容 | 应用方式 |
|---|---|---|
| `002-sc8280xp-describe-venus.patch` | `sc8280xp.dtsi` 增加 venus / `pil_video_mem` 描述 | `patch -p1` 直接应用（hunk 有偏移，成功） |
| `003-tw220-add-devicetree.patch` | 新增 `sc8280xp-ntmer-tw220.dts` + `Makefile` 条目 | `patch -p1` 直接应用 |
| `004-tw220-dsi-video-after-panel.patch` | 双 DSI 先上电并完成面板 DCS 初始化，再在 bridge enable 打开视频发送；`msm.tpg=1` 可改用 DSI 控制器 checkerboard TPG；`msm.dsi1_lane_swap=0..7` 可逐项测试从链路物理 lane 映射 | `patch -p1` 直接应用 |
| `005-tw220-dsi-video-order.patch` | 增加 `msm.video_enable_order=1` 的从链路先启视频实验；默认 `0` 保持主链路先启，并在两次 MMIO 写之间加写屏障 | `patch -p1` 直接应用 |
| `001-tw220-qcom_scm.patch` | qseecom allowlist 追加 `ntmer,tw220` | 原补丁上下文已漂移，按等价内容手工插入 `drivers/firmware/qcom/qcom_scm.c` |

补充：`include/uapi/linux/netfilter_ipv4/ipt_ECN.h`（旧名）与 `ipt_ecn.h`（新名）在
7.2.12 源码里**同时存在**，设备树之外无需改动。

## 3. 编译配置

基础配置：`linux-config-7.2` 的 `config.arm64_none_arm64`（Debian arm64 通用 ABI 配置）。

与 Debian 原始配置的差异：

1. 关闭 `CONFIG_DEBUG_INFO_BTF` / `CONFIG_DEBUG_INFO_BTF_MODULES`（构建机未装 pahole）。
   `CONFIG_DEBUG_INFO`（DWARF）保持 Debian 默认开启。
2. **把 USB 键盘整条链从 `=m` 改成 `=y`**（原因：盘上没有 Linux root 分区、
   initramfs 里没有 `modprobe`，`=m` 的驱动一个也加载不了，进 shell 后键盘没输入）：

   | 符号 | 改前 | 改后 | 作用 |
   |---|---|---|---|
   | `CONFIG_USB` | m | **y** | USB 核心 |
   | `CONFIG_USB_DWC3` | m | **y** | dwc3 控制器 |
   | `CONFIG_USB_DWC3_QCOM` | m | **y** | Qualcomm dwc3 胶水层 |
   | `CONFIG_PHY_QCOM_QMP` / `_QMP_COMBO` / `_QMP_USB` | m | **y** | `usb_0/1_qmpphy`（`qcom,sc8280xp-qmp-usb43dp-phy`） |
   | `CONFIG_PHY_QCOM_USB_SNPS_FEMTO_V2` / `_QUSB2` | m | **y** | `usb_0/1_hsphy`（USB 2.0 PHY） |
   | `CONFIG_HID` / `CONFIG_HID_GENERIC` / `CONFIG_USB_HID` | m | **y** | HID 核心 + usbhid |
   | `CONFIG_INPUT_EVDEV` | m | **y** | `/dev/input` |
   | `CONFIG_TYPEC` / `CONFIG_TYPEC_UCSI` / `CONFIG_UCSI_PMIC_GLINK` | m | **y** | Type-C 角色/供电 |
   | `CONFIG_QCOM_PMIC_GLINK` | m | **y** | PMIC GLINK（VBUS、模式切换） |
   | `CONFIG_DRM` | m | **y** | 只为解 `PHY_QCOM_QMP_COMBO`、`QCOM_PMIC_GLINK` 的 `depends on DRM`（显示驱动仍全是 m） |

   **注意这条链有硬依赖**：DT 里 `usb_0_dwc3` 的 `phys = <&usb_0_hsphy>, <&usb_0_qmpphy QMP_USB43DP_USB3_PHY>`，
   只要 combo PHY 的驱动缺失，dwc3 会一直 `-EPROBE_DEFER`，**一个 USB 设备都枚举不到**。
   而 combo PHY 的 Kconfig 是 `depends on DRM || DRM=n`，所以不得不把 `DRM` 核心也编进来。

3. **把 `usb_0` 节点的 provider 驱动也全部编进来**（第二轮实机仍无键盘后定位到的真正漏项）：

   | 符号 | 改前 | 改后 | 为什么必须 |
   |---|---|---|---|
   | `CONFIG_INTERCONNECT_QCOM_SC8280XP` | **m** | **y** | `usb_0` 的 `interconnects` 是 `<&aggre1_noc …>, <&gem_noc … &config_noc …>`，这四个 NoC provider 全由它注册。provider 是模块 → 未加载 → dwc3 永远 `-EPROBE_DEFER` |
   | `CONFIG_REGULATOR_QCOM_RPMH` | **m** | **y** | PMIC 上的 `vreg_l*`（PHY/控制器的 `vdd`、`vdda`）由它注册；缺了 PHY probe 直接 defer |
   | `CONFIG_REGULATOR_QCOM_SPMI` | **m** | **y** | SPMI 侧 regulator（PM8008 等），同理 |

   排查方法：`usb_0` 这层的 `power-domains/required-opps/resets/clocks/interconnects/iommus`
   每一项都要有一个**编进内核**的 provider——`SC_GCC_8280XP`、`QCOM_RPMHPD`、`QCOM_CLK_RPMH`、
   `ARM_SMMU_QCOM`、`QCOM_COMMAND_DB`、`QCOM_GDSC` 本来就是 `=y`，只有 ICC 和 regulator 漏了。
   PMIC GLINK 侧还需要 `QCOM_SCM`（QSEECom，`ntmer,tw220` 走的就是这条白名单）、`QCOM_TZMEM`、
   `PDR_HELPERS`、`QMI_HELPERS`、`RPMSG`——这些也都已 `=y`。

4. **`CONFIG_REGULATOR_FIXED_VOLTAGE` 必须 `=y`**（第三轮实机三屏诊断才暴露出来的**真正总根因**）：

   TW220 的 DTS 里 `vreg_vph_pwr`（`regulator-vph-pwr`, `VPH_VCC3R9`）、`vreg_wlan`、`vreg_nvme` 等
   全是 `compatible = "regulator-fixed"`。这个驱动是 `=m` 时，设备节点被创建但**没有驱动 bind**，
   于是整棵电源树从最顶上就断掉，USB 一根毛都起不来：

   ```
   regulator-vph-pwr  （regulator-fixed 驱动缺失，永不 ready）
     └→ rsc@18200000/regulators-1   （vdd-bob-supply = <&vreg_vph_pwr>，等 bob）
          └→ rsc@18200000/regulators-2
               └→ ldo7 / ldo2 / ldo4 / ldo13
                    └→ 88e5000.phy(usb_0_hsphy) 88eb000.phy(usb_0_qmpphy) …
                         └→ a600000.usb(usb_0_dwc3) a800000.usb(usb_1) a400000.usb
   ```

   即 `devices_deferred` 里的那条 `18200000.rsc:regulators-1: supplier regulator-vph-pwr not ready`
   就是总根因。同批补上的还有 `REGULATOR_GPIO`（`vreg_wlan` 用 `pmr735a_gpios`）、
   `HWSPINLOCK_QCOM`（`8090000.smem-region` 等 hwlock）、`PHY_QCOM_USB_HS`。

   **教训**：`=m` 的 provider 在这台机器上等于不存在。判断标准不是"驱动有没有编"，
   而是"DT 里这个 phandle 指向的 provider，它的驱动是不是 `=y`"——`regulator-fixed` 这种
   看起来最无害的基础驱动漏了，会让上面所有 USB 改动全部白做。

5. **`CONFIG_USB_XHCI_HCD=y` + `CONFIG_USB_XHCI_PLATFORM=y`**（第四轮：电源树修通后仍无键盘）：

   这两个原为 `=m`。dwc3 自己只是控制器前端，host 模式下它会注册一个名为 `xhci-hcd` 的
   **子 platform 设备**，真正驱动 USB 总线（发 SOF、枚举设备、跑 HID 轮询）的是 `xhci-plat`，
   即 `USB_XHCI_PLATFORM`（在 xhci 模块里）。它们不在，dwc3 的 host 子设备无人认领 →
   总线上永远 0 个设备，而且 **dmesg 里一条 xHCI 日志都不会出现**（所以很容易误判成"控制器没 probe"）。

   这也是「**GRUB 里键盘好用、进 Linux 就没反应**」的原因：GRUB 内置自己的 xHCI 驱动，
   跟内核里的 `USB_XHCI_HCD` 毫无关系。这条现象本身就是"硬件和供电没问题、纯内核配置缺失"的铁证。

6. **`CONFIG_BLK_DEV_SD=y`**（rootfs 首启黑屏的根因）：

   `USB_STORAGE=y` / `USB_UAS=y` / `SCSI=y` 当时都已经是 builtin，唯独 **SCSI 磁盘设备驱动
   `BLK_DEV_SD` 还是 `=m`**。后果是：USB 桥/磁盘本身枚举正常，但**没有任何 /dev/sdX 出现**，
   于是 `root=PARTUUID=… rootwait` 的启动**不打任何错误、静默地等下去**——屏幕停在最后一行
   内核日志（`sync_state() pending` 那批 fw_devlink strict 模式的抱怨），看起来像死机。

   `sync_state() pending due to …` 是干扰项：`fw_devlink_sync_state` 默认 strict
   （`CONFIG_FW_DEVLINK_SYNC_STATE_TIMEOUT` 未开），`1c00000.pcie`(pcie4) 永远 probe 不上，
   被它供血的 gcc / interconnect / rpmhpd 就永远不能 sync_state，每轮 deferred probe 都刷一遍。
   它**不是**hang 的原因，真正让启动停住的是没有块设备可挂。

   判据：`grep "sd_mod" modules.builtin` 有没有那一行；没有就说明 `sd` 是模块，
   无 initramfs 的 rootfs 启动必然静默卡死。

7. **显示通路从 fbdev `simplefb` 换成 DRM `simpledrm`**（为了拿到 `/dev/dri/card0` 和原生
   2560×1600）：

   | 符号 | 改前 | 改后 | 说明 |
   |---|---|---|---|
   | `CONFIG_DRM_SIMPLEDRM` | —（未设） | **y** | 把 DT 的 `framebuffer@c6200000`（`simple-framebuffer`）按 DRM 设备驱动，注册 `/dev/dri/card0` |
   | `CONFIG_FB_SIMPLE` | y | **自动关闭** | Kconfig 里是 `depends on !DRM_SIMPLEDRM`，开了 simpledrm 这个选项就不可能出现，无需手动 `-d` |
   | `CONFIG_DRM_FBDEV_EMULATION` | y | y | 保留，simpledrm 靠它继续提供 `/dev/fb0`（console 和 fbdev 客户端都还可用） |

   **为什么值得换**：`simplefb` 只是纯 fbdev，没有 DRM 设备，于是 `systemd-logind` 不把 seat0
   判为图形 seat（lightdm 得靠 `logind-check-graphical=false` 硬掰）、X 只能用 `fbdev` 驱动、
   分辨率固定在 DT 里写死的值、也没有 page-flip。换成 `simpledrm` 后有 `/dev/dri/card0`，
   X 可以走 `modesetting`，分辨率和模式来自 DT 节点本身（`width=2560 height=1600 stride=10240`）。
   console 输出不受影响：`drm_fbdev_shmem` 会再注册一个 `/dev/fb0`。

其余全部沿用 Debian 配置，其中影响使用的几项：

| 选项 | 值 | 含义 |
|---|---|---|
| `CONFIG_ARCH_QCOM` | y | Qualcomm 平台与设备树 |
| `CONFIG_ARM64_4K_PAGES` | y | 4K 页（Debian arm64 ABI） |
| `CONFIG_EFI_STUB` | y | Image 自带 PE 头（`MZ`），可作 EFI 应用被 shim/systemd-boot 直接装载 |
| `CONFIG_MODULE_COMPRESS_XZ` | y | 模块安装为 `.ko.xz` |
| `CONFIG_LOCALVERSION` | "" | 内核 release 名为 `7.2.12` |

## 4. 编译环境与结果

- 环境：**Debian 13 (trixie) arm64**（VM 或原生；实测 8 核机），`gcc 14.2.0`、
  binutils 2.44、make 4.4.1，`-j7`。
- **注意**：源码必须在**大小写敏感**文件系统上编译（见第 6 节）。构建目录是 VM 本地盘
  `/var/tmp/kbuild`，源码树是 VM 本地盘 `/var/tmp/linux-7.2.12`。

实际产物：

| 产物 | 规格 |
|---|---|
| `out/Image` | **44,943,872 B**（`BLK_DEV_SD=y` 版）；换成 `DRM_SIMPLEDRM=y` 后是 **45,140,480 B**，见 `deploy/out/Image` |
| `out/System.map-7.2.12` | 8.5 MB |
| `out/dtb-qcom/sc8280xp-ntmer-tw220.dtb` | 130,637 B（TW220 专用设备树） |
| `out/dtb-qcom/sc8280xp-microsoft-arcata.dtb` | 154,893 B（Surface Pro 9 5G，同平台参考） |
| `out/dtb-qcom/sc8280xp-huawei-gaokun3.dtb` | 163,292 B |
| `out/dtbs-all-7.2.12.tar.gz` | 全部 **1657** 个 arm64 dtb（22 MB） |
| `out/modules-7.2.12.tar.gz` | **4402** 个 `.ko.xz`，解包后 1.3 GB（压缩后 1.32 GB，模块本身已是 xz） |
| `out/config-7.2.12-arm64` | 实际使用的 `.config` |
| `out/Module.symvers-7.2.12` | 模块符号版本表 |

耗时（7 并发）：Image ≈ 5m39s，dtbs ≈ 12s，modules ≈ 25m15s（均含 DWARF 调试信息）。

## 5. 目录结构

```
kernel/
├── README.md                  # 本文件
├── linux-7.2.12/              # 已打补丁的源码树（阅读/grep 用，见第 6 节说明）
├── packages/                  # 原始 deb（源码包 + 配置包），可复现来源
├── build-scripts/             # 可复现脚本
│   ├── fetch-source.sh        # 分块并发下载 deb（本环境单连接约 20KB/s，必须并发）
│   ├── chunk-worker.sh        # 分块下载 worker
│   ├── install-build-deps.sh  # VM 内并行预取并安装构建依赖
│   ├── prepare-source.sh      # VM 内解压源码 + 打 TW220 补丁
│   └── build.sh               # VM 内 olddefconfig + Image + dtbs + modules
└── out/                       # 编译产物（见第 4 节）
```

## 6. 两个必须知道的坑

1. **macOS 卷大小写不敏感**：7.2.12 源码里存在仅大小写不同的同名文件
   （`ipt_ECN.h`/`ipt_ecn.h`、`xt_DSCP.c`/`xt_dscp.c`、`xt_DSCP.h`/`xt_dscp.h`），
   在 `/Users`（APFS 大小写不敏感）上解压会被合并成一个，编译时直接报
   `fatal error: linux/netfilter_ipv4/ipt_ECN.h: No such file`、
   `No rule to make target net/netfilter/xt_DSCP.o`。
   → 因此源码解压在 VM 本地盘（btrfs，大小写敏感）编译；本目录的 `linux-7.2.12/`
   只是阅读副本，**不能**直接在这里 `make`（要用 build-scripts 在 VM 内构建）。
2. `q8b/sc8280xp-radxa-dragon-q8b.dts` 在 7.2.12 上**编不过**：它引用了 7.2 尚不存在的
   label（`iris`、`qup_i2c12_data_clk`、`qup_i2c21_data_clk`）。要用 Q8B 设备树需要更高版本
   的内核源码或 Radxa 自己的树；本次未把它加入产物。

## 7. 复现步骤

```bash
# 1) 宿主上下载源码包（分块并发）
cd kernel/build-scripts && ./fetch-source.sh \
  "https://deb.debian.org/debian/pool/main/l/linux/linux-source-7.2_7.2.12-1~bpo13+1_all.deb" \
  ../packages/linux-source-7.2_7.2.12-1~bpo13+1_all.deb 64

# 2) 构建机内安装构建依赖
sudo bash kernel/build-scripts/install-build-deps.sh

# 3) VM 内解压 + 应用 kernel-patchs/ 全部补丁 + 装 config 到 /var/tmp/arm64.config
bash kernel/build-scripts/prepare-source.sh

# 4) VM 内编译
bash -lc 'JOBS=7 bash ~/work/tw220/kernel/build-scripts/build.sh'
```

若要恢复 BTF：`apt install dwarves` 后删掉 `build.sh` 里那行 `scripts/config -d DEBUG_INFO_BTF ...`，
再 `make olddefconfig && make Image dtbs modules`。

## 8. 在 TW220 上启动（提醒）

TW220 出厂锁 Secure Boot（见 `q8b/TW220系统盘分析报告.md`），可用路径：

1. 应用微软已签名的 **dbupdate**（第三方 2023 CA）；
2. 使用厂商签名的 **shim 16.1**（Fedora 的 mokmanager 签名不对，不可用）；
3. 自签 **MOK**，把 kernel+dtb 做成 **UKI** 并签名；
4. `shim → MOK → UKI`（或经已签名的 systemd-boot）启动。

本次产出的 `Image` 自带 EFI stub，可直接作为 UKI 的内核载荷；`sc8280xp-ntmer-tw220.dtb`
作为 UKI 的 `.dtb` 段。

## 2026-11-11：分辨率不再写死（DTB 去掉 simple-framebuffer，改用 EFI GOP + simpledrm）

原来 `/chosen/framebuffer@c6200000` 在 DTS 里把 `width=2560 / height=1600 / stride=10240`
写死，面板实际模式一变就错位。现在改成完全由固件显示栈决定：

1. **DTS**：删掉整个 `simple-framebuffer` 节点（`chosen` 只留空的 address/size-cells）。
   文件：`arch/arm64/boot/dts/qcom/sc8280xp-ntmer-tw220.dts`
2. **内核 config**：`CONFIG_DRM_SIMPLEDRM=y`、`CONFIG_SYSFB_SIMPLEFB=y`（`FB_SIMPLE` 因
   `depends on !DRM_SIMPLEDRM` 被自动关掉）。`DRM_FBDEV_EMULATION=y` 保持不变，
   `/dev/fb0` 由 simpledrm 的 fbdev 兼容层提供。
3. **cmdline**：`efifb:auto`。EFI stub 的 `efi_parse_option_graphics()` 收到 `auto` 后调用
   `choose_mode_auto()`，按 GOP/EDID 首选模式切模式，再把真实 `screen_info`
   （宽、高、stride、像素格式、fb 物理地址）通过 `sysfb_primary_display` 交给内核 →
   `sysfb` 生成 simple-framebuffer 平台设备 → `simpledrm` 接管。

结果：显卡模式完全来自显示器/固件的实际能力，DTB 与 cmdline 里都不再出现具体分辨率。

构建：`/var/tmp/kbuild` 增量（改 config 后 `olddefconfig` + `make Image dtbs`），
产物 `kernel/out/Image` = 45,140,480 B、`dtb-qcom/sc8280xp-ntmer-tw220.dtb` = 130,535 B。

## 2026-11-11：内屏接入 msm KMS（显示方案 2 完成）

内屏不再靠 simpledrm 的 CPU 拷贝，由 `msm`（DPU + 双 DSI + 面板驱动）接管，X 走
`modesetting`，拿到 KMS page-flip。

### 新增/修改的文件

| 文件 | 内容 |
|---|---|
| `drivers/gpu/drm/panel/panel-sharp-n1-rm69380.c`（新） | Sharp N1（RM69380）双 DSI 面板驱动，compatible `sharp,n1-rm69380`；`lanes=4`、`MIPI_DSI_FMT_RGB888`、2560×1600@60（302×188 mm） |
| `drivers/gpu/drm/panel/Kconfig` / `Makefile` | `CONFIG_DRM_PANEL_SHARP_N1_RM69380=y`（内建，KMS 需早期绑定） |
| `arch/arm64/boot/dts/qcom/sc8280xp-ntmer-tw220.dts` | 补 `vreg_l2b`(1.8V)、`disp_reset_n`/`disp_reg_en` pinctrl、`&dispcc0`/`&mdss0`/两 PHY/两 DSI(+`panel@0`)/两 out；DSI0 为 master 且 `qcom,dual-dsi-mode` + `qcom,sync-dual-dsi`，DSI1 为 slave 并复用 DSI0 的 PHY 时钟 |
| `drivers/gpu/drm/msm/msm_fbdev.c` | **补 `fbi->flags |= FBINFO_VIRTFB`**（见下） |
| 内核 config | `CONFIG_SC_DISPCC_8280XP` 由 `=m` 改内建；`DRM_MSM` 及其 KMS/DPU/DSI/PHY 子项、`DRM_DISPLAY_HELPER` 等均为 m |

### 两个关键结论（都靠日志实证，别再重走）

1. **bonded 双 DSI 下 DSI0 的 DCS 命令是空壳**：`msm_dsi_manager_cmd_xfer()` 里
   `need_sync && id == DSI_0` 时直接 `return msg->rx_len`，真正的传输由 DSI1 触发并向两路广播。
   所以驱动里必须对两路各调一次下发（`n1_on`/`n1_off` 循环），否则命令根本发不出去；
   而用 DSI0 做 DCS 回读拿到的字节是假的，不能当"面板没应答"的证据。

2. **`msm_fbdev` 少了 `FBINFO_VIRTFB`**：它的 `screen_buffer` 来自 `msm_gem_get_vaddr()`，
   是内核虚拟地址，但没打这个标志，fbcon 的 `sys_imageblit`/`sys_fillrect` 第一行就 return，
   `dmesg` 里那句 `fb0: sys_imageblit: framebuffer is not in virtual address space` 即此。
   表现是「内核日志正常 → msm 接管瞬间整屏全黑 → 进 X 也黑」。补上后 console 才真的画得出来。

### 现象与根因对照

| 现象 | 根因 |
|---|---|
| 面板 probe/attach/init 全 ret=0，但仍黑 | 上面第 2 条：fbcon 拿不到可写显存，DPU 扫出的缓冲一直是零 |
| X 起来仍黑 | X 原用 `Driver "fbdev"` 走 `/dev/fb0`，同一条路 |

### 桌面侧

`/etc/X11/xorg.conf.d/20-modesetting.conf`：

```
Section "Device"
    Identifier  "MSM"
    Driver      "modesetting"
    Option      "AccelMethod" "none"
    Option      "PageFlip" "true"
EndSection
```

- `fbdev` 那版配置改名为 `20-fbdev.conf.disabled`（保留 `.bak`）。
- `AccelMethod none`：Adreno 690 的 `a690_zap.mbn` / `a660_sqe.fw` 不在 rootfs（ISO 无
  non-free-firmware），glamor 起不来。KMS page-flip 不依赖 GPU，照样是硬件翻页。

### 清理

- 面板驱动里的 `dev_info`/`pr_info` 调试打印与 `GET_POWER_MODE` 回读探针全部删除（472 → 423 行），
  只保留出错路径上的 `dev_err_probe`。
- GRUB 菜单去掉 `drm.debug=0x1e`；兜底项改名为「Linux Desktop (simpledrm 安全模式)」
  （`modprobe.blacklist=msm`，msm 出问题时仍能进桌面）。

## 2026-11-12：WiFi MAC 每次开机都变（ath11k 用 SoC 串号派生稳定地址）

### 现象与根因

WCN6855 模块（QCNFA765 白牌卡）出厂**没有烧录永久 MAC**：模块 OTP/校准、PCIe VPD、
Device Serial Number 全缺。固件没有永久地址可用时，**每次冷启动生成一个新的
`00:03:7f:*` 地址**（高通测试 OUI），经 WMI READY 事件报给 ath11k；
`ath11k_mac_register()` 在 DT 没有 `local-mac-address` 时直接采用 → `wlan0` 的 MAC
跨重启不稳定。WCN6855 是单 pdev，`pdevs_macaddr_valid`（QMI 多 pdev 地址列表）路径
永远不生效。这与 EwokOS q8b 对同一故障的记录一致（`q8b/docs/q8b-wifi.md`），固件层
无解，必须由 host 派生稳定地址。

### 修复（`drivers/net/wireless/ath/ath11k/mac.c`，新跟踪文件，需 `git add -f`）

对照 q8b 的 `wcn_board_cpu_id()` / `mac_from_hardware_seed()` 移植到 ath11k：

- `ath11k_mac_addr_generated()`：识别 `00:03:7f` 生成地址。
- `ath11k_mac_derive_from_cpuid()`：种子取 SMEM socinfo 的串号
  （`SMEM_HW_SW_BUILD_ID`，QFPROM 出厂数据，即 `/sys/devices/soc0/serial_number`
  的值；0 / 全 1 视为未烧录或 secure-blocked，放弃派生）。按 q8b 配方：FNV
  `× 0x100000001b3` 混入 PCIe bus/dev/fn，splitmix64 加盐 `0x51423842574c414e`，
  取低 6 字节，`mac[0] = (mac[0] & 0xfc) | 0x02`（本地管理 + 单播，bit1 已置位，
  天然不可能是 `00:03:7f`）。**不含 BAR 地址**（stop/start 会挪 BAR）。
- 挂钩点在 `ath11k_mac_register()` 的 `device_get_mac_address()` 之后：仅当
  **DT 没给 MAC 且固件报的是生成地址**时才替换（真模块地址、显式
  `local-mac-address` 仍然优先）；多 pdev 沿用原有 `mac_addr[4] += i`。
- 依赖 `CONFIG_QCOM_SMEM=y`（Debian arm64 配置本来就是 =y）；`=n` 时编译为空实现，
  不影响其它平台。`qcom_smem_get` 是 `EXPORT_SYMBOL_GPL`，ath11k 的
  `Dual BSD/GPL` license 可调用。

### 为什么不在 DTS 写 `local-mac-address`

`wifi@0` 写死地址会让**所有 TW220 互撞同一个 MAC**；cpuid 派生按整机唯一。
q8b 文档明确警告过未烧录模块在 PCI identity 上碰撞的问题。

### 验证

- 派生算法用 Python 对拍（同常数），产出满足本地管理 / 单播 / 确定性，且与 q8b
  一字不差地共用 mix64 与盐值。
- 容器内（ubuntu:24.04 arm64, gcc 13.3）用 `out/config-7.2.12-arm64` 跑
  `modules_prepare` + ath11k 模块编译：**mac.c 零警告通过编译**；MODPOST 报
  unresolved 是部分构建无 `Module.symvers` 的预期现象，完整 VM 构建可解析。

### 重建与部署

1. VM 内增量构建：`bash -lc 'JOBS=7 bash ~/work/tw220/kernel/build-scripts/build.sh'`
   （ath11k 是 `CONFIG_ATH11K_PCI=m`，只需重出 modules 包）。
2. **签名规则**：模块必须带 kbuild 生成的内核签名（`CONFIG_MODULE_SIG_ALL=y`，
   密钥在 `kbuild/certs/signing_key.pem`，设备 MOK 已信任）。TW220 走 shim/MOK 的
   Secure Boot 启动，`CONFIG_LOCK_DOWN_IN_EFI_SECURE_BOOT=y` 使内核处于 lockdown
   integrity 模式，**未签名模块直接拒载**（2026-11-12 实机教训：手动 `xz -c` 替换的
   `ath11k.ko.xz` 加载失败，依赖它的 `ath11k_pci.ko` 连带起不来）。签名/压缩/depmod
   只能由 `modules_install` 完成；**不要再用 sign-file 手动签单个模块再拷贝**（已废弃，
   不稳定）。部署走 **staging + 增量**两步：

   ```bash
   # ① 全量装到 VM 本地 staging（只在 kbuild 变化/首次时跑一次；1.3GB，本地盘约 8s）
   sudo make -C /var/tmp/linux-7.2.12 O=/var/tmp/kbuild ARCH=arm64 \
        INSTALL_MOD_PATH=/var/tmp/modstage modules_install
   # （staging 已存在于 /var/tmp/modstage，2026-11-12 从已部署盘复制建立）

   # ② 目标盘挂上后，增量同步 + 目标侧 depmod（只传差异，秒级）
   sudo mount /dev/sda5 /mnt/j11        # TW220ROOT 分区
   sudo rsync -a /var/tmp/modstage/usr/lib/modules/7.2.12/ \
        /mnt/j11/usr/lib/modules/7.2.12/
   sudo depmod -b /mnt/j11 7.2.12
   sudo umount /mnt/j11
   ```

   ⚠️ 不加 `--delete`；staging 里的模块是 `modules_install` 时签好名/压好 xz 的成品，
   rsync 原样搬运，签名链路不经过任何手工步骤。
3. 重启后验证（ath11k）：`dmesg | grep -i ath11k | grep -i mac` 应出现
   `firmware MAC 00:03:7f:* is generated; using derived 02:xx:…`，
   `cat /sys/class/net/wlan0/address` 跨重启不变。

## 2026-11-12：触摸屏驱动接入（Goodix GT9916，SPI）

### 硬件与既有条件（来自 q8b 项目调研 + 社区 DTS，无新改动）

- 触摸 IC：**Goodix GT9916**（汇顶 Berlin 系列），Windows 侧驱动 `GTBerlinB`
  （ACPI `\GXTS7986`，HID-over-SPI）。
- 接口：**spi22**（`spi22_default` pinctrl），IRQ tlmm175（LEVEL_LOW）、reset tlmm99、
  vddio tlmm90（1.8V）、avdd tlmm56（3.3V）——DTS 节点取自社区
  `robo-kala-ntmer-tw220/devicetree/003` 补丁，**早已在源码树和 ESP 的 DTB 里**
  （`strings ESP的dtb | grep goodix,gt9916` 已验证）。
- ⚠️ 别混淆：MateBook E Go 的触摸是 **Himax HX83121A + gpio174 模式选择脚**，
  那套结论（含 EGoTouchRev 驱动）**不适用于 TW220**；TW220 用主线
  `goodix_berlin` 驱动（`goodix_berlin_core.c` + `goodix_berlin_spi.c`），
  **不需要任何固件文件**（驱动 probe 时从芯片读版本/配置，无 request_firmware）。

### 本轮改动（仅内核 config，Image/DTB/ESP 零变化）

| 符号 | 改前 | 改后 |
|---|---|---|
| `CONFIG_TOUCHSCREEN_GOODIX_BERLIN_CORE` | 未设 | **m**（被 SPI 选中） |
| `CONFIG_TOUCHSCREEN_GOODIX_BERLIN_SPI` | not set | **m** |

这就是触摸一直不工作的全部原因：DTS 节点在、DTB 在，但驱动从来没编出来。
`kbuild/out` 出 `goodix_berlin_core.ko.xz`（117KB）+ `goodix_berlin_spi.ko.xz`（91KB），
已随全量 `modules_install` 部署上盘（签名/压缩/depmod/alias 全部验证：
`modules.alias` 含 `spi:gt9916` 与 `of:N*T*Cgoodix,gt9916`，
`modules.dep` 含 `spi.ko.xz: core.ko.xz` 依赖行）。

### 开机后验证（设备未在线，本轮只完成盘上部署）

```bash
# udev coldplug 应自动加载；手动兜底：
modprobe goodix_berlin_spi
dmesg | grep -iE "goodix|touchscreen"     # 驱动成功时安静，失败才有 dev_err
grep -A 6 Goodix /proc/bus/input/devices  # 应出现 Name="Goodix Berlin ..." 的 event 设备
grep tlmm /proc/interrupts | grep 175     # 手指触摸时中断计数应增长
# 桌面验证：X(libinput) 应自动接管，手指移动光标即通
```

排查锚点：probe 失败先看 dmesg 里 `goodix_berlin` 的报错（read_version 校验错 →
SPI 通信/复位时序问题；vddio/avdd enable 失败 → regulator-fixed 链路问题）；
模块加载被拒（key rejected）→ 签名/lockdown 问题，见上文部署 SOP。

## 2026-11-12：PMIC 电源管理线（pmic-glink/电池/UCSI）——根因与修复

### 依赖链（读驱动源码得出，全部有出处）

TW220 的电池/充电状态/Type-C 电源角色全部走一条链，任何一环断，`/sys/class/power_supply` 就是空的：

```
电池/UCSI/altmode 客户端 (battmgr=m / ucsi_glink=y)
  ← pmic_glink (=y, sc8280xp 数据: 三客户端全开)
      ← rpmsg 通道 "PMIC_RTR_ADSP_APPS"（ADSP 起来后经 glink-smem/IPCC 边出现）
      ← PDR 定位 "msm/adsp/charger_pd"（servloc 服务也在 ADSP 上，经 QRTR/QMI 查询）
          ← ADSP remoteproc 引导（qcom_q6v5_pas=m，udev 加载；固件 Ntmer/tw220/qcadsp8280.mbn）
```

### 「failed to initialize pdr」的历史记录：initramfs 时代产物,不是当前问题

`QCOM_PMIC_GLINK=y` 内建 probe 时确实存在"rootfs 未挂载则 QRTR 模块无法自动加载"的时序隐患
（`pdr_handle_alloc()` 建 AF_QIPCRTR 套接字时触发 `request_module("net-pf-42")`）,
deploy/README §11 记的那条 pdr 报错来自 initramfs 三屏诊断时代（那时没有 modprobe）。
**当前 rootfs 启动下实测 pmic_glink probe 成功**（`qcom-battmgr-{bat,ac,usb,wls}` 四个 sysfs
设备都在）——delayed probe 重试晚于 rootfs 挂载,模块自动加载来得及。
稳妥起见仍把 `QRTR`/`QRTR_SMD` 改成了内建（`deploy/out/Image.qrtr-builtin`,
45,166,760 B, sha256 `1dac0c8b…`, MOK 已签；同时含面板连续时钟改动 9cce7de）,消除这类隐患,
但它**不是**电池不通的修复。顺带排除的方案:pmic_glink 改 =m——不行,源码没有
`MODULE_DEVICE_TABLE(of,...)`,udev 不会自动加载,还得改源码。

### 真正的根因（2026-11-12 实机取证）：ADSP 固件从未部署

设备上 `/lib/firmware/qcom/sc8280xp/Ntmer/tw220/` 只有 GPU 的 14KB ZAP
（`qcdxkmsuc8280.mbn`）,ADSP/CDSP/SLPI 固件一个都不在：

```
remoteproc remoteproc1: firmware: failed to load qcom/sc8280xp/Ntmer/tw220/qcadsp8280.mbn (-2)
→ adsp/cdsp/slpi 全部 offline
→ pmic_glink 没有 ept、PDR 查不到 msm/adsp/charger_pd
→ battmgr 四个 power_supply 节点存在但所有读取 -EAGAIN, /sys/class/typec 为空
```

即:链条的前半段（probe/注册）都通了,断在"ADSP 上的固件服务不存在"。

### 跨 OEM 固件实验（已做,结论:被拒）

X13s（LENOVO/21BX）的 `qcadsp8280.mbn` 放进 Ntmer/tw220 路径后运行时启动 ADSP
（`echo start > remoteproc1/state`,无需重启）:

```
qcom_q6v5_pas 3000000.remoteproc: error -22 initializing firmware qcom/sc8280xp/Ntmer/tw220/qcadsp8280.mbn
remoteproc remoteproc1: Boot failed: -22
```

**PAS 认证被拒**（SCM 层 -EINVAL）:各 OEM 签名密钥不同,8cx Gen3 平板/笔电固件不可互换。
X13s/Q8B 固件副本已于 2026-11-16 移出仓库（`firmware/qcom/sc8280xp/{LENOVO,radxa}/` 不再存在，
需要时从 upstream linux-firmware 取）；设备上残留的 `NOTE-qcadsp-is-x13s.txt` 保留结论即可,
后人不必重试。cdsp/slpi/vss 是同一签名字族,同样别再试 X13s 版。

### 剩余关键路径:拿到 TW220 自家的 Ntmer/tw220 固件族

`qcadsp8280.mbn`（电池/充电/UCSI/altmode/音频全在它身后）、`qccdsp8280.mbn`、
`qcslpi8280.mbn`、`qcvss8280.mbn`。来源只有两条:

1. **从带 Windows 的 TW220 提取**:Windows DriverStore / FirmwareUpdate 包里带
   `qcadsp8280*.mbn` 一族（社区 DTS 作者 miasvanklei 即此来源）。本机 Windows 已删,需要
   另一台 TW220 或拿到过备份的人。
2. **向社区索取**:GitHub `miasvanklei/robo-kala-ntmer-tw220` 留 issue 求固件,或请其
   上游到 linux-firmware（radxa dragon-q8b 已有先例——上游路径 `qcom/sc8280xp/radxa/`）。

固件到手后:`cp` 进设备 `/lib/firmware/qcom/sc8280xp/Ntmer/tw220/`（文件名必须与 DTS
firmware-name 一致）→ 重启（或 `echo start > remoteprocN/state` 逐个试）→ 验证顺序:
adsp `state=running` → dmesg 无 auth 报错 → `cat /sys/class/power_supply/qcom-battmgr-bat/capacity`
有真实数值 → `ls /sys/class/typec/` 出现端口 → 音频线（audioreach topology,固件包里的
`audioreach-tplg.bin` 已备在 firmware 的 X13s 目录,到时同样按 Ntmer 路径放置试）。

### 本轮结论一行

电池/Type-C 不通的根因是 **ADSP 固件缺失**,不是驱动或 config 问题;驱动侧一切健康
（pmic_glink/battmgr/q6v5_pas 全部正常 probe）。块头在固件获取,不在内核。

### 外围排查补充（同日,均为排除项/预部署）

- **SPMI 直读电量计替代:不存在**。主线没有 qcom_fg 一类的 PM8350 燃料计驱动
  （power/supply 下只有 battmgr/smbb/smbx），8cx Gen3 笔电的电量/充电全部由 ADSP 固件管理,
  没有绕过路径。
- **本地盘取证:无果**。sda4（8G）已被格式化为空 ext3（PARTLABEL=EWOKOS）,NTFS 残留已消失;
  sda3 是 1G WinRE,无 DriverStore。本机再无固件来源,只剩社区渠道
  （见 `deploy/FIRMWARE-REQUEST.md`,含 GitHub issue 与 Reddit 文案）。
- **音频预部署已完成准备并写好脚本**:
  - 拓扑加载路径（`sound/soc/qcom/qdsp6/topology.c:audioreach_tplg_init`）=
    `qcom/<driver_name>/<card_name>-tplg.bin` = **`qcom/sc8280xp/SC8280XP-NTMER-TW220-tplg.bin`**
    （driver_name="sc8280xp" 来自 compatible 匹配数据,card_name=DTS model）。
  - **X13s 的 `audioreach-tplg.bin` 可直接复用**:TW220 的 `SC8280XP-NTMER-TW220.m4` 与
    X13s 图完全同构（WSA RX0/VA TX0/MultiMedia1-2、IID 一致）,且拓扑是发给运行中 ADSP 的
    数据,**不过 PAS 认证**（认证失败的只有 .mbn 固件本身）。
  - UCM:robo-kala 的 `NTMER-TW220-HiFi.conf` 就是 X13s 官方 HiFi 改名版（文件头还写着
    LenovoX13s）,配套 `conf.d/sc8280xp/SC8280XP-NTMER-TW220.conf`。
  - 脚本:`deploy/build-scripts/deploy-pm-audio.sh <ip>`（推拓扑+UCM 就位）、
    `deploy/build-scripts/check-pm.sh <ip>`（REMOTEPROC/BATTERY/TYPEC/AUDIO/GLINK 五段验证,
    ADSP 在线后跑）。
- **注意**:设备当前 USB 盒路径启动,盘在机器里认成 `/dev/sda`（非 nvme0n1）——NVMe 内装通路
  仍未验证;部署脚本如需操作分区,先 `ls /dev/` 确认盘名。

### 2026-11-12 追加:WiFi 驱动「加载不完」的两次实锤(热重启陷阱 + modules.builtin 滞后)

设备固件误删风波后的现象:ath11k_pci 正常 probe、MHI "Wait for device to enter SBL or
Mission mode" 后**永远无下文**(chip_id/fw_version 从不出现,更没有 wlan0)。journal 全量对账
(20 次 boot 的内核版本 × fw-2 失败次数 × fw_version × dup-symbol × wlan 矩阵)结论:

1. **固件集本身从来不需要 `firmware-2.bin`**:历史全部成功 boot 的特征都是
   `fw-2 -2 ×1 → amss.bin 回退 → chip_id → fw_version → wlP6p1s0 renamed`。
   fw-2 缺失是无害常量,不是回归项。盘上 ath11k 四件套 md5 与 ewokos 母本
   (`~/work/ewokos/machines/qcom/8gen3/firmware/ath11k/`)逐一一致。
2. **真根因 = 热重启陷阱**:误删固件后走的是 reboot,WCN6855 卡**从未断电**
   (vreg_wlan 仍在),上一轮会话的 AMSS 残留状态让下次开机 BHI 交接失效,
   卡停在 PBL,MHI 等到天荒地老。冷启动(完全断电 30s 以上再开机)即恢复。
   以后 WiFi 突然全挂、日志卡在 SBL wait 时,先冷启动再谈别的。
3. **次生雷已拆**:ESP 换 QRTR 内建内核后,`modules.builtin` 还是 QRTR=m 时代生成的,
   udev 走依赖链试图加载 `qrtr.ko` → `exports duplicate symbol (owned by kernel)` →
   `qrtr_mhi` 连带装不上 → 即使 AMSS 起来 QMI 也是死的。已把 kbuild 的
   `modules.builtin(.modinfo)` 同步到盘上 `/usr/lib/modules/7.2.12/`
   (qrtr/qrtr-smd 标记内建,kmod 不再碰 qrtr.ko)。若日后回退 QRTR=m 内核,
   需重新跑一次 modules_install 让这两个文件再生。

### 2026-11-12 晚:QRTR/QRTR_SMD 按决定回退 =m

应用户决定,`CONFIG_QRTR`/`CONFIG_QRTR_SMD` 回退 `=m`(`QRTR_MHI` 本就是 m):

- 新 Image:`deploy/out/Image.qrtr-m-revert`(#35,17:05 编译,45,160,960 B,
  sha256 `3cb1808f…`,MOK 已签),已刷 ESP。验证:Image 内
  `qrtr_ns_worker`/`qrtr_endpoint_post`/`af_qrtr` 符号 0 命中(内建确认移除)。
- 并行显示任务的 #34 Image 已备份:`deploy/out/Image.parallel34-backup`
  (sha256 `47b54b61…`)。注意其面板/显示改动基于同一 VM 源码树,revert 版
  显示行为与之一致(连续时钟等),仅 qrtr 配置不同。
- 盘上 `/usr/lib/modules/7.2.12/` 的 `modules.builtin(.modinfo)` 已回退
  (qrtr 不再标记内建),qrtr.ko/qrtr-smd.ko/qrtr-mhi.ko 三件签名完好,
  modules.dep 依赖链原样——udev 将按模块正常加载 qrtr → qrtr-mhi。
- **回退的代价(接受)**:pmic-glink 内建 probe 的 QRTR 可用性重新依赖
  deferred probe 把 probe 推迟到 rootfs 挂载之后——当前无 initramfs 主路径
  实证一直如此;initramfs 时代 `failed to initialize pdr` 的失败模式只在
  无 modprobe 的环境下复现过。若未来引入 initramfs 主路径或再遇
  `failed to initialize pdr`,先把 QRTR 改回 `=y`。
- **协同警告**:`/var/tmp/kbuild` 是显示/电源两条任务线共用的构建树
  (今天 #28-#35 的交替产出即证据)。并发 make 会互相踩(本轮遇到过一次
  瞬态 Error 2)——两条线同时构建前先协调,或各自分树。

## 2026-11-15：充电/电量线重启——固件来源穷举与 radxa 实验准备

用户报「充电状态、电量显示不正常」,即 11-12 定位的 ADSP 固件缺失根因未变
(battmgr 节点在、读取全 -EAGAIN)。本轮把**所有公开固件来源穷举了一遍**:

| 来源 | 结果 |
|---|---|
| 上游 linux-firmware `qcom/sc8280xp/` | 仍只有 LENOVO/21BX 与 radxa/dragon-q8b,**无 Ntmer** |
| `andritolion/RoboAndKala_FirmwareUpdates`(q8b 对比文档线索) | 只有 NTM Manager(键盘坞管理)与 TP 触摸驱动,**无高通子系统固件** |
| `miasvanklei` 全部仓库 | 无固件仓库;其 README 标 **Charge/Audio works、slpi loads**——作者手里有能过 PAS 的固件但未公开(最后推送 2026-02-26) |
| 本机 UEFI 胶囊 `disk-backup/sb-critical/Persisted_Capsules.bin`(70MB) | 扫 ELF 魔数与 adsp/cdsp/slpi 字符串全 0 命中——胶囊只含引导固件,无 ADSP |
| EwokOS 树(`~/work/ewokos`) | 只有 CDSP(radxa 版,`machines/qcom/8gen3/firmware/npu/` 与 `.tmp/npu/fw/`)、GPU ZAP、WiFi;**无 ADSP** |

**关键遗漏发现:radxa/dragon-q8b 的 ADSP 从未在 TW220 上试过**。11-12 的
「OEM 签名不互认」结论只来自 X13s 一次实验;radxa 是另一位 OEM,值得一次
廉价判决性实验(运行时 start,无需重启,失败即回滚)。

- 已下载:`firmware/qcom/sc8280xp/radxa/dragon-q8b/qcadsp8280.mbn`
  (14,668,364 B,ELF 32-bit DSP6,sha256 `dee099c47bbf3e2b477200d541832cc251b532b8b55517a85de7154bf80cb2b8`,
  源 `radxa-pkg/radxa-firmware` main)。
- 实验脚本:`deploy/build-scripts/adsp-radxa-experiment.sh <ip>`——推送→放
  DTS 路径(`Ntmer/tw220/qcadsp8280.mbn`,已核对 DTS `&remoteproc_adsp`)→
  运行时 start→dmesg/battmgr/typec 取证;**PAS 拒则自动删文件留 NOTE 回滚**。
- 风险预期:Q8B 是开发板(可能无电池),其 ADSP 即使过 PAS,battmgr 服务也
  未必带 TW220 的电池/充电器配置——但 UCSI 服务应在,任何部分成功都是进展。
- **实验已做(2026-11-15 真机 .66):radxa 版同样被 PAS 拒**——
  `qcom_q6v5_pas 3000000.remoteproc: error -22 initializing firmware …qcadsp8280.mbn`
  → `Boot failed: -22`,与 X13s 完全一致。已回滚(删文件、留
  `NOTE-firmware-experiments.txt`)。
- 固件来源继续穷举(均无果):Microsoft Update Catalog 搜 Ntmer/SC8280XP 零结果;
  NTM Manager updater 内嵌 URL 取证被本地安全策略拦(下载 .exe 禁止)。

### 2026-11-15 签名 vs 版本排查(修正「只认 Ntmer 自家生产签名」的过早结论)

用户质疑:TW220 是 ODM 设备,理论上亦用高通**测试公钥**,不会自实现生产密钥。
据此重查 -22 究竟是**签名(根密钥)**还是**版本(OEM_ID/SW_ID)**,取证如下:

1. **拒绝阶段**:`-22` 出自 `mdt_loader.c:274 qcom_scm_pas_init_image()`——TZ
   校验 metadata/证书链阶段,**早于** mem_setup 与 auth_and_reset。设备走
   ARM_64 SMC,`qcom_scm.c:718 return ret ? : res.result[0]` 把 TZ PIL 裁决
   原值直传,故 -22 是 TZ 的拒绝码,非 SMC/hypervisor 层错误。
2. **证书链解析**(`.buildlog/parse_mdt_certs.py`,自写 ASN.1 walker):
   X13s 与 radxa ADSP **都是高通测试密钥签名**,但根不同——
   | 固件 | 根 CA | 类型 |
   |---|---|---|
   | X13s ADSP | SecTools Test User Root CA / General Use Test Key (OEM) | 测试根 |
   | radxa ADSP | Generated Test Root CA / General Use Test Key (testing only) | 另一测试根 |
   | X13s GPU zap | QMC Attestation Root CA 4 / Qualcomm Cryptographic Ops | 生产 attestation 根 |
   证书链内**无** Qualcomm HW_ID/OEM_ID/SW_ID 自定义 OID(仅标准 X.509:
   keyUsage/codeSigning EKU/basicConstraints),版本/OEM 身份只能在 hash 段头。
3. **hash 段头逐字节比对**:X13s 与 radxa ADSP 的 hash 段**公共头(前 0x40
   字节)完全相同**(版本/OEM 身份字段一致),0x40 起才不同(各段 SHA-384 哈希
   与证书链)。二者版本/OEM 头相同、却分属 Lenovo/Radxa 两 OEM 且**在各自原厂
   设备主线都能过 PAS**(linux-firmware 在用)→ **版本/OEM_ID/SW_ID 不是逐设备
   判别项**;真正随设备变化、且与「能否过 PAS」相关的是**证书根**(OEM 根密钥
   哈希 fuse)。GPU zap 用第三套(生产)根,佐证不同 pas_id 信任锚不同。
4. **结论(证据支持,非定论)**:TW220 拒 X13s/radxa 属**根密钥不匹配(签名类)**,
   **而非版本**。且**不必是生产密钥**——TW220 完全可能信任**另一套测试根**
   (与用户「ODM 也用测试公钥」一致)。反推:若 TW220 确为测试 fuse,反回滚
   SW_ID 通常不启用,「版本拒绝」反而更不可能。
5. **定论受阻**:需 fuse 根哈希或一份已知能过的 Ntmer 固件,二者当前都拿不到——
   **QFPROM nvmem 只读也会挂起 SSH 并触发 watchdog 重启**(实测 uptime 归零,
   危险,勿再读;根密钥区大概率 TZ 保护且不在暴露的 0x3000 内);设备已全盘
   Linux 化,RECOVERY(本项目离线恢复)/EWOKOS/ROOT 均**无 Ntmer 原厂 ADSP**。
   解析脚本与取证留存 `.buildlog/parse_mdt_certs.py`、设备 NOTE。

### 2026-11-15 关键旁证:EwokOS powerd 已实机划定 SPMI 直读边界

`~/work/ewokos/machines/qcom/8gen3/3rd/robokala/drivers/powerd/`(用户自研,
已上机验证)给出权威结论,修正本 README 早前「SPMI 直读不存在」的笼统说法:

| 量 | 能否脱离 ADSP | 实证 |
|---|---|---|
| **充电状态** | **能**(SPMI observer 只读) | CHGR 外设 0x15 reg 0x06 bits[2:0];有线充电器在 SID10(apid 367/473),插电读 0x02=FULL_CHARGE |
| **电池在位** | **能**(SPMI observer 只读) | BATIF 0x48 reg 0x10 @SID2(apid 124),present=!(bit4\|bit5) |
| **电量 capacity** | **不能** | FG 0x40 SOC/VOLT 开机全 0(boot 固件从未使能);使能需写 FG,**而写电池 PMIC 已两次实机冻结整板**(FG@SID1/ADC5@SID8 写即 wedge SPMI→SoC,需断电) |

即:**充电状态/电池在位可在 Linux 无 ADSP 下复刻**(只读 SPMI,安全);
**真实电量必须 ADSP**(与 battmgr 结论一致)。SPMI arbiter v5 窗口
core 0x0c440000 / cfg 0x0c40a000 / obs 0x0e600000,APID map 每次开机由
boot 固件重排,必须运行时枚举。powerd 严格只读、无写路径。

### 2026-11-16：Linux 侧直读 PMIC 复现——regmap debugfs 路径,FG 休眠定论

用户要求「尝试直接读取 pmic 获取电量」。本轮在 Linux(7.2.12, .66)上复刻,
**结论与 powerd 一致:FG 休眠,只读拿不到电量;电池在位可读**。

- **/dev/mem 路线被堵**:CONFIG_IO_STRICT_DEVMEM 生效,arbiter obs/cfg 窗口
  已被 `c440000.spmi` 认领,mmap EPERM;设备无 gcc/make、build 符号链接悬空,
  模块路线也不通(需回 VM kbuild 交叉编)。
- **可行路径 = 内核自己的 regmap debugfs**(零新代码、纯只读、走内核 SPMI
  owner 通道,与 regulator 日常读同路径):DT 声明了 SID0-4 五颗 PMIC
  (`0-00`..`0-04`,qcom-spmi-pmic,regmap 16bit reg/8bit val/max 0xffff)。
  `/sys/kernel/debug/regmap/0-0X/registers` 每行定长 9 字节("xxxx: xx\n"),
  **`seek(reg*9)` 即可定点读**,无需全量 65k dump。脚本留存
  `.buildlog/regmap-fg-dump.py`(observer 版 `.buildlog/spmi-batt-probe.py`
  因 DEVMEM 被堵未用)。
- **实测**(2026-11-16,插电):
  | 量 | 结果 |
  |---|---|
  | 电池在位 | **可读**:BATIF@SID2 `0x4810=0x00`(bit4/5 清)=present |
  | FG SOC/VOLT | SID1(pm8350)/SID3(pm8350b) `0x4009/0x400a` 全 0;0x4000-0x40ff 全 dump 非零字节仅 0x4004/05(14/20 版本)、0x4008(c0)、0x4044/46(80)、0x40d1/d8/da、0x40f0/f1,**6 秒两读逐字节不变**=配置默认值,无活体测量 |
  | FG SRAM 旁路 | 0x4100/0x4200 读 XX(无外设),不存在 |
  | BCL@SID3 0x3600 | 外设在(type 0x47),状态全 0=休眠 |
  | ADC7@SID0 0x3100 | **活的**(boot 固件使能:STATUS1 EOC=1、EN_CTL1=1、DATA0=0x238c),但通道锁 die_temp(ch3);换通道需写 ADC=禁区 |
  | 充电状态 | 活充电器 SID10 **不在 Linux DT**(仅 SID0-4),regmap 够不着;SID1/3 的 0x15 读 state 0(未接线)。充电状态仍只有 EwokOS observer 路径可读 |
- **定论**:Linux 无 ADSP 下只读 PMIC 能拿「电池在位」,拿不到电量/充电状态;
  真实电量仍必须 Ntmer ADSP 固件(或写 FG 使能——已两次冻板,不做)。

### 2026-11-16：ACPI 路线判决——DSDT 里没有电池控制方法

用户要求「尝试走 acpi 拿电量」。TW220 原厂跑 Windows(ARM Windows 必须 ACPI),
故 UEFI 确有 ACPI 表。本轮把表读出并反编译,**结论:ACPI 不提供电量,此路不通**。

- **取表路径**(DT 启动下 Linux 不解析 ACPI,`/sys/firmware/acpi/` 为空):
  EFI systab 广告 `ACPI20=0x9e615000`(RSDP)。该址在 System RAM 内 reserved 区,
  `/dev/mem` 被 STRICT_DEVMEM 挡(EPERM)。**改走 `/proc/kcore`**(root/CAP_SYS_RAWIO,
  不受 DEVMEM 限):解析 kcore ELF 段头,线性映射段 `p_offset` 即文件偏移
  (`kc_vaddr_to_offset = VA - PAGE_OFFSET`,**不是裸 VA**;裸 VA 高位半区会被
  pread 的 `rw_verify_area` 以 EINVAL 拒),`file_off = p_offset + (pa - p_paddr)`。
  RSDP→XSDT(12 项)→各表;DSDT 由 FADT 的 X_DSDT 指向。脚本
  `.buildlog/acpi-kcore-dump.py` + `acpi-dsdt-dump.py`,表存 `.buildlog/acpi/`。
- **DSDT**(148358 B,OEM `QCOMM`,iasl 反编译 1.38MB)判决性证据:
  - **零电池**:`PNP0C0A`(电池)/`ACPI0003`(AC)/`_BST`/`_BIF`/`_BIX`/`_PSR`/
    "Battery"/`fuel|gauge|capacity|charg|VBAT|SOC` **全部 0 命中**。
  - 设备 HID 仅 ACPI0007(处理器)×8、PNP0CA1/2/3(Type-C)、QCOM0617=PEP0
    (PNP0D80 电源/热管理,方法全是 `_PSV/_TSP/_TC1`)、PNP0C0D(处理器容器)等。
  - `\_SB.ADSP` 是带 SLIMbus/音频子节点的设备;`\_SB.SPMI` 是 GeneralPurposeIo
    操作区域控制器,PMIC 外设挂其下,_DSM 全是 regulator/GPIO 配置,**无电池遥测**。
  - 244 处 PMIC / 169 QCOM / 7 ADSP / 4 SPMI,但无一处电池数据方法。
- **根因**:本平台电池/充电由 **ADSP 固件电池管理器**经 PMIC GLINK 上报
  (Windows 侧 `qcpmicapps8280.sys`,见 `deploy/out/windows-pmic/README.md`),
  ACPI 只枚举 SPMI/PMIC 硬件资源,**不实现控制方法电池**。且主线 Linux 对
  sc8280xp 仅 DT、无 ACPI 支持,即便有 _BST 也无法执行。
- **定论**:ACPI 与 SPMI 直读殊途同归——**真实电量必须 Ntmer ADSP 固件**。
  ACPI 路线排除,不再投入。

## 2026-11-15：显示加速定案——GPU kmsro 桌面 + 残影修复(009/010)；DSI1 排查穷尽；零拷贝撕裂回滚

> **本节的方案与结论已被「2026-11-20」一节取代，仅作历史留存。** DSI1 右半屏冻结和
> 「面板初始化后不亮」都已找到软件根因并修复，msm KMS 现在是默认显示路径；
> kmsro / `separate_gpu_kms=1` / EGL shim 不再部署。下面「DSI1 右半屏排查」表里
> 「slave PLL SYSMUX 证伪」「DDIC 完好,故障在 DSI1 主机侧视频」「只能靠固件逆向或示波器」
> 三条结论不成立；「只 make Image,别 make modules」的告诫也已过时（构建树不再缺 004–006）。

### 显示加速唯一可行路径：Adreno 690 render-node + Mesa kmsro

DSI1 右半屏坏(见下)→ msm KMS 显示路径堵死;日常 simpledrm 全屏但纯 CPU
(llvmpipe) 渲染。正解是**把 GPU 拆成独立 render-only 设备,绕开坏掉的显示路径**:

1. GPU 固件三件:`/lib/firmware/qcom/a660_sqe.fw`、`a660_gmu.bin`、
   `qcom/sc8280xp/Ntmer/tw220/qcdxkmsuc8280.mbn`(ZAP)。a690 用 a660 名。
2. `echo none > /sys/bus/platform/devices/ae00000.display-subsystem/driver_override`
   压住 msm 显示 master(绝不碰面板)。
3. `modprobe msm separate_gpu_kms=1` → GPU 独立 probe 成 card1/renderD128,
   simpledrm 仍是 card0。mutter 经 **kmsro** 在 card0 建 GBM renderer、实际渲染走 Adreno。

- **GPU ZAP 跨 OEM 可用**:LENOVO/21BX 的 `qcdxkmsuc8280.mbn` 在 TW220 过 PAS
  (GPU_PAS_ID 13)。与 ADSP 不同——GPU ZAP 用高通生产 attestation 根(QMC Attestation
  Root CA 4,SoC 级共享),ADSP 锁 OEM 根 fuse(故 X13s/radxa ADSP 被拒)。
- `msm.modeset=0` 没用(整模块拒载);`separate_gpu_kms=1` 才是 GPU/显示分离开关。
- **持久化**:GRUB "Linux (GPU)" 设默认(default=2,安全模式 "Linux" 留 index 1 回落),
  cmdline 加标记 `tw220.gpu=1`(仍保留 `modprobe.blacklist=msm`);`tw220-gpu.service`
  (`ConditionKernelCommandLine=tw220.gpu=1`,`Before=display-manager`)先压 override 再
  modprobe。部署脚本 `deploy/build-scripts/deploy-gpu-render.sh <ip>`(推固件+装服务+enable)。
- 实锤:`glxgears -info` 默认 `GL_RENDERER=FD690 / freedreno / GL4.6`;
  `/sys/kernel/debug/dri/128/clients` 见 gnome-shell/Xwayland。
- **坑**:gears 是几何极轻负载,kmsro 每帧把 GPU BO 拷回 simpledrm dumb buffer,拷贝开销
  主导 → llvmpipe gears FPS 反而比 FD690 高(~166 vs ~107),**不能当 GPU 加速反证**。

### 移动残影修复（009 + 010，CPU-copy 路径，无撕裂）

症状=横向细线、区域不均(有的区域一点没有、有的很多)=陈旧 cache line。两根因:

- **009**(`009-tw220-sysfb-prepare-fb-fence.patch`):simpledrm 走 shadow plane,
  `drm_sysfb_plane_helper_atomic_update()` CPU memcpy 用户 fb 进 shadow 扫描缓冲;
  `DRM_SYSFB_PLANE_HELPER_FUNCS` 缺 `.prepare_fb` → GPU 写 fence 没进 plane_state->fence
  → CPU 拷贝与 GPU kmsro blit+UCHE 写回竞态。修复=加 `.prepare_fb = drm_gem_plane_helper_prepare_fb`。
- **010**(`010-tw220-sysfb-shadow-copy-cache-sync.patch`):shmem/prime dma_buf_ops 无
  `.begin_cpu_access` → 只等 fence、不做 CPU cache 维护;非 coherent GPU(gpu@3d00000 无
  dma-coherent)写 DRAM 后 CPU 陈旧 line 被 shadow copy 读进 WC scanout,partial damage 不重拷
  → 持久。修复=shadow copy 前 resv lock 下逐页 `dma_sync_single_for_cpu(..., DMA_BIDIRECTIONAL)`。
- 客观验证(kernel #41):分钟边界时钟 bar0=19:48→bar1=19:49 正确;staleloop 全帧 12/12 diff=0。
  **残影只在 WC scanout(shadow 不暴露),dumb buffer 抓帧永远干净 → 抓帧无法检测残影,只能用户视觉 oracle**。
- 配套拦截 shim:`deploy/egl-nobufferage.c` → `/usr/lib/tw220-egl-nobufferage.so`,经
  `deploy/99-tw220-kmsro.conf` LD_PRELOAD;抹掉 buffer_age/swap_buffers_with_damage/partial_update。
  **EGL_EXTENSIONS 正确查询号 0x3055(0x3053 是 EGL_VENDOR,写错则 shim 从未生效)**。

### 全屏零拷贝直写（#42）→ 撕裂 → 回滚（本轮定案）

用户嫌 CPU shadow copy(2560×1600×4=16MB/帧 WC memcpy)不流畅 → 改 `simpledrm.c` 自定义
`simpledrm_scanout_gem`(backing pages = 固件 FB 保留页 `pfn_to_page`,KPF_RESERVED 永久保留,
free 绝不 put_page);`dumb_create` 当 pitch/size 命中固件 FB 时返回该 GEM,`atomic_update`
检测 scanout funcs 就跳过 CPU 拷贝 → GPU 直写扫描缓冲(全屏零拷贝)。

- 用户视觉 oracle=「流畅但有撕裂」→「不能接受 回滚」。撕裂=单缓冲前渲染**固有代价**
  (DPU 扫固定物理地址、无 vsync 中断可同步,msm KMS 又被 DSI1 堵死,无法双缓冲翻页)。
- **回滚**:设备 Image 恢复 **#41**(sha `361eb483`,CPU-copy+009/010,无撕裂无残影);
  源码 `simpledrm.c` 删除全部零拷贝代码(alias_scanout 字段/scanout_gem/dumb_create override/
  atomic_update wrapper/fb_phys 捕获),恢复 `DRM_GEM_SHMEM_DRIVER_OPS` 默认 dumb_create +
  `DRM_SYSFB_PLANE_HELPER_FUNCS` 默认 atomic_update;VM 编译 `simpledrm.o` 通过。
- **取舍定论**:无撕裂(#41 CPU-copy) 与 流畅(#42 零拷贝) 二者不可兼得,用户选**无撕裂优先**。
  两全(流畅+无撕裂)只能攻 DSI1 上 msm KMS 双缓冲(大工程,未做)。
- 设备备份:`/mnt/boot/linux/Image.bak-zerocopy42`(#42 sha `ca946fcf`)、
  `Image.bak-kmsro361`(#41 sha `361eb483`)。要流畅可 `cp Image.bak-zerocopy42 Image`+reboot。

### DSI1 右半屏排查——静态/动态手段全部穷尽

UEFI 全屏好;msm 接管后左半正常、右半冻结在最后一帧 UEFI 画面。全量 MMIO diff + 多轮判决性实验:

| 假说 | 实验 | 结论 |
|---|---|---|
| DSI host ctrl/PHY 模拟/lane 编程差异 | UEFI vs msm 全量 diff | 两 link 逐位对称、PHY 对齐 UEFI → **非根因** |
| slave PLL SYSMUX(0xc0→0x00) | dsi_7nm_set_usecase SLAVE 写 0xc0 | engage 实锤但**全屏黑屏**(slave bias 破坏 bonded)→ 证伪 |
| mode_select_high / CMN_CTRL_5 | 运行时参数 | UEFI 也同值照样好 → 非根因 |
| video_enable_order(slave-first) | cmdline msm.video_enable_order=1 | **全屏黑屏**(slave 需 master 时钟先跑)→ master-first 才对 |
| panel reset/DCS 干扰 | handover 参数(保留 UEFI 状态不复位) | 右仍冻 → **DDIC 完好,故障在 DSI1 主机侧视频** |
| TPG 诊断 | cmdline msm.tpg=1 | **两半全黑**(bonded 下 glitch 整个输出)→ 死路 |
| DPU 喂像素 | dump intf_1/intf_2 | intf_2(DSI1)完整 timing/fetch 使能、intf_1(DSI0)空 → DPU 正常喂 DSI1,故障在下游 |
| 水平时序不对齐 UEFI | n1_mode porches 改 htotal 1361 | 寄存器逐位 engage 但**全屏黑屏** → 证伪 |

- **DSI 6G 寄存器偏移校正**:sc8280xp 是 DSI 6G v2.5.1,`DSI_6G_REG_SHIFT=4` 作为 `.io_offset`
  加到 ctrl_base → **物理寄存器 = legacy dsi.xml 偏移 + 4**。此前「ctrl 逐位同」需用 +4 复核。
- **时序与 PLL 耦合**:UEFI{htotal 1361 + CLK_CFG0=0x31}=两半好;msm{htotal 1320 + CLK_CFG0=0x61/0xf1}
  =左好右冻;msm{htotal 1361 + CLK_CFG0=0x61/0xf1}=两半黑。改 mode.clock **不改 CLK_CFG0** →
  UEFI 时序只配 UEFI PLL,msm 算出的 slave PLL 分频不同。
- **结论**:纯动态 bonded bring-up 时序问题(静态 dump 抓不到)。剩唯一可行路=**UEFI 固件逆向
  DSI1 slave PLL 实际编程序列** 或 **硬件示波器/逻辑分析仪**(需用户资源/决策)。

### 构建/部署方法论（本轮实学）

- `panel=y` 内建 → 改 **Image**;`msm=m` → 改 **msm.ko**。当前 VM/Mac 源码树**未含 004/005/006**
  (部署的 msm.ko 有这些补丁)→ **只 `make Image`,别 `make modules`**(会重生成无补丁 msm.ko)。
- Image 签名:`sign/build-scripts/sign-efi.sh`(MOK.key/MOK.crt,sbsign+sbverify)。
  msm.ko 手动 `scripts/sign-file sha256 certs/signing_key.pem certs/signing_key.x509` +
  **`xz --check=crc32 --lzma2=dict=1MiB`**(默认 CRC64/大字典 → 内核解压报 status 6)。
- 设备现从 **NVMe** 启动:内核 `/mnt/boot/linux/Image`(nvme0n1p2),GRUB `/boot/efi/grub.cfg`(nvme0n1p1)。
- **坑**:unbind msm-mdss 触发 NULL deref(msm_gem.c:170);活体写 DSI 时钟寄存器 glitch bonded
  且写回原值不恢复;DPU raw /dev/mem 读在 simpledrm 态死机(时钟 gate,需先 bind msm);
  唯一干净恢复=reboot;oops 后 reboot 可能挂死需**物理断电**。scp 设备→Mac 会 hang(Mac→设备正常)。


## 2026-11-15：systemctl poweroff 自动重启修复（011，PSCI SYSTEM_OFF 优先）

### 现象与根因

`systemctl poweroff` 后设备自动重启。关机链取证（代码 + 真机日志）：

- arm64 EFI 启动下 `efi_poweroff_required()`（`arch/arm64/kernel/efi.c`）只要
  EFI runtime 可用就返回 true → `efi_power_off` 注册在 **SYS_OFF_PRIO_FIRMWARE+1(225)**，
  **先于** PSCI 的 legacy `pm_power_off`（SYS_OFF_PRIO_DEFAULT=0）执行。
- 即关机先调 **EFI ResetSystem(EfiResetShutdown)**；Ntmer UEFI 把 Shutdown 当**复位**
  处理 → 板子重启，PSCI SYSTEM_OFF 永远轮不到。
- 真机证据：上一 boot journal 完整走完 `systemd-poweroff.service` → sync →
  journal stopped 后设备重启（内核最后的 "Power down" 只打 console 不进 journal）；
  dmesg `PSCIv1.1 detected in firmware`。
- 排除项：`qcom,pshold` 节点 `status="reserved"`（TZ 挡访问）→ msm-poweroff 不 bind；
  qcom-pon 只管 reset reason/pwrkey，不注册 poweroff。链上只有 EFI→PSCI 两级。
- **PSCI SYSTEM_OFF 能断电已实证**：EwokOS 新增 shutdown（`system/drivers/powerd` →
  `SYS_PLATFORM_CTL(Q8B_NPU_SYS_OFF)` → 裸 SMC `0x84000008`）真机验证可断电。

### 修复（补丁 011）

`011-tw220-psci-poweroff-over-efi.patch`：`efi_poweroff_required()` 在 PSCI 存在
（`psci_ops.get_version` 非空）时返回 false → 不注册 EFI poweroff，PSCI SYSTEM_OFF
成为关断路径。胶囊更新不受影响（`efi_reboot()` 在 restart 时仍强制 capsule reset mode）。
`prepare-source.sh` 已加入 011。

### 构建与部署

- VM 增量 **只 make Image**（别 make modules——VM 树无 004/005/006，会重生成无补丁
  msm.ko）；MOK 签名 `sign-efi.sh`。产物 **Image #45**（2026-11-15 22:43 build，
  unsigned sha `11dc0a7a…`，signed sha `65f209af…`，45,162,664 B）=
  `deploy/out/Image.poweroff.signed`。内容 = #41(009/010 残影修复、无撕裂) + 011。
- 部署脚本 `deploy/build-scripts/deploy-poweroff-fix.sh <ip>`：**sshpass + xz 压缩**
  （45MB→11MB）推送 → 设备解压校验 → 备份 `Image.bak-pre-poweroff`(=361eb483 #41) →
  装 `/mnt/boot/linux/Image`。**坑：expect+scp 会挂死**（密码提示后不传输、静默超时，
  脚本误报成功）；sshpass+scp 与 expect+ssh 命令通道正常。
- 验证：reboot 进 #45（/proc/version 22:43:51、Image sha 匹配、tw220-gpu.service
  active、card0/1/renderD128 齐）→ `systemctl poweroff` → 设备断电保持（宿主侧观察到
  静默窗口），**用户视觉确认断电、按电源键恢复** → 修复成立。reboot 路径未动
  （EFI restart 优先级不变），此前 reboot 进 #45 已验证无回归。
- 注意：关机流程约 2 分钟才断电（服务停止阶段 ping 仍通，属 systemd 停服务耗时，
  非内核问题）；断电后 ping 静默才是判据，WiFi 几分钟一掉会干扰 ping 判读，
  最终以用户视觉 oracle 为准。


## 2026-11-20：msm KMS 直驱内屏——右半屏冻结与「面板初始化后不亮」两个根因修复

此前显示走「simpledrm + `separate_gpu_kms=1` render-only GPU + Mesa kmsro CPU 拷贝」，是为了绕开
两个问题。两个都是软件问题，现已修复，**默认路径改为真 msm KMS**（DPU + 双 DSI + Sharp N1 面板，
GPU 与显示同一个 DRM 设备，桌面零拷贝 scanout）。

### 问题 1：只接管 DPU+DSI（不碰面板初始化）→ 左半正常、右半冻结

- **根因**：`dsi_7nm_phy_enable()`（`drivers/gpu/drm/msm/dsi/phy/dsi_phy_7nm.c`）为了让 PLL bias
  常开，直接预置 `pll->pll_enable_cnt = 1`。于是之后每一次 `dsi_pll_enable_pll_bias()` 都走
  `if (pll->pll_enable_cnt++) return` 的早退分支，**`PLL_SYSTEM_MUXES = 0xc0` 这一写永远不会发生**。
  bonded 双 DSI 下从机 PHY（DSI1）的时钟取自主机 PLL，实测 mux 为 `00` 时右半屏收不到流。
- **修复**（`kernel-patchs/0010`，= `kernel/patches/013`）：在 phy enable 里预置引用计数的同一处
  补写 `writel(0xc0, phy->pll_base + REG_DSI_7nm_PHY_PLL_SYSTEM_MUXES)`。改动在 **msm.ko**。
- **对照实验**（面板保持 UEFI 状态不复位，文本模式加载 msm，屏上画测试图，用户目视）：

  | 状态 | 主 PHY | 从 PHY | 屏幕 |
  |---|---|---|---|
  | 原始驱动 | `SYSTEM_MUXES=00` | `SYSTEM_MUXES=00` | 右半冻结 |
  | 补写 mux | `SYSTEM_MUXES=c0` | `SYSTEM_MUXES=c0` | 两半都实时，图案对齐 |

- 11-15 一节里「slave PLL SYSMUX 写 0xc0 → 全屏黑屏 → 证伪」的结论不成立：那轮实验是带完整面板
  初始化跑的，很可能撞上的是下面的问题 2，而不是 SYSMUX 本身。

### 问题 2：走完整面板初始化 → 全黑

- **根因**：`blen`（pmc8280_1 gpio8，厂商 XML 里的 `DSI_PANEL_MODE_SELECT`）和 `blreg`（gpio9）名字像
  背光，实际是 **DDIC 的供电使能**。旧驱动 probe 时把两者拉低，`n1_prepare()` 发 DCS 初始化表之前
  又拉低 `blreg`，整张表发给了一颗没上电的 DDIC。
- **修复**（`kernel-patchs/0003`，面板驱动 `panel-sharp-n1-rm69380.c`，**内建在 Image 里**）：
  `n1_prepare()` 顺序改为 blen/blreg 拉高 → 20 ms → avdd → 15 ms → avee → 5 ms → reset → DCS 初始化，
  之后一直保持，背光回调不再碰 `blreg`；亮度寄存器是 11 位（`N1_MAX_BRIGHTNESS 2047`，旧驱动按
  6000 标度是错的）。
  排查用的 `handover` / `mode_select_high` 模块参数与调试打印已删除，只留 `continuous_clock`。
- **证据**（经 DSI 回读 DDIC 寄存器）：
  - 拉低 `blreg` 或 `blen` 任一根，DDIC 立刻不应答，恢复后是上电默认值（`0a=08 54=20`）；
    `avdd` / `avee` 拉低无影响。
  - 旧驱动实跑：日志有 "DCS init complete"，回读却是 `0a=08 0f=00`，初始化没生效。
  - 正确顺序从完全断电冷启动：回读 `0a=9c 0f=f0 05=00 54=28`。
  - 发光的旁证：全屏白 + 最大亮度 6 分钟，5 路板载 NTC 升 2.1–3.6 K，关显示后回落（3 个周期一致）。
  - 新驱动（Image #47）冷启动后用户目视「正常」。

### 现行启动链

- cmdline 仍带 `modprobe.blacklist=msm`；`deploy/tw220-gpu.service` 在 `display-manager` 之前
  `modprobe msm`，等 `/sys/class/drm/card*-DSI-1` 出现再放行（面板要等第二个 DSI host 注册后才
  probe）。不再压 `display-subsystem` 的 `driver_override`，不再带 `separate_gpu_kms=1`。
- 接管成功的标志：`/proc/fb` = `0 msmdrmfb`；`/sys/class/drm` 有 `card1`、`card1-DSI-1`、`renderD128`。
- 已退役（仓库里留作历史，不再部署）：`deploy/99-tw220-kmsro.conf`、`deploy/egl-nobufferage.c`。
  设备上旧的 `/etc/environment.d/99-tw220-kmsro.conf` 被部署脚本改名为 `.disabled-kms`。
- `kernel-patchs/0005`（sysfb fence + cache sync，原 009/010）仍在序列里：simpledrm 现在只负责
  msm 加载前的早期画面和服务失败时的兜底。

### 构建与部署

- **Image 与 msm.ko 必须成对更新**：面板修复在 Image，PHY 修复在 msm.ko，只换一个会回到半屏冻结
  或全黑。`deploy-gpu-render.sh` 会拒绝往还带 `mode_select_high` 参数的旧内核上部署。
- 产物：**Image #47**（`#47 SMP PREEMPT Fri Nov 20 06:46:11 CST 2026`，MOK 签名后 sha256
  `317e06e8…`，`deploy/out/Image.kms47.signed`）；`msm.ko.xz`（sha256 `2415f966…`，
  `deploy/out/msm-sysmux-minfix.ko.xz`）。dtb 未变。
- 构建树 = 原始 7.2.12 + `kernel-patchs/series`，不再混有 004–006 实验补丁，
  「只 make Image、别 make modules」的旧告诫作废。签名与 xz 参数不变（见 11-15 一节）。
- 部署入口：`deploy/build-scripts/deploy-gpu-render.sh <ip>`（固件 + 服务），
  `deploy/build-scripts/make-update-package.sh`（离线更新包：Image + msm.ko.xz + dtb + GRUB 菜单 + 服务）。
- 设备上留的回滚副本：`/mnt/boot/linux/Image.bak-pre-panelpwr`（#45）、
  `msm.ko.xz.bak-pre-012`（旧 msm.ko，与 #45 配对）、`/etc/systemd/system/tw220-gpu.service.bak-pre-kms`。
