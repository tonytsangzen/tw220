# ARM64PE gaokun3 USB 枚举问题 — 移交报告

日期: 2026-11-22
状态: **问题未解决（open）**。当前 U330 上是 v19，真机实测 USB 识别**回归恶化**。用户决定不回滚、暂不继续调试，要求移交。
适用对象: 接手解决 gaokun3 USB 枚举的人 / 未来会话。

---

## 0. TL;DR（接手先读这段）

- 工具箱: `~/work/tw220/arm64pe`，ARM64 Linux 救援盘，UEFI 从 aigo U330 U盘启动，目标板 gaokun3（华为 MateBook E Go GK-W76，SC8280XP / 8cx Gen3）。
- **症状**: Linux 启动后 U盘枚举时好时坏；`blockdev --rereadpt /dev/sda` 报 `cant open /dev/sda: No medium found`；只有 `sda` 无 `sda1/sda2`（内核没注册分区=介质不在）。插键盘的 Type-C 口时好时坏，键盘好时换口能认 U盘。
- **v19 回归**: 我在 init 显式 modprobe `regmap-i2c i2c-qcom-geni phy-qcom-snps-femto-v2` + `sleep 2` + `mdev -s`，本意加固 USB 驱动加载。**用户真机实测 v19 反而大概率认不到 U盘**（比 v18 差）。
- **悖论**: 静态分析表明 r4 的 modalias autoload 本应已加载 i2c/PHY（见 §4），按此 v19≈v18+settle，不该恶化内核级枚举。**静态模型解释不了回归 → 模型有盲点。不要再凭静态推断盲改盲部署。**
- **回滚副本在盘上**: ESP `sda1/arm64pe/initrd.img.v18.bak`（SHA `5deb9f25…`）= 用户实测较好的 v18。随时可恢复（§6）。
- **解决前提**: 需一条真机 dmesg/lsmod 证据锁定断链（§7 取证命令），再按 §8 决策树精确修复。**禁止再静态猜变体直接部署**（已造成一次回归）。

---

## 1. 问题症状（已测，用户真机报告）

| 镜像 | USB 表现 | 来源 |
|---|---|---|
| v18 及更早 | 时好时坏；键盘 Type-C 口好时换口能认 U盘；有时 `No medium found` | 用户实测 |
| **v19** | **大概率识别不了 U盘**（明显比 v18 差） | 用户实测（本报告触发点） |

关键术语澄清（已测内核语义）:
- `No medium found` = ENOMEDIUM：sd 设备已注册但**介质 absent/掉线**（USB 枚举后又断开，或残留无介质节点）。**不是** /dev 节点缺失问题。
- `只有 sda 无 sda1/sda2`：init 第 6 行挂 devtmpfs，**内核注册分区即自动建节点，无需 udev/mdev**。故缺分区节点 = 内核没扫到分区表 = 介质不在/没枚举成功，**非 udev-db 问题**。
- `sda 是 ramfs 残留`（用户语）：/dev 是 devtmpfs 非 ramfs；sda 由内核 sd 注册创建。"残留"指 USB 掉线后 sd 节点短暂 linger。

---

## 2. 当前部署状态（已测，写盘+读回校验）

- U330 身份: `ID_MODEL=U330 ID_VENDOR=aigo ID_SERIAL=aigo_U330_AD83DC3365EAB499-0:0 ID_BUS=usb`，122880000 扇区 = 62,914,560,000 B。
- 分区布局: `sda1`=ARM64PE（vfat 256M，ESP，UUID **3973-E929**）；`sda2`=ARM64PE-BACKUP（ext4 58.3G，UUID **4d011fbb-5f92-4246-a9d3-4d3cf686f01a**）。
- **当前 initrd = v19**，SHA `00ee155e7a2ca9ef3cc5b7b65c70a0b9f685181ba33512deab1627fc5a7b6b82`（28,365,593 B）。
- **v18 回滚副本**: `sda1/arm64pe/initrd.img.v18.bak`，SHA `5deb9f25a71b3c97379571362d2608692f4ffc09cf1eaea496986ed86d1fece4`（29,192,479 B）。
- 未动文件 SHA: BOOTAA64.EFI `c856cdb8…` / grub.cfg `f442f9fb…` / Image `53fc53fc…` / dtb/gaokun3.dtb `b16eef32…`。
- ESP UUID 3973-E929 / sda2 UUID 4d011fbb 不变；sgdisk -v 无问题；sda2 备份分区/日志保留。
- 构建产物: `out/gaokun3-prod-v19/`（VM 内构建）。v18 产物 `out/gaokun3-prod-v18/`。

