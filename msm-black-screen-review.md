# TW220 内屏「msm 接管即全黑」完整 Review

日期：2026-11-11 · 对象：Robo & Kala TW220（SC8280XP，RM69380 双 DSI AMOLED，2560×1600）

> **2026-11-20 更新：下面的「最终结论」已被推翻，仅作历史留存。** 「面板能核对的四项已逐项一致、
> 需要物理观测」不成立：`blen`/`blreg`（pmc8280_1 gpio8/9）是 DDIC 供电使能，旧驱动在发初始化表
> 之前把它们拉低，DDIC 根本没收到表（`kernel-patchs/0003`）；另有 7nm DSI PHY 漏写
> `PLL_SYSTEM_MUXES` 导致 bonded 从链路右半屏冻结（`kernel-patchs/0010`）。两处都是纯软件修复，
> 见 `kernel/README.md` 的 2026-11-20 一节。本文的寄存器取证本身仍可参考。
**最终结论（2026-11-11，已取证）：SoC 侧无故障。** 寄存器快照证明 DPU→LM→INTF→DSI 控制器→DSI PHY 整条链路都在正常扫描并发送 2560×1600@60 的视频流（时钟、时序、双路 intf、双 PHY、lane 状态全部正确，无 FIFO underflow/overflow），所以黑屏**不是**「msm 没接管」「没出流」「时钟没跑」「split 只有一路」——这四个怀疑全部被实测否定（详见 §8）。故障落在**面板侧没有出光**：面板能核对的四项（电源轨、复位、初始化表、整屏时序）已与厂商资料逐项一致，EL 轨两种极性都试过，而 video 模式下 DCS 回读天然不可用（那两处 -61/-110 是命令通道被视频引擎占用，不是链路不通）。

继续往下判定需要**物理观测**（示波器/逻辑分析仪测 MIPI HS 与 EL 轨实际电压，或抓原厂固件点亮时的 DSI 报文逐包比对），仅凭寄存器已无法再收窄。按用户要求，测试性代码与脚本已全部清除（详见 §9）。

---

## 1. 已确证的事实（都有落盘证据）

| # | 事实 | 证据来源 |
|---|---|---|
| 1 | UEFI 能把屏点亮，`simpledrm` 下画面流畅 | 用户实机；`Console: switching to ... 160x50`、`simple-framebuffer ... fb0: simpledrmdrmfb` |
| 2 | msm 接管瞬间黑屏，且 **console 也停在同一时刻** | 照片停在 `9.35s`（`remoteproc: request_firmware failed: -2`）；紧随其后 `8.560977 Console: switching to colour frame buffer device 160x50`（160×50 = 2560×1600 的字模网格），交接后无显示 |
| 3 | 面板四路 GPIO 全部正确 | `n1: gpio rst=0 avdd=1 avee=1 blreg=0 blen=0`；`/sys/kernel/debug/gpio` 中 gpio25/55/109、pmc8280_1 gpio8/9 状态与厂商 `panel.dtsi` 一致 |
| 4 | KMS 侧完全“正常” | `/sys/kernel/debug/dri/1/state`：`crtc-0 enable=1 active=1`、`connector DSI-1 connected/enabled`、`encoder_mask=1`、`mode 60 258704 2560 2592 2604 2642 1600 1620 1624 1632`、`lm[0]=0 lm[1]=1`（宽屏双 LM）、`sspp=8/9`、plane 由 Xorg 持有 |
| 5 | fbdev 分辨率真为原生 | `fb0/virtual_size=2560,1600`、`bits_per_pixel=32`、`stride=10240`（=2560×4） |
| 6 | 面板驱动每步都“成功”，但 DCS **读**失败 | `n1: on ret=0`、`n1: blreg -> 1`；`n1: dsi0 get_power_mode ret=-61`、`dsi_cmds2buf_tx: cmd dma tx failed, type=0x6, data0=0xa, len=4, ret=-110`、`n1: dsi1 get_power_mode ret=-110` |
| 7 | 跑 X/Wayland 时 KMS 依旧 active | 15s 抓到的 state 里 crtc 已 enable、Xorg 占 plane（说明“黑”发生在输出端，不在软件栈） |
| 8 | `drm.debug=0x1f` 拿不到 msm DSI 细节 | 加进 cmdline 后 dmesg 无任何 DSI 调试行（msm 的 DSI 调试不走 `drm.debug`） |

---

## 2. 与厂商真值源的逐项比对（`~/work/q8b/robo-kala-ntmer-tw220/display/`）

