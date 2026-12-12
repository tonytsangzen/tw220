# TW220 固件根目录

设备 `/lib/firmware` 的仓库镜像，**只收 TW220 自己要用到的固件**（2026-11-16 起）。
换台机器 clone 下来即可重建系统盘、initramfs 与 GPU/音频预部署包。

与其他开发板（Radxa Q8B、ThinkPad X13s/21BX）相关的跨 OEM 固件副本已于 2026-11-16 移出仓库：
ADSP 跨 OEM 替换已被 PAS 认证拒绝（`error -22`），留着只是 39 MB 的无关二进制。
需要时从上游 `linux-firmware` 取：`qcom/sc8280xp/LENOVO/21BX/`、`qcom/sc8280xp/radxa/dragon-q8b/`。

校验：`firmware/SHA256SUMS`（`shasum -a 256 -c SHA256SUMS`）。重新生成：

```bash
cd firmware && find . -type f ! -name SHA256SUMS ! -name README.md | sort | xargs shasum -a 256 > SHA256SUMS
```

## 目录与来源

| 路径 | 体量 | 内容 | 来源 / 性质 |
|---|---|---|---|
| `qcom/sc8280xp/Ntmer/tw220/` | 26 MB, 12 文件 | **原厂子系统固件**：ADSP(`qcadsp8280.mbn`)、CDSP、SLPI、Venus(`qcvss8280.mbn`)、`qcsubsys_ext_adsp8280.inf`、`adspr/adspua/battmgr/cdspr.jsn`、`RADS.bin`、GPU zap(`qcdxkmsuc8280.mbn`) | **TW220 原装 Windows NVMe 盘**的 `DriverStore\FileRepository`，只读挂载提取（`qcdxkmsuc8280.mbn` 例外，取自 LENOVO 21BX 通用根签版）。详见该目录 `README.md`。本机**唯一一份**，不可丢 |
| `ath11k/WCN6855/hw2.1/` | 18 MB, 8 文件 | **Wi-Fi 固件**：`amss.bin`(5.0 MB)、`board-2.bin`(7.5 MB)、`m3.bin`、`regdb.bin`，外加 `nfa765/` 变体（amss/m3）与 `Notice.txt`；`LICENSE.QualcommAtheros_ath10k` | EwokOS 副本（原件 `~/work/ewokos/machines/q8b/firmware`）。initramfs 与 rootfs 的 `/lib/firmware/ath11k` 都从这里取（`deploy/build-scripts/build-initramfs.sh` 的 `FWDIR` 默认值） |
| `qca/` | 192 KB, 4 文件 | `rampatch_usb_00130201.bin`、`nvm_usb_00130201_gf.bin`（QCA USB Wi-Fi/BT 模块固件）+ `NOTICE.qca` + LICENSE | 同上（EwokOS 副本），USB 无线模块备件用 |
| `qcom/a660_gmu.bin`、`a660_sqe.fw` | 100 KB | Adreno 690 GPU 的 GMU 固件与 SQE 微码 | 取自 EwokOS 8gen3，由 `deploy-gpu-render.sh` 部署（msm KMS 显示 + GPU） |
| `qcom/LICENSE.qcom` | 16 KB | 高通固件许可文本 | 随原厂固件一并归档 |

## 部署落点（设备侧）

```
/lib/firmware/qcom/sc8280xp/Ntmer/tw220/   # DTS firmware-name 所指，remoteproc + battmgr
/lib/firmware/qcom/a660_gmu.bin, a660_sqe.fw
/lib/firmware/qcom/sc8280xp/SC8280XP-NTMER-TW220-tplg.bin   # 音频拓扑，由 deploy-pm-audio.sh 从 TPLG= 指定文件铺过去
/lib/firmware/ath11k/WCN6855/hw2.1/        # WiFi（initramfs 里也有一份全自包含副本）
```

## 注意

- 这些都是**厂商二进制**，只能在授权范围内用于自己设备的修复/实验中；LICENSE/NOTICE 文件随目录保留，不要删除。
- 本目录**不含**其他开发板的固件：X13s（`LENOVO/21BX`）与 Radxa Q8B（`radxa/dragon-q8b`）
  的副本已移出；`deploy-pm-audio.sh` 需要的 `audioreach-tplg.bin` 改为用 `TPLG=` 指路径
  （`apt install linux-firmware` 后在 `/lib/firmware/qcom/sc8280xp/LENOVO/21BX/`）。
- 原厂固件的 sha256 与实机验证结果记录在 `qcom/sc8280xp/Ntmer/tw220/README.md` 与 `deploy/FIRMWARE-REQUEST.md`。