**部署铁律（已测耦合）**: grub `search --fs-uuid 3973-E929` 内嵌进 BOOTAA64.EFI（grub-mkstandalone）。**ESP 就地更新只能换 `initrd.img`，绝不能换 BOOTAA64.EFI/grub.cfg**（新随机 serial 会 search 失配无法引导）。**绝不 dd 整盘 + mkfs sda2**（抹备份/日志）。写前验明 U330 身份 + 0 挂载；存旧 initrd 回滚；cp+sync+读回 SHA；确认 UUID/GPT 不变。所有 U盘写操作经 Linux 构建机 VM（macOS TCC 禁宿主 dd）。

---

## 3. v18 → v19 的精确改动（init，唯一变量）

文件 `arm64pe/init`，模块加载段（`if [ -d /lib/modules/$(uname -r) ]` 内）。

**v18（用户实测较好）:**
```sh
    find /sys/devices -name modalias -type f -exec cat '{}' ';' 2>/dev/null |
        sort -u | while IFS= read -r alias; do modprobe -q "$alias" 2>/dev/null; done
    for module in vfat ext4 exfat ntfs3 loop usb_storage uas usbhid; do
        modprobe -q "$module" 2>/dev/null
    done
    case "$PROFILE" in
        *:msm) modprobe msm || printf 'Native display module failed; inspect dmesg.\n' ;;
    esac
fi
```

**v19（回归）:**
```sh
    find /sys/devices -name modalias -type f -exec cat '{}' ';' 2>/dev/null |
        sort -u | while IFS= read -r alias; do modprobe -q "$alias" 2>/dev/null; done
    for module in regmap-i2c i2c-qcom-geni phy-qcom-snps-femto-v2 \
                  vfat ext4 exfat ntfs3 loop usb_storage uas usbhid; do
        modprobe -q "$module" 2>/dev/null
    done
    case "$PROFILE" in
        *:msm) modprobe msm || printf 'Native display module failed; inspect dmesg.\n' ;;
    esac
    sleep 2
    busybox mdev -s
fi
```

差异 = ① 显式列表新增 `regmap-i2c i2c-qcom-geni phy-qcom-snps-femto-v2`；② `sleep 2`；③ 第二次 `busybox mdev -s`。
init 第 4/5 行先挂 /proc、/sys（autoload 能读 modalias）；第 6 行 devtmpfs；第 17 行 `mdev -df &`（守护）；第 18 行 `mdev -s`。

---

## 4. 已确证的依赖链（已测：r4 自身 config / modules.builtin / modules.dep / DTB）

**权威依据 = r4 vendor 产物**（`vendor/gaokun3-r4/`），非 toolbox 源码。

| 组件 | 内建/模块 | 证据 |
|---|---|---|
| dwc3 / dwc3-qcom / dwc3-qcom-legacy / dwc3-generic-plat | 内建 | modules.builtin |
| xhci-hcd | 内建 | config XHCI_HCD=y |
| QMP combo/usb/pcie/ufs PHY | 内建 | modules.builtin + PHY_QCOM_QMP*=y |
| 华为 EC (huawei-gaokun-ec) | 内建 | modules.builtin + EC_HUAWEI_GAOKUN=y |
| UCSI (ucsi_huawei_gaokun) / typec / typec_ucsi | 内建 | modules.builtin + UCSI_HUAWEI_GAOKUN=y / TYPEC_UCSI=y |
| 华为电池 (huawei-gaokun-battery) | 内建 | modules.builtin |
| **USB2 PHY phy-qcom-snps-femto-v2** | **=m** | config PHY_QCOM_USB_SNPS_FEMTO_V2=m + .ko 在树 |
| **i2c 适配器 i2c-qcom-geni** | **=m** | config I2C_QCOM_GENI=m + .ko 在树 |
| regmap-i2c | =m | config REGMAP_I2C=m |
| **QUP wrapper qcom-geni-se** | **=y 内建** | config QCOM_GENI_SE=y + modules.builtin 含 qcom-geni-se.ko（树无 .ko） |
| PHY 的 clk/reset/regulator/pinctrl 提供者 | 全内建 | SC_GCC_8280XP=y / QCOM_RPMHPD=y / REGULATOR_QCOM_RPMH=y / PINCTRL_SC8280XP=y |
| SMMU / interconnect | 内建 | ARM_SMMU=y / INTERCONNECT_QCOM_SC8280XP=y / INTERCONNECT_QCOM_RPMH=y |
| IOMMU 默认 DMA 模式 | **strict** | config IOMMU_DEFAULT_DMA_STRICT=y / ARM_SMMU_DISABLE_BYPASS_BY_DEFAULT=y |

