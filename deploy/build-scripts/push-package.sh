#!/bin/bash
# TW220 离线包断点续传推送（宿主侧运行）
#
# 用法：bash deploy/build-scripts/push-package.sh <包.tar.gz> [ip]
#
# 防断网设计：
#   - 8MB 分块经 ssh-exec 流式传输（本机 scp/SFTP 会挂起，exec 通道正常）
#   - 每块传完立即远端 sha256 校验，不符重传（最多 3 次）
#   - 续传以【设备端已有块的哈希】为准：中断/断网/设备重启后重跑同一命令，
#     已校验的块自动跳过，只补缺块（无需本地状态文件）
#   - 全部块齐 → 设备端重组 + 整包 sha256 校验 → 删块
#   - 整包已在设备且哈希一致 → 直接 PUSH_OK（幂等）
#   - SSH 用密码认证 + ControlMaster 复用（设备 sshd 对频繁重认证有限流）
set -euo pipefail

PKG="${1:?用法: push-package.sh <包.tar.gz> [ip]}"
IP="${2:-${TW220_IP:?请提供设备 IP（第 2 参数或 TW220_IP 环境变量）}}"
DEV_USER="${TW220_USER:-tw220}"
DEV_PASS="${TW220_PASS:?请设置 TW220_PASS 环境变量（设备密码）}"
RDIR=/var/tmp/tw220-update
CHUNK=8388608
BASE="$(basename "$PKG")"

[ -f "$PKG" ] || { echo "无此文件: $PKG" >&2; exit 1; }

rsh() {
  sshpass -p "$DEV_PASS" ssh \
    -o StrictHostKeyChecking=no -o ConnectTimeout=10 \
    -o PreferredAuthentications=password -o PubkeyAuthentication=no \
    -o NumberOfPasswordPrompts=1 \
    -o ControlMaster=auto -o ControlPath=/tmp/tw220-cm-%C -o ControlPersist=1800 \
    "$DEV_USER@$IP" "$@"
}

say() { printf '>> %s\n' "$*"; }

LOCAL_SHA="$(sha256sum "$PKG" | awk '{print $1}')"
say "包: $BASE ($(du -h "$PKG" | awk '{print $1}'))  sha256: $LOCAL_SHA"

rsh "mkdir -p '$RDIR/chunks'"

# 整包已在且一致 → 幂等返回
REMOTE_PKG_SHA="$(rsh "sha256sum '$RDIR/$BASE' 2>/dev/null || true" | awk '{print $1}')"
if [ "$REMOTE_PKG_SHA" = "$LOCAL_SHA" ]; then
  say "设备已有完整包且哈希一致，跳过传输"
  echo "PUSH_OK $RDIR/$BASE"
  exit 0
fi

TMPD="$(mktemp -d)"
trap 'rm -rf "$TMPD"' EXIT
split -b "$CHUNK" -a 3 "$PKG" "$TMPD/c_"
( cd "$TMPD" && sha256sum c_* > sums )
TOTAL="$(wc -l < "$TMPD/sums" | tr -d ' ')"
say "分块: $TOTAL × 8MB"

# 设备端已有块的哈希 = 续传基准
rsh "cd '$RDIR/chunks' && sha256sum c_* 2>/dev/null || true" > "$TMPD/remote_sums"

n=0 skipped=0
while read -r sha name; do
  n=$((n+1))
  if grep -q "^$sha  $name$" "$TMPD/remote_sums"; then
    skipped=$((skipped+1))
    continue
  fi
  ok=0
  for try in 1 2 3; do
    got="$(rsh "cat > '$RDIR/chunks/$name' && sha256sum '$RDIR/chunks/$name'" < "$TMPD/$name" | awk '{print $1}')" || got=""
    if [ "$got" = "$sha" ]; then ok=1; break; fi
    say "  块 $name 第 $try 次传输校验不符，重传"
  done
  [ "$ok" = 1 ] || { echo "!! 块 $name 三次传输均失败" >&2; exit 1; }
  echo "$sha  $name" >> "$TMPD/remote_sums"
  printf '>> [%d/%d] %s ✓\n' "$n" "$TOTAL" "$name"
done < "$TMPD/sums"
say "传输完成（本次续传跳过 $skipped 块）"

say "设备端重组 + 整包校验"
ASM_SHA="$(rsh "cd '$RDIR' && cat chunks/c_* > '$BASE' && sha256sum '$BASE'" | awk '{print $1}')"
[ "$ASM_SHA" = "$LOCAL_SHA" ] || { echo "!! 整包校验失败: $ASM_SHA != $LOCAL_SHA（块保留，可重跑续传）" >&2; exit 1; }
rsh "rm -rf '$RDIR/chunks'"
echo "PUSH_OK $RDIR/$BASE ($LOCAL_SHA)"