# TW220 内核补丁序列（基线：Linux 7.2.12）

本目录把 TW220 上对内核的全部**功能性改动**整理成以主线版本为基线的补丁序列，
每个补丁一个主题，可直接 `git am` 或 `patch -p1` 应用，也可直接投给上游。

## 1. 基线

| 项 | 值 |
|---|---|
| 基线版本 | **7.2.12**（上游 stable 7.2.12 + Debian 补丁） |
| 基线来源 | `kernel/packages/linux-source-7.2_7.2.12-1~bpo13+1_all.deb` |
| deb SHA256 | `73ca6c22599ba411ab3179642d33501ca2c90174e13c3c8d86e996ea1cbf2a8f` |
| 源码包内路径 | `usr/src/linux-source-7.2.tar.xz` |

补丁是对这份**未打任何 TW220 补丁的原始源码树**做 `diff` 得到的，即
`diff -ruN 原始 7.2.12 <当前 kernel/linux-7.2.12>` 的结果按主题切分。
因为基线就是 Debian 的 `linux-source-7.2`（未含 Debian 自己的 debian/ 目录改动），
这些补丁同时适用于 kernel.org 的 v7.2.12 tarball。

## 2. 序列

| # | 补丁 | 主题 | 涉及文件 |
|---|---|---|---|
| 0001 | `0001-arm64-dts-qcom-sc8280xp-describe-venus-videocc-and-i.patch` | sc8280xp 增加 venus / videocc / `pil_video_mem` | `arch/arm64/boot/dts/qcom/sc8280xp.dtsi` |
| 0002 | `0002-arm64-dts-qcom-add-Robo-Kala-Ntmer-TW220-SC8280XP.patch` | 新增 TW220 板级 dts（显示/触摸/WiFi/PMIC/usb-c/chosen initrd 占位） | `.../qcom/Makefile`、新增 `sc8280xp-ntmer-tw220.dts` |
| 0003 | `0003-drm-panel-add-Sharp-N1-RM69380-dual-DSI-panel-driver.patch` | Sharp N1（RM69380）双 DSI 面板驱动（先拉高 `blen`/`blreg` 给 DDIC 上电，再 reset + DCS 初始化；亮度 11 位） | `drivers/gpu/drm/panel/{Kconfig,Makefile}`、新增 `panel-sharp-n1-rm69380.c` |
| 0004 | `0004-drm-msm-fbdev-set-FBINFO_VIRTFB-so-fbcon-can-render.patch` | msm fbdev 置 `FBINFO_VIRTFB`，否则 fbcon 一个像素都不画 | `drivers/gpu/drm/msm/msm_fbdev.c` |
| 0005 | `0005-drm-sysfb-fence-the-shadow-copy-and-invalidate-the-C.patch` | sysfb 影子拷贝前等 GPU fence + 逐页失效 CPU 缓存（残影/撕裂修复） | `drivers/gpu/drm/sysfb/{drm_sysfb_helper.h,drm_sysfb_modeset.c}` |
| 0006 | `0006-wifi-ath11k-derive-a-stable-MAC-address-from-the-SoC.patch` | ath11k 用 SMEM SoC 串号派生稳定 MAC | `drivers/net/wireless/ath/ath11k/mac.c` |
| 0007 | `0007-firmware-qcom_scm-allow-ntmer-tw220-in-the-qseecom-a.patch` | qseecom allowlist 增加 `ntmer,tw220` | `drivers/firmware/qcom/qcom_scm.c` |
| 0008 | `0008-arm64-efi-prefer-PSCI-SYSTEM_OFF-over-EFI-power-off.patch` | 有 PSCI 时不用 EFI 关机（Ntmer UEFI 会重启） | `arch/arm64/kernel/efi.c` |
| 0009 | `0009-arm64-dts-qcom-build-an-EL2-device-tree-for-the-Ntme.patch` | 增加 `sc8280xp-ntmer-tw220-el2.dtb` 复合目标（KVM/EL2 用，**当前源码树未应用**）；附带 TW220 专用 overlay，描述 EL2 下由 Linux 启动 ADSP 所需的 `iommus`、QDSP6SS/efuse 寄存器和 1:1 映射范围 | `.../qcom/Makefile`、新增 `sc8280xp-ntmer-tw220-el2-adsp.dtso` |
| 0010 | `0010-drm-msm-dsi-phy_7nm-program-the-PLL-bias-mux-in-phy-.patch` | 7nm DSI PHY 使能时补写 `PLL_SYSTEM_MUXES=0xc0`（bonded 双 DSI 的 DSI1 右半屏冻结修复） | `drivers/gpu/drm/msm/dsi/phy/dsi_phy_7nm.c` |
| 0011 | `0011-remoteproc-qcom_pas-boot-the-Q6-from-the-host-when-no-.patch` | 无 hypervisor（EL2）时由驱动自己启动 ADSP：容忍 TZ 不提供 resource table、按 DT 建 SMMU 1:1 映射、写 EVB 选择位并执行 Q6 启动序列、停止时门控内核时钟（恢复 pmic_glink/电量；节点没有 `iommus` + `qdsp6ss` 时行为不变，即 EL1 不受影响） | `drivers/remoteproc/qcom_q6v5_pas.c` |
| 0012 | `0012-firmware-qcom-scm-pass-a-client-ID-when-the-kernel-ru.patch` | SMC 寄存器 a7 是 SMCCC client ID，平时由 hypervisor 替 HLOS 填；内核自己在 EL2 时没人填、留成 0（SMCCC 里保留给 hypervisor），TZ 于是拒收带缓冲参数的 QSEE 调用。改为内核处于 EL2 时以 HLOS VMID 发起（EL1 路径逐字节不变） | `drivers/firmware/qcom/qcom_scm-smc.c` |