modules.dep（三模块彼此无依赖）:
```
phy-qcom-snps-femto-v2.ko:        （空）
regmap-i2c.ko:                    （空）
i2c-qcom-geni.ko:                 （空）
tcpci.ko: regmap-i2c.ko tcpm.ko   （tcpci 非 gaokun3 所用）
```

DTB（`vendor/gaokun3-r4/sc8280xp-huawei-gaokun3.dtb`，dtc 反编译）:
- EC 在 `i2c15 = /soc@0/geniqup@ac0000/i2c@a9c000`，`compatible="qcom,geni-i2c"` **status="okay"** clock-frequency 400kHz pinctrl。
- `geniqup@ac0000` wrapper `compatible="qcom,geni-se-qup"`（**非 simple-bus**，子设备须 wrapper 驱动 populate），status okay，仅 clocks(m-ahb/s-ahb)+iommus，**无 interconnects**。
- EC 节点 `embedded-controller@38` reg 0x38，interrupts-extended(gpio 0xd7=215)，enable-gpios(gpio 0xad=173)，bat-gpios(gpio 0x29=41)，pinctrl；下挂 connector@0/@1 `usb-c-connector` power-role=dual data-role=dual。
- 3 个 dwc3：`qcom,sc8280xp-dwc3-mp`(multiport, 子 snps,dwc3 phys usb2-0/usb3-0/usb2-1/usb3-1/usb2-2/usb2-3) + 2×`qcom,sc8280xp-dwc3`(子 phys usb2-phy/usb3-phy)，**全 dr_mode="host"**。
- USB2 PHY 节点 `qcom,sc8280xp-usb-hs-phy","qcom,usb-snps-hs-5nm-phy"`（femto 模块，phandle 0x99-0x9f/0xa2），**soc@0(simple-bus) 直接子节点**，status okay，clocks ref + resets + vdda-pll/vdda18/vdda33-supply（regulator 内建）。
- USB3 PHY = QMP usb43dp-phy / usb3-uni-phy（内建，phandle 0x2f/0x30）。
- **无 tcpci/ptn5110/pmic-glink/ucsi 独立 compatible 节点**（Type-C 由 EC+UCSI 内建管）。

链路结论:
- dwc3(内建) USB2 口 → 需 femto PHY(模块) → **dwc3 必 probe-defer 等 phy-qcom-snps-femto-v2 加载**。
- EC(内建 i2c client) → 需 i2c 适配器(i2c-qcom-geni 模块) → 适配器注册后 EC 才 probe → 创建 UCSI aux → UCSI(内建) probe → 注册 typec 方向/mux。

---

## 5. 源码分析（注意：源码是 toolbox 7.2.12，非 r4 7.2.5 vendor）

源码路径 `/var/tmp/linux-7.2.12`（VM）。**与 r4 同源但版本不同，dwc3 wrapper 匹配等须以 r4 modules.builtin 为准。**