### 2.1 设备树：一致
`panel.dtsi` 与我们的 `sc8280xp-ntmer-tw220.dts`（`&mdss0_dsi0` 段 1509–1567）逐字段比对：reset=tlmm109 ACTIVE_LOW、vddio=vreg_l2b、avdd=tlmm55、avee=tlmm25、blreg=pmc8280_1 gpio9、blen=pmc8280_1 gpio8、clocks=dispcc0 MDP_CLK、DSI0 侧 `dual-dsi-mode`+`master-dsi`+`sync-dual-dsi`、DSI1 侧 `dual-dsi-mode`+`sync-dual-dsi`+`assigned-clock-parents=<&mdss0_dsi0_phy 0>,<&mdss0_dsi0_phy 1>`、两侧 `data-lanes=<0 1 2 3>`、两侧 phy `vdds=vreg_l6b`。**完全一致，无可改项。**

### 2.2 时序：一致（此前怀疑的“porch 只有一半”不成立）
`panel.xml` 的 Active Timing 是**整屏**参数：HActive 2560、HFP 32、HBP 38、HSA 12、VActive 1600、VFP 20、VBP 8、VSA 4。
我们驱动 `n1_mode` = 2602?→实测 htotal 2642 = 2560+32+12+38，clock 258704 = 2642×1632×60，与厂商整屏参数一致；msm 在 `dsi_host.c:dsi_get_pclk_rate()` 与 `dsi_timing_setup()` 里对 bonded DSI 统一做 `/2`，因此**整屏 mode 才是正确写法**。
（厂商 `generated_panel.c:198` 里那个 1280×1600、clock 133367 的 mode 是**单链路**生成结果，不适用于 dual-dsi，不能拿来当基准。）

### 2.3 初始化表：与厂商生成驱动逐字节一致
`generated_panel.c:rm69380_n1_on()`（行 55–95）与我们 `n1_on_link()` 对比，页切换/`0x53 0x28`/`0xc2 0x08`/`0x35 0x00`/`0x40 0x3c`/`exit_sleep_mode+112ms`/`display_on+48ms` 全部相同。差异仅有 3 处，且都不解释黑屏：
1. 我们多写了 `0xfe 0x00` + 50ms 开头（厂商 XML 的 `FF 32` 是“等 50ms”，`FD 03` 是“下发给两条链路”的伪指令，不是 DCS 命令）；
2. 亮度初值：厂商写 `0x51 0x00 0xff`（255）、XML 里是 `39 51 00 00`（0）；我们曾改成 `0x51 0x17 0x70`（6000）做过实验，**现已回滚到厂商 XML 的 `0x51 0x00 0x00`**，最终亮度由 backlight 回调设置；
3. 厂商 `rm69380_n1_bl_update_status()` 里 `blreg = !!brightness`（行 232）；我们曾改成 `n1_on` 成功后强制置 1 做实验，**现已移除**，回到「blreg 只由 backlight 回调驱动」的厂商语义。

### 2.4 复位序列：一致
`panel.xml:143` `DSI_PANEL_RESET,0,8000,1`（active low、8ms）对应 `rm69380_n1_reset()` 的 0→8ms→1→8ms→0；我们多了最后 30ms 稳定等待，无害。

### 2.5 上电顺序：一致
`vddio → reset → avdd(+) → 15ms → avee(+) → 5ms → blen(0) → 5ms → blreg(0) → 5ms → DCS 序列`，与厂商 `rm69380_n1_prepare()`（行 113–165）一致。

### 2.6 唯一“厂商有、我们没实现”的东西
`panel.xml:144` `Display1Power1Info = DSI_PANEL_MODE_SELECT, 0, 0, 0, 0, TRUE` —— 一个名为 `DSI_PANEL_MODE_SELECT` 的电源 GPIO。我们把它当成了 `blen`（gpio8，保持 0）。厂商生成驱动同样保持 0，所以这一条也不构成黑屏原因，但它是**唯一没被独立验证过的电源控制项**。

---

## 3. msm 侧代码事实（本次 review 新增的硬信息）

