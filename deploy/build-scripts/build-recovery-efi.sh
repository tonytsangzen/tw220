#!/bin/bash
# 构建 TW220 Recovery EFI（deploy/recovery-efi）并 MOK 签名。
# 前置：deploy/out/sc8280xp-ntmer-tw220.dtb 已由内核树重建（含 /chosen
#       linux,initrd-start/end 占位属性，见 build 脚本输出校验）。
# 用法: bash $HOME/work/tw220/deploy/build-scripts/build-recovery-efi.sh
set -euo pipefail

BASE="$(cd "$(dirname "$0")/../.." && pwd)"
REC=$BASE/deploy/recovery-efi
OUT=$BASE/deploy/out
SIGN=$BASE/sign/keys

DTB=$OUT/sc8280xp-ntmer-tw220.dtb
[ -s "$DTB" ] || { echo "缺 $DTB —— 先在内核树重建 dtb（chosen 带 initrd 占位）" >&2; exit 1; }
dtc -I dtb -O dts "$DTB" 2>/dev/null | grep "linux,initrd-start" >/dev/null \
    || { echo "dtb 里没有 initrd 占位属性——dtb 是旧版，先重编" >&2; exit 1; }

echo "== make（aarch64-linux-gnu-gcc，VM 内）"
make -C "$REC" clean >/dev/null
make -C "$REC" 2>&1 | sed 's/^/   /'

echo "== MOK 签名"
sbsign --key "$SIGN/MOK.key" --cert "$SIGN/MOK.crt" \
    --output "$OUT/rec-BOOTAA64.efi.signed" "$REC/BOOTAA64.EFI"
sbverify --cert "$SIGN/MOK.crt" "$OUT/rec-BOOTAA64.efi.signed"

ls -l "$REC/BOOTAA64.EFI" "$OUT/rec-BOOTAA64.efi.signed"
sha256sum "$OUT/rec-BOOTAA64.efi.signed"