- `drivers/platform/arm64/huawei-gaokun-ec.c`: 用裸 `i2c_transfer`（**非 regmap-i2c** → regmap-i2c 对 EC 非必要）；`module_i2c_driver`（内建 boot 注册）；probe 需 i2c 适配器 + client->irq(gpio irq，内建 tlmm 提供) + enable/bat-gpios；导出 `gaokun_ec_ucsi_read/write/get_reg/pan_ack` 给 UCSI；创建 aux device（UCSI/电池）。
- `drivers/usb/typec/ucsi/ucsi_huawei_gaokun.c`: `orientation_aware=true` → `typec_set_orientation(CCX_TO_ORI(ccx))` + `typec_mux_set(port->typec_mux,…)`；`fwnode_typec_mux_get(fwnode)` 从 QMP PHY 取 mode-switch，失败 `dev_err_probe` defer。**这是 Type-C 双方向可用的机制；EC 不 probe 则方向/mux 无人设。**
- `drivers/soc/qcom/qcom-geni-se.c`: 匹配 `qcom,geni-se-qup`；`geni_se_probe` = ioremap + `devm_clk_bulk_get`(m-ahb/s-ahb，gcc 内建) + `devm_of_platform_populate`（创建 i2c/spi/uart 子设备）。**无 interconnect get、无 defer 源**（ARM_SMMU=y、gcc 内建）→ wrapper boot 即成功 probe、子设备早建。
- `drivers/phy/qualcomm/phy-qcom-snps-femto-v2.c`: probe 需 clk(cfg_ahb optional/ref)、reset(exclusive)、regulator bulk(vdda-pll/vdda18/vdda33)，提供者全内建 → 模块加载后即可 probe，无二次 defer。
- `drivers/usb/dwc3/dwc3-qcom.c`（7.2.12）: of_match **仅 `qcom,snps-dwc3`**，与 r4 DTB `qcom,sc8280xp-dwc3-mp` 不符 → **r4 用不同版本 dwc3-qcom，匹配关系不能从此源码推断**；r4 modules.builtin 确认 dwc3-qcom 内建，USB 时好时坏证明 wrapper 能 probe。

---

## 6. 回滚到 v18（精确恢复，用户实测较好状态）

前提: U330 插回 Mac/VM。VM 内（`bash -c '…'`，PATH 含 /usr/sbin:/sbin，sudo 用 `sudo env "PATH=$PATH"`）:
```sh
export PATH=/usr/sbin:/sbin:/usr/bin:/bin:$PATH
# 验明 U330: model=U330 vendor=aigo sectors=122880000 ID_SERIAL=…AD83DC3365EAB499… + 0 挂载
M=/var/tmp/esp_deploy; mkdir -p $M
sudo env "PATH=$PATH" mount /dev/sda1 $M
sudo env "PATH=$PATH" sha256sum $M/arm64pe/initrd.img.v18.bak   # 须 5deb9f25…
sudo env "PATH=$PATH" cp $M/arm64pe/initrd.img.v18.bak $M/arm64pe/initrd.img
sudo env "PATH=$PATH" sync
sudo env "PATH=$PATH" sha256sum $M/arm64pe/initrd.img           # 读回须 5deb9f25…
# 确认 BOOTAA64/grub.cfg/Image/dtb SHA 未动, UUID 3973-E929 / 4d011fbb 不变
sudo env "PATH=$PATH" umount $M
sudo env "PATH=$PATH" sgdisk -v /dev/sda
```
**用户当前决定不回滚**（要解决），此节仅作应急恢复手段。

---

## 7. 取证（解决的前提，锁定断链）

### 7a. 真机 shell 命令（v19 或任意版本，进菜单 `s` shell）
```sh
lsmod | grep -iE "geni|phy_qcom|regmap|ucsi|gaokun|dwc3|xhci|i2c"
dmesg | grep -iE "dwc3|xhci|phy|geni|i2c|gaokun|ucsi|typec|smmu|iommu|usb 2-|usb 1-|sda|medium|disconnect|defer|reset|error|fault" | tail -60
lsblk
cat /proc/cmdline
```
拍照屏幕输出即可（USB 可能认不到，无法存盘，拍照最可靠）。

### 7b. 自动取证镜像（零打字，需先插回 Mac 构建）
设计 v20-diag：init 启动早期（模块加载后、菜单前）把上述诊断 dump 到 **ESP sda1**（启动盘，boot 时必在）的 `arm64pe/usbdiag.txt`：
```sh
# 在 init 模块加载段后插入（仅诊断，不改驱动加载逻辑）:
mkdir -p /mnt/esp
mount /dev/sda1 /mnt/esp 2>/dev/null && {
  { echo "==CMDLINE=="; cat /proc/cmdline;
    echo "==LSMOD=="; lsmod;
    echo "==DMESG=="; dmesg | grep -iE "dwc3|xhci|phy|geni|i2c|gaokun|ucsi|typec|smmu|iommu|usb|sda|medium|disconnect|defer|reset|fault";
    echo "==LSBLK=="; lsblk; } > /mnt/esp/arm64pe/usbdiag.txt 2>&1
  sync; umount /mnt/esp
}
```
用户正常启动一次→插回 Mac→读 `usbdiag.txt`。注意：若 USB boot 后立即掉线，mount sda1 可能失败 → 需尽早执行（devtmpfs 建节点后立刻）。