| 事实 | 位置 | 对现象的意义 |
|---|---|---|
| bonded dual-DSI 下 DSI0 的 cmd transfer 被短路，真正广播发生在 DSI1 | `dsi_manager.c:491-552` | 我们“两条链路各发一遍”是无害冗余；DSI0 上的读回本就无数据 |
| `prepare_prev_first` 的语义是「**先**准备上一级控制器（DSI host → LP-11），再 prepare 面板」 | `include/drm/drm_panel.h:262-269`、`drm_bridge.h:1162` | 我们的 `n1_probe` 里 `panel.prepare_prev_first = true` 是对的，**面板 prepare 一定发生在 DSI host power_on 之后**（顺序不是问题） |
| DSI bridge 只有 `pre_enable`，里面依次做：PHY enable（两个 PHY）→ `msm_dsi_host_power_on()`（写 `dsi_timing_setup` + `dsi_ctrl_enable`）→ `msm_dsi_host_enable()`（`dsi_op_mode_config(video=true, enable=true)` 置 `DSI_CTRL_VID_MODE_EN|ENABLE`）→ 然后才轮到 panel prepare | `dsi_manager.c:216-310`、`dsi_host.c:2442-2457`、`dsi_op_mode_config()` | 面板发 DCS 时，DSI 控制器**已经处于 video mode 使能状态** |
| 命令传输在 `DSI_TRIG_CTRL` 里带 `BLOCK_DMA_WITHIN_FRAME`（6G minor ≥ 1.2） | `dsi_ctrl_enable()` 内 | 若此时 video 没有有效帧数据（DPU intf 尚未使能），命令 DMA 会一直等不到窗口 → **超时 -110**，与现场 `cmd dma tx failed ... ret=-110` 完全对应 |
| `xfer_prepare()` 会把 `DSI_CTRL` 置成 `CMD_MODE_EN|ENABLE` 再恢复原值 | `dsi_host.c:2170-2200` | 与 `VID_MODE_EN` 并存时是否真的能切到命令模式，是**当前最大的未知点** |
| msm 自带 DSI 测试图发生器 `msm_dsi_host_test_pattern_en()` / `msm_dsi_manager_tpg_enable()` | `dsi_host.c:2634+`、`dsi_manager.c:321` | **是死代码，全树无调用方**，不能直接当“链路自检”开关 |
| 有个从未用过的寄存器快照入口：`/sys/kernel/debug/dri/1/kms`，会 dump 整个 KMS（含 `dsi0_ctrl`、`dsi1_ctrl`、DPU 各 block） | `msm_debugfs.c:215-232`（`debugfs_create_file("kms", 0400, ...)`） | **这是唯一能一次拿到“DSI 控制器到底在什么模式、byte/pixel clk 是多少”的证据源** |

---

## 4. 已被实测否定的假设（不要再走）

1. GPU/Adreno 初始化打断 DPU —— 把 `a660_sqe.fw`/`a660_gmu.bin`/`qcdxkmsuc8280.mbn` 移到 `/lib/firmware-disabled/` 后仍立刻黑屏。
2. DCS 亮度写 0 + EL 轨被关 —— 改 `0x51 0x17 0x70` + `blreg=1` 编 `c643e10f…` 实测同样黑。
3. 面板被我们复位掉、初始化没送达 —— `skip_init=true`（`fe219989…`，不复位不发 DCS）实测仍全黑。
4. 用 `/dev/fb0` 刷白验证出光 —— Xorg 自占 plane-0，DPU 扫的不是 fb0，试验无效（`drm-fbdev-paint-test-plane-owner`）。
5. `drm.debug=0x1f` 能打出 msm DSI 细节 —— 打不出（msm 不走这条）。

---

## 5. 假设的最终状态（取证后更新）

**H1（保留，但已被改写成「面板没出光」）：面板没有被点亮。**
取证前假设是「DCS 从未上总线」；取证后 DSI 侧 display 写序列 `ret=0`、命令 DMA 完成、PHY/lane 全开、视频流在线，说明**命令确实发了出去**。真正读不到的是回读（`GET_POWER_MODE`），原因是 video 模式下 `BLOCK_DMA_WITHIN_FRAME` + 视频引擎 busy 把命令通道占掉（`dsi_host.c` 注释「INTF 使能后 cmd engine 会被阻塞」亦印证）。所以 H1 收敛为：**数据/命令都到总线上，但面板没有进入 display-on 的发光状态**——这正是唯一还需物理观测才能区分的部分。

**H2（已否定）**：时钟没跑或被 dispcc 取整 → 实测 `dsi0vco=776,111,865`、`pclk=129,351,978`（×2 链路=258.7M）、`byte=97,013,983`、`byte_intf=48,506,992`，与 `1321×1632×60` 完全自洽（§8.3）。

