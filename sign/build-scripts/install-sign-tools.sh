#!/bin/bash
# 在 Debian 13 arm64 构建机内安装签名工具
#
# 在线安装：直接走 apt
# 离线安装：本仓库 sign/packages/ 已存了三个 .deb，可用 --offline 从本地安装
#
# 用法：
#   sudo bash $HOME/work/tw220/sign/build-scripts/install-sign-tools.sh
#   sudo bash $HOME/work/tw220/sign/build-scripts/install-sign-tools.sh --offline
set -euo pipefail

PKG_DIR="$(cd "$(dirname "$0")/../packages" && pwd)"

if [ "${1:-}" = "--offline" ]; then
    apt-get update
    apt-get install -y "$PKG_DIR"/*.deb
else
    apt-get update
    apt-get install -y sbsigntool efitools mokutil openssl
fi

echo "== 已安装的签名工具 =="
for t in sbsign sbverify sbattach sbvarsign cert-to-efi-sig-list sign-efi-sig-list mokutil openssl; do
    printf '  %-22s %s\n' "$t" "$(command -v "$t" || echo '（无）')"
done