### 判读要点
- `lsmod` 有无 `i2c_qcom_geni / phy_qcom_snps_femto_v2 / ucsi_huawei_gaokun / huawei_gaokun_ec`（内建 EC/UCSI 不在 lsmod，看 dmesg probe 行）。
- dmesg `dwc3 … -517`（EPROBE_DEFER）= PHY 没就绪；`phy-qcom-snps-femto-v2 … probe` 成功否。
- dmesg `gaokun_ec … probe` / `ucsi … ` / `typec … orientation/mux` = EC/UCSI 是否接管端口。
- dmesg `arm-smmu … fault / context fault / TLB sync timeout` = SMMU DMA 故障（→ §8 候选 B）。
- dmesg `usb 2-1: new … device` 后 `USB disconnect` / `device descriptor read/64, error` = 枚举后掉线/读描述符失败（硬件/信号/role）。
- `No medium found` 前是否有 disconnect / reset。

---

## 8. 根因候选 + 修复决策树（推断，按证据排序，须 §7 证据确认后实施）

### 候选 A（推断，与 v19 回归相关）: EC/UCSI 接管 Type-C 端口导致掉线
- 机制: 显式加载 i2c-qcom-geni → EC 确定性 probe → UCSI 注册并协商 role/orientation/mux，可能在枚举期间复位端口/翻转 data-role/切 mux → U盘掉线。或 EC probe  toggles enable-gpios(gpio173) 影响端口 VBUS/电源（gpio173 功能未确证，需 schematic）。
- v18 下 EC 可能未接管或接管晚 → 口保持默认 host（dr_mode=host）→ 能认盘。
- **悖论**: §4/§5 静态表明 autoload 本应已加载 i2c-qcom-geni（qcom-geni-se 内建早建子设备），则 v19 显式加载是 no-op，不该恶化。**此矛盾未解 → 可能 autoload 实际未加载（盲点），或 EC probe 时机/成功与否在 v18/v19 不同。须 §7 证据（lsmod/dmesg EC probe 行）确认。**
- 修复（若证据证实 EC/UCSI 是元凶）:
  - 变体 A1: cmdline 加 `modprobe.blacklist=i2c_qcom_geni`（i2c 适配器不注册→EC 不 probe→口默认 host）。**代价**: 失电池/热管理/EC 相关功能；USB2 口方向无关可认盘，USB3 SS 方向可能受影响（U330 是 USB3 盘）。
  - 变体 A2: 只显式加载 `phy-qcom-snps-femto-v2`（dwc3 必需），**不**显式加载 i2c-qcom-geni/regmap-i2c，保留 settle。隔离 PHY-only 是否改善。
  - 注意: EC 内建(=y) 不能被 modprobe.blacklist 屏蔽；只能屏蔽其依赖的 i2c-qcom-geni(=m)。

### 候选 B（推断，社区证据支撑，base flaky 强嫌疑）: SMMU strict DMA 故障
- 机制: r4 `IOMMU_DEFAULT_DMA_STRICT=y`，dwc3/xhci/geni DMA 经 SMMU strict TLB sync，若超时/fault → USB 传输失败 → 设备掉线 `No medium found`。
- 证据: **社区可靠启动 USB 的 cmdline 含 `iommu.passthrough=0 iommu.strict=0`**（lazy），我们 gaokun3 cmdline **缺**（当前仅 nopauth+simpledrm-off+usbhid.quirks+fbcon=rotate，build.py:414-418）。
- 修复（若 dmesg 见 arm-smmu fault / TLB timeout，或作为社区对齐）: build.py gaokun3 quirk 块追加 `iommu.passthrough=0 iommu.strict=0`（仿 nopauth 块，--cmdline 已含则不重复）。**仅 gaokun3**（q8b/tw220 不盲加）。test_build 断言扩展。
- 注意: 此候选解释 base flaky，**不解释 v19 比 v18 差**（cmdline 未变）；可能与 A 叠加。