**H3（已否定）**：DPU split 只有一路出数 → `intf_1`、`intf_2` 都 `TIMING_ENGINE_EN=1`，周期都是 2,155,872，同一时刻行计数 889/900（同一帧内双路并行）；`intf_3~8` 全 0；两个 LM 各 1280×1600（§8.4）。

**H4（部分否定）**：EL 轨极性 → `blreg=1` 与 `blreg=0` 两版实测均为黑，且 `skip_init` 版（不动面板初始化）也黑，说明 EL 极性不是主因；`blen`（`DSI_PANEL_MODE_SELECT`）两边都保持 0，仍属未独立验证项，但不足以解释全黑。

---

## 6. 取证动作（已完成，记录留档）

当时的取证方式是：开机 15s 后（X/greeter 已起）一次性抓三样东西——`/sys/kernel/debug/dri/1/state`、`clk_summary` 中的 dsi/byte/pixel/mdp 实际 rate、`/sys/kernel/debug/dri/1/kms` 全量寄存器快照（`/root/kms.txt`，170,870 B）。**不做亮度扫、不刷屏。**

判读结果已写入 §8：H1 收敛为「面板没出光」，H2、H3 被否定，H4 部分否定。取证用的 `diag-dump.sh`、`diag-dump.service` 与三个 dump 文件随后已一并删除（§9）。

---

## 7. 顺带澄清的历史问题

- **1920×1200 不是我们写进任何配置的值**：内核侧唯一 mode 是 `2560x1600@60`（htotal 2642），`fb0/virtual_size=2560,1600`。1920×1200 只可能来自早期「无 EDID 时 Xorg modesetting 的兜底模式」或 simpledrm 的固件模式；msm 接管后不存在该 mode。
- `skip_init`、5 条 `pr_info`、`get_power_mode` 探针都是**临时调试代码**，已于 2026-11-11 全部清除，面板驱动现与提交 `881579e` 完全一致（§9）。

---

## 8. 寄存器级取证结果（2026-11-11，`/sys/kernel/debug/dri/1/kms`）

抓到的是 Xorg 已经占屏后的稳定状态，逐块判读如下。

### 8.1 DSI 控制器（dsi0_ctrl / dsi1_ctrl，两者几乎完全相同）

| 寄存器 | 值 | 判读 |
|---|---|---|
| `CTRL` (0x00) | `0x000001f3` | `ENABLE=1`、`VID_MODE_EN=1`、`CMD_MODE_EN=0`、`LANE0~3=1`、`CLK_EN=1` —— 控制器在 **video 模式全使能** |
| `STATUS0` (0x04) | `0x8` / `0x201b` | `VIDEO_MODE_ENGINE_BUSY=1` —— 视频引擎确实在跑 |
| `FIFO_STATUS` (0x08) | `0x1010` / `0x11111010` | 只有 `*_FIFO_EMPTY`，**没有任何 underflow / overflow** |
| `VID_CFG0` (0x0c) | `0x00009130` | DST_FORMAT=RGB888、TRAFFIC_MODE=1（Non-Burst）、BLLP/EOF power-stop —— 与 `panel.xml` 的 `DSITrafficMode=1` 一致 |
| `ACTIVE_H` (0x20) | `0x05190019` | START=25、END=1305 → **每链路 active 1280**（=2560/2） |
| `ACTIVE_V` (0x24) | `0x064c000c` | START=12、END=1612 → active 1600 |
| `TOTAL` (0x28) | `0x065f0528` | H=1320、V=1631（写入时为 total-1），H×V=2,155,872 = 1321×1632 |
| `ACTIVE_HSYNC` (0x2c) | `0x00060000` | sync 宽 6（=12/2） |
| `ACTIVE_VSYNC_VPOS` (0x34) | `0x00040000` | vsync 宽 4，与 HSA 4 一致 |

**结论：DSI 的时序寄存器与厂商整屏参数逐项吻合，视频引擎在跑，无 FIFO 异常。**

### 8.2 DSI PHY（dsi0_phy / dsi1_phy）

| 寄存器 | 值 | 判读 |
|---|---|---|
| `CTRL_0` (0x24) | `0x7f` | 正是 `dsi_phy_7nm.c:1140` 写入的“全开”值（DLN0~3 + CLK + PLL + DIGTOP 全使能） |
| `CLK_CFG1` (0x14) | `0x30` | `CLK_EN=1`、`CLK_EN_SEL=1` |
| `PHY_STATUS` (0x140) | `0x7` | PLL/PHY 就绪 |
| `LANE_STATUS0/1` (0x148/0x14c) | `0x1f` / `0x1f` / `0x1e` | 四条数据 lane + 时钟 lane 都在工作态 |

