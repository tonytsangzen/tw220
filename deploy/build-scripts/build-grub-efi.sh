#!/bin/bash
# 用部署版引导头（deploy/tw220-grub.cfg）重新生成单文件 GRUB EFI，并用 MOK 密钥签名。
# 菜单本体在 ESP 的 /grub.cfg（deploy/tw220-grub-menu.cfg），改菜单不用跑这个脚本；
# 只有改引导头（字体 / USB 等待 / 兜底菜单 / configfile 逻辑）才需要。
#
# 前提：GRUB 已按 grub/build-scripts/build-grub.sh 编过（/var/tmp/grub-root 或
#       grub/out/grub-arm64-efi-toolchain.tar.gz 存在）
# 用法：bash $HOME/work/tw220/deploy/build-scripts/build-grub-efi.sh
set -euo pipefail

BASE="$(cd "$(dirname "$0")/../.." && pwd)"       # tw220/
GRUB_DIR=$BASE/grub
SIGN_DIR=$BASE/sign
OUT_DIR=${OUT_DIR:-$BASE/deploy/out}
CFG=$BASE/deploy/tw220-grub.cfg
TC=${TC:-/var/tmp/grub-tc}

# loadenv：读 ESP 根 grubenv（1024B 环境块），支撑「重启到 EwokOS」一次性启动
# （reboot ewokos 写 next_entry，菜单消费后 save_env 清除；见 tw220-grub-menu.cfg）
MODS="normal linux fdt chain search search_label search_fs_uuid part_gpt part_msdos fat ext2 all_video gfxterm gfxmenu font serial terminal test echo ls cat configfile reboot halt sleep date gzio xzio lzopio loadenv"

# 菜单字体（32px，2560×1600 屏上固件 8×16 位图字太小）。pf2 用 grub-mkfont 预生成在
# assets/grub-fonts/，重生成命令（Debian VM 内，CJK 只挑菜单标题用到的「安全模式」四个字）：
#   grub-mkfont -s 32 -r "0x20-0x7e,0x2190-0x21ff,0x2500-0x25ff" -o menu-32.pf2 \
#       /usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf
#   grub-mkfont -s 32 -r "0x5168-0x5168,0x5b89-0x5b89,0x6a21-0x6a21,0x5f0f-0x5f0f" \
#       -o cjk-32.pf2 /usr/share/fonts/truetype/droid/DroidSansFallbackFull.ttf
FONT_DIR=$BASE/deploy/assets/grub-fonts
FONTS=(menu-32.pf2 cjk-32.pf2)
for f in "${FONTS[@]}"; do
  [ -s "$FONT_DIR/$f" ] || { echo "缺字体：$FONT_DIR/$f（见上方 grub-mkfont 命令）" >&2; exit 1; }
done

# 1) 找（或解出）grub 工具链
if [ ! -x "$TC/bin/grub-mkstandalone" ]; then
    rm -rf "$TC"; mkdir -p "$TC"
    tar -xzf "$GRUB_DIR/out/grub-arm64-efi-toolchain.tar.gz" -C "$TC"
fi

mkdir -p "$OUT_DIR"
FONT_ARGS=()
for f in "${FONTS[@]}"; do FONT_ARGS+=("boot/grub/fonts/$f=$FONT_DIR/$f"); done
"$TC/bin/grub-mkstandalone" --directory="$TC/lib/grub/arm64-efi" -O arm64-efi --compress=xz \
    --modules="$MODS" -o "$OUT_DIR/grubaa64.efi" "boot/grub/grub.cfg=$CFG" "${FONT_ARGS[@]}"

# 2) 签名（MOK）
sbsign --key "$SIGN_DIR/keys/MOK.key" --cert "$SIGN_DIR/keys/MOK.crt" \
       --output "$OUT_DIR/grubaa64.efi.signed" "$OUT_DIR/grubaa64.efi"
sbverify --cert "$SIGN_DIR/keys/MOK.crt" "$OUT_DIR/grubaa64.efi.signed"

ls -l "$OUT_DIR"/grubaa64.efi*
