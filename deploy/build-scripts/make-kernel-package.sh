#!/bin/bash
# 组装 TW220 离线内核升级包（EL2 全套，宿主侧运行）
#
# 用法：bash deploy/build-scripts/make-kernel-package.sh
# 产物：deploy/out/tw220-kernel-<date>.tar.gz + .sha256
#
# 默认输入：
#   EL1 内核/dtb/模块树 = 构建机最近一次构建（build.sh + modules_install），经 VMOUNT 定位：
#     $VMOUNT/kbuild/arch/arm64/boot/{Image,dts/qcom/*.dtb}
#     $VMOUNT/kinstall-0012/lib/modules/7.2.12
#   EL2 内核/dtb = build-el2.sh 的产物（deploy/out/Image-el2.signed + el2 dtb）
#   EL2 引导链 = deploy/slboot/out/{slone,slbounce}.signed.efi + .buildlog/tcblaunch/tcblaunch.exe
#   grub 菜单 = deploy/tw220-grub-menu.cfg；回落服务 = deploy/el2-default/tw220-boot-ok.service
# 可用环境变量覆盖：IMG / DTB / MODROOT / KBUILD / IMG_EL2 / DTB_EL2 / KBUILD_EL2 / MENU / UNIT
#                  SLONE / SLBOUNCE / TCB
# MENU_DEFAULT：可选，改菜单 else 分支的 `set default=1`（如 MENU_DEFAULT=0 = Ewokos 优先，
#               Linux EL2 留作手动/next_entry 选项）。不设 = 仓库菜单原样（默认 Linux EL2）。
#
# 包内容：boot/{Image,Image-el2,dtb×2} + slone.efi + slbounce.efi + tcblaunch.exe
#         + grub.cfg + tw220-boot-ok.service
#         + modules.tar（全模块树）+ modules-tree.sha256
#         + update.sh / verify.sh / rollback.sh / cleanup.sh + VERSION.txt + README.txt
#         + manifest.sha256（包内全文件哈希）
set -euo pipefail

BASE="$(cd "$(dirname "$0")/../.." && pwd)"
VMOUNT="${VMOUNT:?请设置 VMOUNT（构建机 /var/tmp 在宿主侧的路径；本机构建直接用 /var/tmp）}"
IMG="${IMG:-$VMOUNT/kbuild/arch/arm64/boot/Image}"
DTB="${DTB:-$VMOUNT/kbuild/arch/arm64/boot/dts/qcom/sc8280xp-ntmer-tw220.dtb}"
KBUILD="${KBUILD:-$VMOUNT/kbuild}"
MODROOT="${MODROOT:-$VMOUNT/kinstall-0012/lib/modules}"
IMG_EL2="${IMG_EL2:-$BASE/deploy/out/Image-el2.signed}"
DTB_EL2="${DTB_EL2:-$BASE/deploy/out/sc8280xp-ntmer-tw220-el2.dtb}"
KBUILD_EL2="${KBUILD_EL2:-$VMOUNT/kbuild-el2}"
MENU="${MENU:-$BASE/deploy/tw220-grub-menu.cfg}"
UNIT="${UNIT:-$BASE/deploy/el2-default/tw220-boot-ok.service}"
SLONE="${SLONE:-$BASE/deploy/slboot/out/slone.signed.efi}"
SLBOUNCE="${SLBOUNCE:-$BASE/deploy/slboot/out/slbounce.signed.efi}"
TCB="${TCB:-$BASE/.buildlog/tcblaunch/tcblaunch.exe}"
MENU_DEFAULT="${MENU_DEFAULT:-}"
KREL=7.2.12
UPT="$BASE/deploy/update-package"

DATE="$(date +%Y%m%d)"
PKG="tw220-kernel-$DATE"
OUT="$BASE/deploy/out"
STAGE="$OUT/$PKG"

say() { printf '>> %s\n' "$*"; }

for f in "$IMG" "$DTB" "$IMG_EL2" "$DTB_EL2" "$MENU" "$UNIT" "$SLONE" "$SLBOUNCE" "$TCB" "$MODROOT/$KREL" \
         "$UPT/kernel-update.sh" "$UPT/kernel-verify.sh" "$UPT/kernel-rollback.sh" \
         "$UPT/kernel-cleanup.sh" "$UPT/KERNEL-README.txt"; do
  [ -e "$f" ] || { echo "缺输入：$f" >&2; exit 1; }
done

