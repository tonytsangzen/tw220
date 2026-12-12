TW220 离线内核升级包（EL2 全套：双内核 + grub 菜单 + 全模块树，防断网）
======================================================================

适用设备：Ntmer TW220（Qualcomm SC8280XP / Adreno 690），NVMe 五分区布局，
已装 TW220 Ubuntu 基础系统（/mnt/boot 与 /boot/efi 在 fstab），固件 SecureBoot=0
（未签名 EFI 可执行）。EL2 引导链（slone/slbounce/tcblaunch）本包自带自装；
前提只剩 ESP /grubenv 与 /usr/local/bin/tw220-grub-env.py（deploy-reboot-ewokos.sh
装的，update.sh 会检查，缺则中止）。

包内容
------
  update.sh               设备侧安装（root）：校验→备份→安装→全量校验→状态记录
  verify.sh               重启后验证（root）：默认按 EL2 验证（版本/KVM/ADSP/电池/
                          efivars+RTC/DSI/GPU）；手动选 EL1 启动时加 --expect-el1
  rollback.sh             一键回滚（root）：恢复全部安装内容，支持 --dry-run
  cleanup.sh              手工备份清理（root）：verify 通过后回收备份空间，支持 --dry-run
  boot/Image              EL1 内核（"Linux (EL1)" 菜单项）
  boot/Image-el2          EL2 内核（"Linux" 项经 slone.efi，MOK 签名）
  boot/sc8280xp-ntmer-tw220.dtb       EL1 设备树
  boot/sc8280xp-ntmer-tw220-el2.dtb   EL2 设备树（0009：ADSP iommus + Q6 映射范围）
  slone.efi               EL2 单入口加载器（→ ESP /EFI/tw220/，MOK 签名）
  slbounce.efi            Secure Launch 驱动（→ ESP /EFI/tw220/，MOK 签名）
  tcblaunch.exe           微软 TCB 载荷（→ ESP 根，26100.9457 硬件验证版，打包时校验哈希）
  grub.cfg                ESP 根菜单（EL2 入口 + el2_pending 两层自动回落）
  tw220-boot-ok.service   起来后清 el2_pending 标志的服务（菜单回落逻辑依赖它）
  modules.tar             完整 /lib/modules/7.2.12 模块树（xz CRC32，两内核共用）
  modules-tree.sha256     模块树全量哈希清单（安装后逐文件校验）
  manifest.sha256         包内文件哈希清单（安装前校验）
  VERSION.txt             版本 / 双预期 uname（EL1/EL2 构建号不同）/ 菜单默认项 / 产物哈希

菜单默认项：打包时 MENU_DEFAULT 环境变量决定（见 VERSION.txt 的 menu_default）。
默认 = 仓库菜单原样（默认启动 Linux EL2）；MENU_DEFAULT=0 的包默认启动 Ewokos，
Linux EL2 留作手动选项。Ewokos 默认的包装完后重启进的是 EwokOS——验证 EL2 要先
在 Linux 里写一次性启动再重启：
  sudo python3 /usr/local/bin/tw220-grub-env.py set /boot/efi/grubenv next_entry "Linux"
  sudo reboot

内核补丁：0001-0008 + 0010 + 0011（EL2 主机侧启动 ADSP，电量）+ 0012（SMCCC
client ID，EL2 下 qseecom/efivars/RTC）。EL1 与 EL2 源码相同，config 差别只有
EL2 加 CONFIG_QCOM_TZMEM_MODE_SHMBRIDGE（kernel/config-el2.fragment）。

防断网设计
----------
1. 传输与安装完全分离：包先完整传到设备 /var/tmp/tw220-update（重启不丢），
   整包 sha256 通过后才开始安装；安装全程本地，断网不影响。
2. 推送用 deploy/build-scripts/push-package.sh：8MB 分块 + 逐块 sha256，
   中断后重跑同一命令即续传（以设备端已有块哈希为准，已校验块跳过）。
3. 安装失败自动恢复：update.sh 先做时间戳备份（Image×2/dtb×2 在 BOOT 分区，
   引导链×3/grub.cfg 在 ESP，服务在 /etc/systemd/system，模块树整棵 mv 到
   /lib/modules/7.2.12.bak-<TS>），安装阶段任何一步出错自动还原备份。