`series` 文件列的是 **0001–0008 + 0010 + 0011 + 0012**（构成当前运行的源码树）；0009 是可选增量，不进 `series`，
需要时用 `./apply-all.sh --with-el2` 或单独应用。顺序敏感点：**0009 依赖 0002**（同一段 Makefile 上下文）。

配套的编译输入：**`../kernel/config-7.2.12-arm64`**（355 KB，完整 .config，含 USB/DWC3 内置、
interconnect/RPMH regulator 内置、GOODIX_BERLIN_SPI 等改动）。`kernel/build-scripts/prepare-source.sh`
会自动把补丁序列 + 这份 config 装到 `/var/tmp/{linux-7.2.12,arm64.config}`，随后 `build.sh` 直接出
`Image` / `dtbs` / `modules-7.2.12.tar.gz`。

### 覆盖范围说明

- 0001/0002 源自 `q8b/robo-kala-ntmer-tw220/devicetree/` 的 `002`/`003`，已合并后续 TW220 增量改动。
- 0003 的驱动源码来自 `kernel/linux-7.2.12`（仓库以 `git add -f` 单独跟踪）。2026-11-20 按真机验证过的
  上电时序重新生成：`blen`/`blreg`（pmc8280_1 gpio8/9）是 DDIC 供电使能，必须先于 reset 和 DCS 表拉高
  并一直保持；旧版先把它们拉低再发初始化表，DDIC 收不到，表现为「面板初始化后不亮」。
- 0010 与 `kernel/patches/013-tw220-dsi-7nm-pll-bias-mux.patch` 内容相同（后者是排查期的工作副本）。
  0003 + 0010 合起来让 msm KMS 能直接驱动内屏，不再需要 simpledrm + kmsro CPU 拷贝
  （见 `../kernel/README.md` 的 2026-11-20 一节）。
- 0009 只以补丁形态存在，`kernel/linux-7.2.12` 源码树里没有这条改动（旧版仅含 Makefile 目标，
  对应 `kernel/patches/012-tw220-dtb-el2.patch`）。EL2 内核另需 `CONFIG_QCOM_TZMEM_MODE_SHMBRIDGE=y`，
  见 `../kernel/config-el2.fragment`。