### 候选 C（推断）: 硬件方向/接触
- 症状与键盘口相关、换口/换方向变化 → 物理接触或 SS lane 方向。软件无法完全修；EC/UCSI 方向管理（候选 A）本应缓解，但若 EC 固件协商有 bug 反而恶化。
- 判据: dmesg 反复 `device descriptor read error` / disconnect 随插拔方向变化。

### 候选 D（推断，低）: PHY/regulator probe 失败
- femto PHY 需 vdda-pll/vdda18/vdda33（内建 RPMH regulator）。若某 supply 未就绪 PHY defer。但提供者全内建，可能性低。dmesg PHY probe 行可排除。

### 决策树
1. 取 §7 证据。
2. dmesg 有 `arm-smmu fault/TLB timeout` → 先试候选 B（cmdline iommu.strict=0，社区已验证，低风险）。
3. dmesg 显示 EC/UCSI probe 后紧接 USB disconnect，且 v18 无 EC probe（或晚）→ 候选 A（A2 phy-only 或 A1 blacklist i2c）。
4. dmesg 纯 `descriptor read error`/disconnect 随方向变 → 候选 C 硬件，软件缓解有限。
5. **每次只改一个变量，构建→VM 验证（单测+解包核对）→ESP 就地只换 initrd（cmdline 改须重建 BOOTAA64? 见下）→真机测→读回证据。禁止多变量盲改。**

**cmdline 改动的部署注意**: cmdline 内嵌在 grub.cfg / BOOTAA64.EFI（grub-mkstandalone）。改 cmdline **不能只换 initrd**——但 ESP UUID 耦合又禁止换 BOOTAA64/grub.cfg。解决: 用 build.py 重建时**复用旧 ESP serial**（或重建后保留旧 BOOTAA64 仅当 cmdline 经 initrd 内 /proc/cmdline 不可改时）。**实际**: cmdline 由 grub.cfg 传给内核，grub.cfg 内嵌 BOOTAA64.EFI。改 cmdline 需重建 BOOTAA64.EFI+grub.cfg 并**保持 ESP UUID 3973-E929 不变**（build.py serial 须固定为该值，或重建 ESP 时 mkfs.vfat -i 3973E929）。此点接手须先核实 build.py serial 处理（当前随机 hex），必要时加 --esp-serial 参数固定 UUID。**这是 cmdline 类修复（候选 B）的部署前置障碍，须先解决。**

---

## 9. 构建 / 测试 / 部署速查

构建（VM 内，ARM64）:
```sh
bash -c 'cd ~/work/tw220/arm64pe && python3 build.py \
  --board gaokun3 --bootloader grub \
  --kernel vendor/gaokun3-r4/Image \
  --config vendor/gaokun3-r4/config-7.2.5-aoripus-ml-gaokun3-eog-el1-venus-r4 \
  --modules vendor/gaokun3-r4/modules/lib/modules \
  --dtb gaokun3=vendor/gaokun3-r4/sc8280xp-huawei-gaokun3.dtb \
  --grub-directory /var/tmp/grub-2.14/grub-core \
  --output out/gaokun3-prod-vNN'
```
- `--modules` 须指向含 `<release>/` 的目录（=modules/lib/modules）。
- 构建 PATH 须含 `/var/tmp/partclone/root/usr/sbin`（shutil.which 找 partclone/mkfs）。
- VM 无系统 arm64-efi grub 模块 → 必须 `--grub-directory /var/tmp/grub-2.14/grub-core`。

测试:
```sh
bash -c 'cd ~/work/tw220/arm64pe && python3 -m unittest test_toolbox -v'  # 250 过 +1 skip
```
- 集成: out/disk_integration.py / boot_backup_integration.py / faithful_replica_run.sh（1:1 chroot，无 udevd）。
- init 改动: `sh -n init` 语法检查 + 解包 initrd 核对（zcat | cpio -idm，grep init 模块行 + ls 三 .ko）。

部署: 见 §2 铁律 + §6 命令模板（cp initrd + sync + 读回 SHA + UUID/GPT 核对）。

---

## 10. 安全约束（接手必须遵守）

