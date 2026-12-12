#!/bin/bash
# 生成 MOK（Machine Owner Key）自签名密钥对，供 TW220 的 shim → MOK → GRUB 链使用
#
# 产物（默认写进 sign/keys/）：
#   MOK.key  —— RSA-2048 私钥（0600，务必自己保存好，丢了就得重新 enroll 一次）
#   MOK.crt  —— PEM 自签名证书（sbsign --cert 用它）
#   MOK.der  —— DER 格式（mokutil --import 用它）
#
# 证书要求（shim 16.1 会检查）：
#   - RSA 2048/3072 + SHA-256
#   - extendedKeyUsage = codeSigning
#   - basicConstraints CA:FALSE（自签单证书，不做 CA）
#
# 用法：bash $HOME/work/tw220/sign/build-scripts/gen-mok-key.sh
set -euo pipefail

OUT_DIR=${OUT_DIR:-$HOME/work/tw220/sign/keys}
CN=${CN:-"TW220 Secure Boot MOK"}
O=${O:-"tw220"}
DAYS=${DAYS:-3650}

mkdir -p "$OUT_DIR"

if [ -s "$OUT_DIR/MOK.key" ] && [ "${FORCE:-0}" != "1" ]; then
    echo ">> $OUT_DIR/MOK.key 已存在，跳过生成（要覆盖请设 FORCE=1）"
    exit 0
fi

openssl req -new -x509 -newkey rsa:2048 -nodes -sha256 -days "$DAYS" \
    -keyout "$OUT_DIR/MOK.key" -out "$OUT_DIR/MOK.crt" \
    -subj "/CN=$CN/O=$O/OU=boot" \
    -addext "basicConstraints=critical,CA:FALSE" \
    -addext "keyUsage=critical,digitalSignature" \
    -addext "extendedKeyUsage=codeSigning"

openssl x509 -in "$OUT_DIR/MOK.crt" -outform DER -out "$OUT_DIR/MOK.der"
chmod 600 "$OUT_DIR/MOK.key"

echo "== 证书信息 =="
openssl x509 -in "$OUT_DIR/MOK.crt" -noout -subject -issuer -dates -serial
openssl x509 -in "$OUT_DIR/MOK.crt" -noout -ext subjectKeyIdentifier 2>/dev/null || true
ls -l "$OUT_DIR"