- 0009 + 0011 是 EL2 下读电量的修复（2026-11-22 真机验证）。TW220 的电量/充电只能经 ADSP（pmic-glink）
  访问，而 EL2 下没有 QHEE：TZ（TZ.XF.5.13）做完 PAS 认证后不释放 Q6 复位，也没人给 ADSP 的 SMMU 流
  （apps_smmu SID 0x0c00）建映射。0011 让驱动补上这些步骤，0009 的 overlay 提供参数。已测：EL2 开机
  ADSP 自启、电量可读、停止干净；EL1 行为不变。已知限制：门控时钟不等于复位，EL2 下 ADSP 停止后
  不能再次启动（驱动返回 -EBUSY，需重启整机），因此崩溃恢复后 ADSP 保持离线；CDSP/SLPI 在 EL2 下
  仍无法启动（没有 `iommus`，PAS 初始化 -22）。
- 0012 是 EL2 下 qseecom → EFI 变量 → RTC 那条链的修复（2026-11-22 真机验证）。裸 SMC 实测：app lookup
  在 a7=0 时返回 -8、任意非 0 a7 成功；SHM bridge 创建和 qseecom 版本查询两种情况都正常，所以只有带缓冲
  参数的调用受影响。已测（EL2 默认项）：`qcom_qseecom` 探测不再 -22、`efivars` 注册且 42 个变量可读、
  `rtc-pm8xxx` 正常 probe（`/proc/driver/rtc` 时间正确）。EL1 无需重编也不会变（a7 由 QHEE/Gunyah 填）。
  注意 `CONFIG_QCOM_SCM=y` 是内置而非模块：设备上的 EL1 `Image` 若早于本补丁，仍是不带 0012 的构建，
  下次 `build.sh` 重编才会一并带上。

### 刻意未纳入本序列的东西

以下残留在源码树里，但**不是有效改动**，不应进补丁：

- `drivers/gpu/drm/sysfb/simpledrm.c` 多出的 `<linux/slab.h>` / `<linux/vmalloc.h>` 两行
  include（无任何使用，实验残留）。
- `drivers/gpu/drm/msm/dsi/dsi_phy.c`、`dsi_phy.h`、`dsi_phy_14nm.c`、`dsi_phy_7nm.c`
  四份 `drivers/gpu/drm/msm/dsi/phy/` 下同名文件的原始副本（实验拷贝，未被 Makefile 引用；
  `dsi_phy_7nm.c` 那份停在未打 0010 的原始内容）。
- `sc8280xp.dtsi.orig`、`Makefile.orig`（`patch` 的备份文件）。

`kernel/patches/` 里的 004–006（DSI video 顺序 / TPG / 接管 trace）是内屏半屏排查期的实验补丁，
已在源码树中回滚，不进本序列，仅作历史留存。

## 3. 应用

```bash
# 方式一：在 7.2.12 源码树里按序应用（推荐，保留提交信息）
cd linux-7.2.12
git checkout v7.2.12            # 或直接解包 linux-source-7.2.tar.xz
git am /path/to/kernel-patchs/*.patch

# 方式二：没有 git 的树（按 series 顺序，附应用后自检）
./apply-all.sh                 # 0001–0008 + 0010 + 0011 + 0012
./apply-all.sh --with-el2      # 再加 0009

# 方式三：只取某一条
patch -p1 -f < 0008-arm64-efi-prefer-PSCI-SYSTEM_OFF-over-EFI-power-off.patch
```

`apply-all.sh` 封装了方式二，并做应用后校验。

## 4. 重新生成

基线是 `kernel/packages/` 里的 deb。重新出补丁的流程：

```bash
mkdir -p /tmp/ktw-base && cd /tmp/ktw-base
ar x ~/work/tw220/kernel/packages/linux-source-7.2_7.2.12-1~bpo13+1_all.deb
tar -xf data.tar.xz usr/src/linux-source-7.2.tar.xz
mkdir tree && tar -xf usr/src/linux-source-7.2.tar.xz -C tree --strip-components=1
diff -ruN tree ~/work/tw220/kernel/linux-7.2.12
```

（构建整个内核见 `../kernel/README.md` §4/§7。）
