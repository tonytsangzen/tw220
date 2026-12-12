# TW220 自家固件(Ntmer/tw220)求助包

> **状态(2026-11-16):已解决。** 从原装 Windows NVMe 盘只读挂载提取到全部四件固件
> （见 `firmware/qcom/sc8280xp/Ntmer/tw220/README.md`），ADSP/CDSP/SLPI
> 均已 PAS 认证通过并在设备上 running；`qcom-battmgr-bat` 输出 capacity=17%、
> 7.27 V、30.1 ℃、cycle=50，Type-C `port0/port1` 已出现。求助文案保留仅为归档。

## 需要的文件(文件名与 DTS firmware-name 一致,放设备 `/lib/firmware/qcom/sc8280xp/Ntmer/tw220/`)

| 文件 | 用途 |
|---|---|
| `qcadsp8280.mbn` | **ADSP**:电池/充电(battmgr/charger_pd)、UCSI Type-C、DP altmode、音频 DSP |
| `qccdsp8280.mbn` | CDSP:计算加速 |
| `qcslpi8280.mbn` | SLPI:传感器 |
| `qcvss8280.mbn` | Venus:视频硬解 |

已排除的来源:上游 linux-firmware 只有 LENOVO/21BX 与 radxa/dragon-q8b;
X13s 固件 PAS 认证被拒(`qcom_q6v5_pas: error -22`),**任何其它 OEM 的都别再试**。

## 从 Windows 提取的方法(任何一台还没删 Windows 的 TW220)

Windows 下(Qualcomm 子系统固件在 DriverStore):

```
# CMD(管理员):
where /r C:\Windows\System32\DriverStore\FileRepository qcadsp8280*
where /r C:\Windows\System32\DriverStore\FileRepository qccdsp8280*
where /r C:\Windows\System32\DriverStore\FileRepository qcslpi8280*
where /r C:\Windows\System32\DriverStore\FileRepository qcvss8280*
```

或在 Everything/资源管理器直接全盘搜 `qcadsp8280`。典型位置形如
`...\FileRepository\qcdsp8280.inf_arm64_<hash>\`(可能带 .bXX 分段与 .mdt,都拷上)。
拿到后:发给别人或按 radxa 先例提交到 linux-firmware 的 `qcom/sc8280xp/Ntmer/`。

## 求助文案

### GitHub issue → miasvanklei/robo-kala-ntmer-tw220

> **Title:** Sharing the Ntmer/tw220 firmware (qcadsp8280.mbn family) would unlock battery, Type-C and audio on Linux
>
> Hi, I'm running a mainline-based kernel (7.2.12) with your `sc8280xp-ntmer-tw220.dts` on a TW220. Touchscreen (goodix-berlin over SPI), NVMe, USB and WiFi are all working — thanks for the great DTS work.
>
> The remaining blockers all trace to one thing: the subsystem firmware referenced by the DTS (`qcom/sc8280xp/Ntmer/tw220/qcadsp8280.mbn` etc.) isn't available anywhere public. Without ADSP, pmic-glink has no endpoint, so `qcom_battmgr` registers its power supplies but every read returns -EAGAIN; UCSI reports nothing (`/sys/class/typec` empty); audio has no DSP.
>
> I verified the obvious shortcut is a dead end: the X13s (LENOVO/21BX) `qcadsp8280.mbn` is rejected by PAS authentication (`error -22` from SCM), so OEM firmware cannot be substituted.
>
> Would you be willing to share the TW220 firmware family (`qcadsp8280/qccdsp8280/qcslpi8280/qcvss8280 .mbn`), ideally by upstreaming it to linux-firmware under `qcom/sc8280xp/Ntmer/` the way radxa did for the dragon-q8b? If you extracted them from Windows DriverStore, knowing the exact INF package name would also let other owners grab them before wiping Windows.

### Reddit → r/RoboAndKala

> **Title:** Linux users: please archive the Qualcomm firmware from Windows before wiping — battery/USB-C/audio depend on it
>
> If you're running (or planning to run) Linux on the TW220, the stock Windows install contains the ADSP/CDSP/SLPI/Venus firmware blobs the Linux side needs (`qcadsp8280.mbn` family). Linux can't substitute them — OEM firmware fails Qualcomm's PAS signature check (verified with the ThinkPad X13s blobs).
>
> Before removing Windows, please grab and keep a copy:
> `where /r C:\Windows\System32\DriverStore\FileRepository qcadsp8280*` (repeat for qccdsp8280 / qcslpi8280 / qcvss8280).
>
> If anyone has already wiped Windows but kept an image, or still has a TW220 on Windows, sharing these would unlock battery status, USB-C role switching and audio for everyone. Ping me or open an issue on the robo-kala-ntmer-tw220 GitHub repo.