### 8.3 时钟（`clk_summary`，实测频率）

- `dsi0vco_clk` = **776,111,865 Hz**（≈776 MHz bit clock，对应 1552 Mbps effective / 4 lane）
- `dsi0_phy_pll_out_dsiclk` = **129,351,978 Hz** → `pclk0`/`pclk1` 各 129.35 MHz，两链路合计 **258.7 MHz ≈ 258,704**（与 mode 的 clock 完全吻合）
- `byte0/1_clk` = 97,013,983 Hz、`byte_intf` = 48,506,992 Hz
- **DSI1 的 pclk/byte 来自 DSI0 PHY（`assigned-clock-parents` 生效），`dsi1vco_clk`=0 属正常设计**

→ 之前怀疑的“时钟被 dispcc 取整到低档”不成立（H2 排除）。

### 8.4 DPU 侧

- `intf_1` / `intf_2`：`TIMING_ENGINE_EN=1`，周期 `0x20e560`=2,155,872=1321×1632，`INTF_LINE_COUNT`=**889 / 900**（同一时刻两条 intf 都在同一帧内不同行 → 双路同时在扫）
- `lm_0` / `lm_1`：各 `1280×1600`，合并 2560×1600；`lm_1` 带 split 位
- `sspp_8`（主 plane）：SRC/DST 均 `2560×1600`、`SSPP_EN` 置位

→ 之前怀疑的“split 只有一路在出数”也不成立（H3 排除）。

### 8.5 最终判定

**从 DPU → LM → INTF → DSI 控制器 → PHY，整条通路都在正常扫描并发送 2560×1600@60 的视频流，SoC 侧不存在“没出画面”的证据。**

也就是说：黑屏不是“msm 没接管/没出流”，而是**面板侧没有出光**。而面板侧能对上的四件事（电源轨 GPIO、复位时序、初始化表、整屏时序）已与厂商资料逐项一致，EL 轨极性两种也都试过，DCS 回读又因为 video 引擎占用命令通道而天然不可用。

**因此在不增加物理观测手段（示波器/逻辑分析仪测 MIPI 与 EL 电压、或抓固件点亮时的 DSI 报文）的前提下，无法再往下一步判定。** 按用户要求，已清除全部测试性代码与脚本。

---

## 9. 清理记录（2026-11-11）

| 项目 | 处理 |
|---|---|
| `panel-sharp-n1-rm69380.c` 的 5 条 `pr_info`、`get_power_mode` 双路探针、`skip_init` 参数、`0x51 0x17 0x70`、`n1_on` 后 `blreg=1`、开头多写的 `0xfe 0x00` | 全部回滚，文件与提交 `881579e` 完全一致（`git status` 干净） |
| `/usr/local/bin/diag-dump.sh` | 删除 |
| `/etc/systemd/system/diag-dump.service` 及 `multi-user.target.wants` 链接 | 删除 |
| `/root/diag.txt`、`/root/kms.txt`、`/root/dmesg-full.txt` | 删除 |
| `/lib/firmware-disabled/`（GPU 三件） | 已移回 `/lib/firmware/qcom/`（`a660_sqe.fw`、`a660_gmu.bin`、`sc8280xp/Ntmer/tw220/qcdxkmsuc8280.mbn`），空目录删除 |
| ESP `grub.cfg` 的 `drm.debug=0x1f log_buf_len=8M` | 已用 `grub.cfg.bak` 还原 |
| 新 Image | `eb37b1136822deb1bc528478af3d63293d5b6c9f6d2afd895a2b32e8402395bf`（45,160,960 B），已写 ESP `EFI/tw220/Image` 并双向校验一致，同步 `deploy/out/Image` |
| Recovery 用的 initramfs | `/init` 原本是「PCIe4 三屏诊断 + 3×25s 等待 + 进 shell」的取证脚本，已换成纯抢救 shell（挂 proc/sys/dev、打印 cmdline 与块设备、给出挂盘示例、`exec sh`）；`deploy/out/initrd.img` 与 ESP `EFI/tw220/initrd.img` 均更新为 `c4dda63b…`（1,017,009 B） |
| ESP 冗余备份 `grub.cfg.bak` | 与 `grub.cfg` 哈希一致，已删除 |