say "0/6 补丁在位 sanity"
# 0011（EL2 主机侧 Q6 启动）必须在模块里；0012（SMCCC client ID）必须已编进两个 Image
PAS_KO="$MODROOT/$KREL/kernel/drivers/remoteproc/qcom_q6v5_pas.ko.xz"
[ -f "$PAS_KO" ] || { echo "缺 $PAS_KO" >&2; exit 1; }
# grep -q 会在首个匹配后退出，pipefail 下 xz 吃 SIGPIPE 恒返回 141 —— 用 -c 读完整流
PAS_N="$(xz -dc "$PAS_KO" | grep -ca qdsp6ss)"
[ "$PAS_N" -ge 1 ] || { echo "pas ko 不含 0011（EL2 下不会有电量）" >&2; exit 1; }
SCM_SRC="$VMOUNT/linux-7.2.12/drivers/firmware/qcom/qcom_scm-smc.c"
grep -q 'SMCCC client ID' "$SCM_SRC" || { echo "VM 源码树缺 0012" >&2; exit 1; }
[ "$IMG" -nt "$SCM_SRC" ] || { echo "EL1 Image 比 0012 源码旧 —— 先重跑 build.sh" >&2; exit 1; }
[ "$IMG_EL2" -nt "$SCM_SRC" ] || { echo "Image-el2 比 0012 源码旧 —— 先重跑 build-el2.sh" >&2; exit 1; }
grep -q 'chainloader /EFI/tw220/slone.efi' "$MENU" || { echo "grub 菜单不是 EL2 版" >&2; exit 1; }
# tcblaunch 只认硬件验证过的 26100.9457（其它版本未测，错版会在 SL 阶段复位）
TCB_SHA="$(sha256sum "$TCB" | awk '{print $1}')"
[ "$TCB_SHA" = 04b694994054b3e491de9185eaeb842bee629535dc7fef1f9d68c0375d45d954 ] \
  || { echo "tcblaunch.exe 不是已验证的 26100.9457: $TCB_SHA" >&2; exit 1; }
say "  0011 ✓  0012 ✓  EL2 菜单 ✓  tcblaunch 26100.9457 ✓"

say "1/6 暂存 → $STAGE"
rm -rf "$STAGE"
mkdir -p "$STAGE/boot"
cp "$IMG" "$STAGE/boot/Image"
cp "$DTB" "$STAGE/boot/sc8280xp-ntmer-tw220.dtb"
cp "$IMG_EL2" "$STAGE/boot/Image-el2"
cp "$DTB_EL2" "$STAGE/boot/sc8280xp-ntmer-tw220-el2.dtb"
cp "$MENU" "$STAGE/grub.cfg"
if [ -n "$MENU_DEFAULT" ]; then
  # 非数字（菜单标题）要带引号才是合法 grub 语法
  case "$MENU_DEFAULT" in *[!0-9]*) MENU_DEFAULT="\"$MENU_DEFAULT\"" ;; esac
  sed "s/^    set default=1\$/    set default=$MENU_DEFAULT/" "$STAGE/grub.cfg" > "$STAGE/grub.cfg.tmp"
  mv "$STAGE/grub.cfg.tmp" "$STAGE/grub.cfg"
  grep -qF "    set default=$MENU_DEFAULT" "$STAGE/grub.cfg" \
    || { echo "MENU_DEFAULT=$MENU_DEFAULT 替换失败（菜单 else 分支不是 set default=1？）" >&2; exit 1; }
  say "  菜单默认项改为 $MENU_DEFAULT（仓库原件不动）"
fi
cp "$UNIT" "$STAGE/tw220-boot-ok.service"
cp "$SLONE" "$STAGE/slone.efi"
cp "$SLBOUNCE" "$STAGE/slbounce.efi"
cp "$TCB" "$STAGE/tcblaunch.exe"
cp "$UPT/kernel-update.sh"   "$STAGE/update.sh"
cp "$UPT/kernel-verify.sh"   "$STAGE/verify.sh"
cp "$UPT/kernel-rollback.sh" "$STAGE/rollback.sh"
cp "$UPT/kernel-cleanup.sh"  "$STAGE/cleanup.sh"
cp "$UPT/KERNEL-README.txt"  "$STAGE/README.txt"
chmod +x "$STAGE/update.sh" "$STAGE/verify.sh" "$STAGE/rollback.sh" "$STAGE/cleanup.sh"

say "2/6 模块树打包 + 全量哈希清单"
tar -C "$MODROOT" -cf "$STAGE/modules.tar" "$KREL"
( cd "$MODROOT/$KREL" && \
  { find kernel -type f -print0 | sort -z | xargs -0 sha256sum; \
    for f in modules.builtin modules.builtin.bin modules.builtin.modinfo modules.order; do
      [ -f "$f" ] && sha256sum "$f"
    done; } ) > "$STAGE/modules-tree.sha256"
