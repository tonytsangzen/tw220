TW220 msm KMS 显示 + poweroff 修复 更新包
==========================================

适用设备：Ntmer TW220（Qualcomm SC8280XP / Adreno 690），NVMe 五分区布局，
已装 TW220 Ubuntu 基础系统（内核 7.2.12 模块、MOK 已 enroll）。

本包解决的问题
--------------
1. 内屏由 msm KMS 直接驱动（DPU + 双 DSI + Sharp N1 面板），GPU 与显示同在一个
   DRM 设备上，桌面零拷贝 scanout。取代 2026-11-15 的「simpledrm 显示 +
   separate_gpu_kms=1 render-only GPU + Mesa kmsro CPU 拷贝」方案。当初绕开 msm
   显示的两个问题都是软件问题，已修掉（不是面板硬件损坏）：
   a) 右半屏（DSI1）冻结：dsi_7nm_phy_enable() 预置了 pll_enable_cnt，之后
      dsi_pll_enable_pll_bias() 不再写 PLL_SYSTEM_MUXES=0xc0。修复在 msm.ko
      （kernel-patchs/0010）。
   b) 面板初始化后不亮：blen/blreg（pmc8280_1 gpio8/9）是 DDIC 供电使能，旧驱动
      先把它们拉低再发 DCS 初始化表。修复在 Image 内建的面板驱动
      （kernel-patchs/0003）：先拉高再 reset + DCS，并一直保持。
2. poweroff 修复（011）：Ntmer UEFI 把 EfiResetShutdown 当复位，导致
   systemctl poweroff 自动重启。补丁让 PSCI 存在时不注册 EFI poweroff，
   改走 PSCI SYSTEM_OFF（已实证能真正断电）。

包内容
------
  update.sh                         设备侧安装脚本（root）
  README.txt                        本文件
  VERSION.txt                       版本 / 产物哈希 / 构建信息
  manifest.sha256                   包内文件校验清单
  boot/Image                        内核 #47（新面板驱动 + 009/010 + 011 poweroff，MOK 签名）
  boot/sc8280xp-ntmer-tw220.dtb     设备树（含 007 initrd 占位）
  boot/grub.cfg                     GRUB 菜单（7 项，默认 "Linux"）
  modules/msm.ko.xz                 msm 模块（含 7nm DSI PHY PLL bias mux 修复，已签名）
  firmware/a660_sqe.fw              Adreno SQE 微码
  firmware/a660_gmu.bin             Adreno GMU 固件
  firmware/qcdxkmsuc8280.mbn        GPU ZAP shader（高通量产根认证，跨 OEM 可用）
  userspace/tw220-gpu.service       display-manager 之前加载 msm，等 DSI connector 就绪

Image 与 msm.ko 必须成对更新：只换 Image 右半屏冻结，只换 msm.ko 面板不亮。

安装
----
  tar xzf tw220-gpu-update-<date>.tar.gz
  cd tw220-gpu-update-<date>
  sudo bash update.sh --dry-run     # 先预演，看会改哪些文件（不写盘）
  sudo bash update.sh               # 正式安装（自动备份 + 校验 + 启用服务）
  sudo bash update.sh --reboot      # 安装完自动重启

update.sh 会：校验包完整性 → 检查内核版本/挂载/模块树 → 时间戳备份现有文件 →
安装 boot/模块/固件/服务 → 停用旧的 /etc/environment.d/99-tw220-kmsro.conf →
daemon-reload + enable tw220-gpu.service → sync → 安装后哈希校验 → 打印验证与回滚步骤。

注意：boot/grub.cfg 会整份覆盖 /boot/efi/grub.cfg。设备上若有本地追加的内容
（例如按 .boot-ewokos 标志切默认项的那几行），装完要从 grub.cfg.bak-<TS> 补回。

不动什么
--------
  其余内核模块      只替换 msm.ko.xz 一个文件，不需要 depmod。
  GRUB EFI 二进制   菜单经 configfile 从 ESP /grub.cfg 加载，改菜单无需重签 EFI。
  initrd / EwokOS   本包不涉及恢复/救援子系统与原厂微内核。
  /usr/lib/tw220-egl-nobufferage.so   旧方案的 EGL shim，留在原处但不再被加载。

安装后验证
----------
  cat /proc/fb                                    # 0 msmdrmfb
  ls /sys/class/drm                               # card*-DSI-1 与 renderD128
  EGL_PLATFORM=surfaceless eglinfo | grep -i 'FD690\|freedreno'
  cat /proc/version                               # 构建时间应为本次
  目视：整屏（左右两半）都随画面更新，无残影、无撕裂。
  systemctl poweroff                              # 应保持断电，不再自动重启。

回滚
----
update.sh 已就地备份启动文件（Image.bak-<TS> / *.dtb.bak-<TS> / grub.cfg.bak-<TS>），
msm.ko.xz 与用户态备份在 /var/backups/tw220-update-<TS>/。按 update.sh 末尾打印的命令
cp 回原位即可（Image 与 msm.ko 要一起回）。
黑屏时：GRUB 选 "Rescue Mode (shell)"，挂根分区后回滚。

构建
----
本包由 宿主侧 deploy/build-scripts/make-update-package.sh 组装，产物取自
deploy/out/ 里已签名、已上机验证的文件（Image.kms47.signed、msm-sysmux-minfix.ko.xz）。
重新构建：bash deploy/build-scripts/make-update-package.sh
