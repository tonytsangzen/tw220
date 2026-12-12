# TW220 原厂子系统固件（Ntmer/tw220）

来源：TW220 原装 Windows NVMe 盘（只读挂载于 arm64 构建机），
Windows `C:\Windows\System32\DriverStore\FileRepository\` 内的 QCOM 子系统扩展包。

## 提取自哪些 INF 包

| 包目录 | 提供 |
|---|---|
| `qcsubsys_ext_adsp8280.inf_arm64_782ad4c516b1fb1e` | `qcadsp8280.mbn` + `adspr.jsn` / `adspua.jsn` / `battmgr.jsn` / `RADS.bin` |
| `qcsubsys_ext_cdsp8280.inf_arm64_a75e766de2cc2b88` | `qccdsp8280.mbn` + `cdspr.jsn` |
| `qcsubsys_ext_scss8280.inf_arm64_2cfa689425f8d689` | `qcslpi8280.mbn` |
| `qcdx8280.inf_arm64_b7afa7140e574f2c` | `qcvss8280.mbn`（Venus） |
| （旧）`deploy/out/tw220-gpu-update-20261115` | `qcdxkmsuc8280.mbn`（取自 LENOVO 21BX，高通通用根签） |

## 文件与哈希

| 文件 | 大小 | sha256 |
|---|---|---|
| qcadsp8280.mbn | 14,549,356 | 4532ea116b8185c53f3036e5a5486122a711a6ff3bdc321ef021440b68796549 |
| qccdsp8280.mbn | 3,571,712 | 2cc0a677ded52ce654e9a12c62fb7fa148e61efe80853c1b23f98007163258e6 |
| qcslpi8280.mbn | 6,254,592 | c9a00866c573e70806ad8fd5180f15a526826d9d7f2259c8ef322e36dde774cd |
| qcvss8280.mbn | 2,035,748 | d8a37f353fdfe7a6707a89f5e0955c5687907683fc7df8eb167de8e876be18b1 |
| qcdxkmsuc8280.mbn | 14,392 | d7b8cc648c2f020c0fb7770b2d844b40688e99fb541e45514533049611b34d5c |
| battmgr.jsn | 516 | be8c6fba330908e4683fb6282761cb08485a302d6a66e09721e102e342f27236 |
| RADS.bin | 1,976 | 978e4812fe4625158657f345f2688ba39382b689783981e0636563c486026088 |

版本信息：`qcadsp8280.mbn` = `ADSP.HT.5.6.c2-00013-MAKENA-1`，
variant `makena.adsp.prodQ`，OEM UUID `Q_SENTINEL_{25BEB7FC-...}_20230224_2006`。
格式：ELF32（PIL），hash 段 `0x1df0`（含签名），Linux `mdt_loader.c` 原生支持。

## 实测结果（2026-11-16，TW220 @ Linux 7.2.12）

- `remoteproc2 adsp`：**PAS 认证通过**，`remote processor adsp is now up`（14,549,356 B）
- `remoteproc0 cdsp` / `remoteproc1 slpi`：同样 running
- `qcom-battmgr-bat`：capacity **17%**、voltage_now 7.273 V、temp 30.1 ℃、
  cycle_count 50、model_name `N13411`、manufacturer `SCUD`、status Discharging
- `/sys/class/typec/port0`、`port1` 出现，PD 3.0 角色正常
- `charge_full` / `charge_now` 返回 `No data available`（固件该属性未提供，不影响 SOC）

结论：Windows 上的 ADSP 固件与 ACPI 无关，Linux 侧可直接加载；
此前 -22 是证书根不匹配（见设备端 `NOTE-firmware-experiments.txt`），非版本问题。

## 部署位置

设备：`/lib/firmware/qcom/sc8280xp/Ntmer/tw220/`（DTS `firmware-name` 所指路径）。
DTS 中 `&remoteproc_adsp`、`&remoteproc_slpi` 已 `status = "okay"`，固件就位后开机自动 probe。
