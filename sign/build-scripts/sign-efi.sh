#!/bin/bash
# 用 MOK 密钥给 GRUB（以及后续的其他 EFI 载荷 / UKI）签名
#
# 用法：
#   bash $HOME/work/tw220/sign/build-scripts/sign-efi.sh <待签文件> [输出文件]
#
# 默认签 grub/out/grubaa64.efi → sign/out/grubaa64.efi.signed
set -euo pipefail

BASE="$(cd "$(dirname "$0")/.." && pwd)"
KEY_DIR=${KEY_DIR:-$BASE/keys}
OUT_DIR=${OUT_DIR:-$BASE/out}

IN=${1:-$HOME/work/tw220/grub/out/grubaa64.efi}
OUT=${2:-$OUT_DIR/$(basename "$IN").signed}
mkdir -p "$(dirname "$OUT")"

echo "== 签名前 =="
sbverify --list "$IN" 2>&1 || echo "  （无签名，符合预期）"

sbsign --key "$KEY_DIR/MOK.key" --cert "$KEY_DIR/MOK.crt" --output "$OUT" "$IN"

echo "== 签名后校验 =="
sbverify --cert "$KEY_DIR/MOK.crt" "$OUT"
sbverify --list "$OUT"

echo "== 产物 =="
ls -l "$IN" "$OUT"
sha256sum "$OUT" | tee "$OUT.sha256"