- **禁写内置盘**: 工具箱可见 gaokun3 内置 NVMe；测试绝不写/恢复内置盘。
- **禁写真实 sda2 测试数据**（用户媒体）；忠实测试用 loop + 私有命名空间 tmpfs 遮真 sda。
- **VM 系统盘勿动**: vda(410M)/vdb(460G btrfs root)/vdc(1G 活动 swap)/zram0；loop4(src.img)/loop5(dst.img) 测试盘勿 detach；loop0-3 勿动。
- **VM 禁 `find /`**（遍历 /mnt/mac 整 Mac 挂死 orb）；限定 /var/tmp。
- **VM 禁真 `umount -a -r` / 真 reboot/poweroff**（测试 mock subprocess）。
- macOS TCC 禁宿主 dd → U盘写经 Linux 构建机 VM；写前验明 U330 + 0 挂载。
- ESP 就地只换 initrd；cmdline 改须保 UUID（§8 障碍）。
- 逐项批准（board fix 报根因/方案/影响/测试待批）；真机重启一次授权跑系列；变体预 baked 进盘（用户不编辑菜单）。
- **验证移交结论**: 不信任报告/笔记推断，从实测重规划，标注已测/推断（本报告已分级）。
- `earlycon=efifb` gaokun3 禁用（代理 GOP FB=0 写物理 0）。
- 不 git commit 除非用户要求；不读/生成/ enrolled 签名密钥；不装包（deb 下载解包可）。

---

## 11. 暂停 / 待办

- **键盘菜单选择修复**（用户先批准，USB 优先后暂停）: toolbox.py 已加常量 KEY_UP/DOWN/ENTER/KPENTER/BACKSPACE/A/1/NAV_ACTIONS/SUBMIT_KEYS/KEY_CHARS（**inert，未用，无回归**）。待实施: is_keyboard(fd)（EV_KEY+KEY_ENTER+字母数字）；key_devices 含 has_navigation_keys OR is_keyboard；poll_key 映射 NAV_ACTIONS→key / SUBMIT_KEYS→submit / BACKSPACE→backspace / KEY_CHARS→char；pick 维护 buf + keyboard_present 时 with_stdin=False 避双输入；render_pick 显示 typed buf；handle_text 传原大小写给 on_line；stdin 箭头 escape 解析。**has_navigation_keys 不改**（测试断言纯字母键盘 False）。需 VM uinput 忠实测试 + 部署。
- **poweroff→重启**: 固件 PSCI SYSTEM_OFF 行为（非代码 bug，sync+umount 在前数据安全）。真关机 A（接受重启但数据安全+标注）/ B（设备诊断 SYSTEM_OFF/VBUS 自动上电）**待用户选，未选不动**。
- **q8b/tw220 构建**: 待测；固件 PAuth 状态未知，**不盲加 nopauth**；备份分区需各自 provisioning。
- **真机端到端备份**: v18 修复后用户尚未在真机实际跑备份（sda2 空）；USB 解决后须重跑验证落盘 + arm64pe-backup.log。

---

## 12. 关键文件索引

- `arm64pe/init` — 启动模块加载（v19 改动点，§3）。
- `arm64pe/build.py:404-420` — kernel_commandline / gaokun3 quirk 注入（候选 B 改点）。
- `arm64pe/toolbox.py` — 引擎/菜单/守卫（键盘常量已加 inert；require_persistent_dest:1828 / physical_disk:1801）。
- `arm64pe/test_toolbox.py` — 250 单测。
- `vendor/gaokun3-r4/` — r4 Image/config/modules/DTB（权威依据）。
- `out/gaokun3-prod-v19/` / `out/gaokun3-prod-v18/` — 构建产物。
- `out/faithful_replica_run.sh` / `faithful_chroot_test.py` — 1:1 忠实测试。
- `/var/tmp/linux-7.2.12`（VM）— toolbox 内核源码（非 r4，§5 caveat）。
- `/var/tmp/gaokun3.dts`（VM）— DTB 反编译。
- 记忆: `~/.qoder/projects/-Users-tony-work-tw220/memory/arm64pe-status.md`（任务20 段 + 静态校准段）。

---

## 13. 给接手的一句话

**USB 问题开放，v19 回归。先取 §7 真机 dmesg/lsmod 证据（拍照或自动取证镜像），按 §8 决策树单变量精确修复；候选 B（cmdline iommu.strict=0，社区已验证）有部署前置障碍（ESP UUID 耦合，§8 末）须先解决；候选 A（EC/UCSI 接管端口）与 v19 回归相关但静态悖论未解，须证据确认。回滚 v18 副本在盘上随时可用。禁止再静态猜变体盲部署。**