say "  modules.tar $(du -h "$STAGE/modules.tar" | awk '{print $1}')，清单 $(wc -l < "$STAGE/modules-tree.sha256") 个文件"

say "3/6 VERSION.txt"
# 预期版本取构建系统的 UTS_VERSION（构建号+时间戳，/proc/version 中原样出现）。
# 不用 strings Image：banner 可能被拆段，提取会截断。
# 两个 Image 来自不同 O= 目录（EL1=GENERIC / EL2=SHMBRIDGE），UTS_VERSION 不同，分别记录。
uts_ver() { sed -n 's/^#define UTS_VERSION "\(.*\)"/\1/p' "$1/include/generated/utsversion.h" "$1/include/generated/compile.h" 2>/dev/null | head -1; }
EXPECTED_EL1="$(uts_ver "$KBUILD")"
EXPECTED_EL2="$(uts_ver "$KBUILD_EL2")"
[ -n "$EXPECTED_EL1" ] && [ -n "$EXPECTED_EL2" ] || { echo "无法从 kbuild/kbuild-el2 提取 UTS_VERSION" >&2; exit 1; }
{
  echo "package: $PKG"
  echo "built:   $(date '+%Y-%m-%d %H:%M:%S %z')"
  echo "target:  Ntmer TW220 (SC8280XP), NVMe 五分区布局, kernel $KREL"
  echo "kernel:  $KREL（补丁 0001-0008+0010+0011+0012；EL1=GENERIC config，EL2=+SHMBRIDGE）"
  echo "expected_version_el1: $EXPECTED_EL1"
  echo "expected_version_el2: $EXPECTED_EL2"
  echo "menu_default: ${MENU_DEFAULT:-1（仓库默认：Linux EL2）}"
  echo
  echo "boot/Image sha256:                             $(sha256sum "$IMG" | awk '{print $1}')"
  echo "boot/Image-el2 sha256:                         $(sha256sum "$IMG_EL2" | awk '{print $1}')"
  echo "boot/sc8280xp-ntmer-tw220.dtb sha256:          $(sha256sum "$DTB" | awk '{print $1}')"
  echo "boot/sc8280xp-ntmer-tw220-el2.dtb sha256:      $(sha256sum "$DTB_EL2" | awk '{print $1}')"
  echo "grub.cfg sha256:                               $(sha256sum "$STAGE/grub.cfg" | awk '{print $1}')"
  echo "tw220-boot-ok.service sha256:                  $(sha256sum "$UNIT" | awk '{print $1}')"
  echo "slone.efi sha256:                              $(sha256sum "$SLONE" | awk '{print $1}')"
  echo "slbounce.efi sha256:                           $(sha256sum "$SLBOUNCE" | awk '{print $1}')"
  echo "tcblaunch.exe sha256:                          $TCB_SHA"
  echo "modules.tar sha256:                            $(sha256sum "$STAGE/modules.tar" | awk '{print $1}')"
} > "$STAGE/VERSION.txt"

say "4/6 manifest.sha256"
( cd "$STAGE" && find boot slone.efi slbounce.efi tcblaunch.exe grub.cfg tw220-boot-ok.service modules.tar modules-tree.sha256 update.sh verify.sh rollback.sh cleanup.sh VERSION.txt README.txt -type f | sort | xargs sha256sum > manifest.sha256 )

say "5/6 打包 → $OUT/$PKG.tar.gz"
# COPYFILE_DISABLE + --no-mac-metadata + --no-xattrs：避免 macOS bsdtar 生成 ._ 垃圾
# gzip -1：模块已 xz 压缩，高等级 gzip 只浪费时间
( cd "$OUT" && COPYFILE_DISABLE=1 tar --no-mac-metadata --no-xattrs -cf - "$PKG" | gzip -1 > "$PKG.tar.gz" )
sha256sum "$OUT/$PKG.tar.gz" > "$OUT/$PKG.tar.gz.sha256"

say "6/6 完成"
ls -l "$OUT/$PKG.tar.gz"
cat "$OUT/$PKG.tar.gz.sha256"
echo
say "推送到设备（断点续传）：bash deploy/build-scripts/push-package.sh $OUT/$PKG.tar.gz"
say "设备侧：cd /var/tmp/tw220-update && tar xzf $PKG.tar.gz && cd $PKG && sudo bash update.sh --dry-run"