4. 安装后全量校验：内核/dtb/引导链/grub/服务哈希 + 模块树每个文件哈希，全部一致
   才写 pending-verify 状态。
5. 重启后 verify.sh 验证运行态，通过置 verified；失败提示 rollback.sh
   （不会自动重启，避免循环）。

安装流程
--------
  # 宿主侧推送（可中断续传）：
  bash deploy/build-scripts/push-package.sh deploy/out/tw220-kernel-<date>.tar.gz

  # 设备侧：
  cd /var/tmp/tw220-update
  tar xzf tw220-kernel-<date>.tar.gz
  cd tw220-kernel-<date>
  sudo bash update.sh --dry-run     # 预演，不写盘
  sudo bash update.sh --reboot      # 安装 + 自动重启
  # 起来后（默认项应起到 EL2）：
  sudo bash verify.sh
  # 确认稳定后手工清理备份（须 verified 状态；--older 连同清旧时间戳备份）：
  sudo bash cleanup.sh [--yes] [--older] [--dry-run]

注意：grub.cfg 是整份替换。设备上手工追加的实验菜单项（T1-T8 之类）会丢，
旧菜单完整保留在 /boot/efi/grub.cfg.bak-<TS>，回滚即恢复。

EL2 起不来时的自动回落（菜单内置，不需要键盘）：
  - slone 启动内核前失败 → 同一菜单项继续走 EL1 的 devicetree+linux 行；
  - 交接后失败 → el2_pending 标志残留，下次启动自动改走 "Linux (EL1)"。
  所以新内核坏了也有一次自动逃生；两条都坏才需要 Rescue/回滚。

回滚
----
  sudo bash rollback.sh --dry-run     # 预演将恢复/删除哪些文件
  sudo bash rollback.sh --reboot      # 恢复最近一次升级的备份并重启
  sudo bash rollback.sh --ts=<时间戳> # 指定备份
升级前不存在的文件（首次装 EL2 的 Image-el2 等，state 里 *_NEW=1）回滚时删除。
黑屏兜底：GRUB 选 "Rescue Mode (shell)"，挂根分区后按 update.sh 末尾提示手工恢复。

备份清理
--------
cleanup.sh 只在 state STATUS=verified 时允许执行（未验证/验证失败拒绝，防误删
回滚目标）。默认删除本次升级的全部备份（Image×2/dtb×2/grub.cfg/服务/模块树）
与包解包目录；--older 追加删除本机制启用日（2026-11-21）起的时间戳备份
（Image.bak-<14位TS>、grub.cfg.bak-<14位TS>、7.2.12.bak-<TS> 等），更早的历史
备份与命名备份（.bak-ghost / .bak-pre-el2default / .bak.<TS> 之类）不动。
包 tarball 保留在 /var/tmp/tw220-update/ 供离线重装。删除前列出清单与容量，
交互确认（--yes 跳过）；--dry-run 只列不删。

不动什么
--------
  grubaa64.efi / shim / MOK / initrd / EwokOS / Windows / 固件（/lib/firmware）。
  本包换：Image×2 + dtb×2 + slone/slbounce/tcblaunch + grub.cfg +
  tw220-boot-ok.service + /lib/modules/7.2.12。

构建
----
宿主侧：bash deploy/build-scripts/make-kernel-package.sh
输入默认取构建机最近一次构建（/var/tmp/kbuild + kinstall-0012，经 VMOUNT 定位）与
build-el2.sh 产物（deploy/out/Image-el2.signed + el2 dtb）、build-sl-efi.sh 产物
（deploy/slboot/out/*.signed.efi）、.buildlog/tcblaunch/tcblaunch.exe，可用 IMG /
DTB / MODROOT / KBUILD / IMG_EL2 / DTB_EL2 / KBUILD_EL2 / MENU / UNIT / SLONE /
SLBOUNCE / TCB 环境变量覆盖；MENU_DEFAULT 改菜单默认项（0=Ewokos）。
打包前自检：pas ko 含 0011、两个 Image 都比 0012 源码新、菜单含 EL2 入口、
tcblaunch 是 26100.9457。