#!/bin/bash
# Ubuntu 26.04.1 LTS rootfs 构建 · 阶段 4：打包 + 清单
#
# 在 arm64 构建机上以 root 跑：
#   sudo bash $HOME/work/tw220/rootfs/build-scripts/ubuntu-2604/40-package-rootfs.sh
#
# 产物（默认）：
#   /var/tmp/ubuntu-2604-rootfs.tar.zst      整树（zstd，含 xattr/ACL/硬链接）
#   /var/tmp/ubuntu-2604-rootfs.tar.zst.sha256
#   /var/tmp/ubuntu-2604-manifest.txt        包清单 + 关键版本
set -euo pipefail

ROOT=${ROOT:-/var/tmp/u2604}
OUT=${OUT:-/var/tmp/ubuntu-2604-rootfs.tar.zst}
say() { printf '>> %s\n' "$*"; }

[ -d "$ROOT/etc" ] || { echo "chroot 不存在：$ROOT" >&2; exit 1; }
[ "$(id -u)" -eq 0 ] || { echo "需要 root（sudo）" >&2; exit 1; }

say "拆掉 chroot 的 bind mount（否则 tar 会把宿主 /proc /sys /dev 卷进镜像）"
for m in dev/pts dev proc sys; do
  mountpoint -q "$ROOT/$m" 2>/dev/null && umount -l "$ROOT/$m" || true
done
if mount | grep -q " $ROOT/"; then
  echo "仍有挂载点残留，停止打包" >&2; mount | grep " $ROOT/"; exit 1
fi

say "打包前体检"
[ ! -e "$ROOT/usr/sbin/policy-rc.d" ] || { echo "policy-rc.d 还在，先跑 20-configure-system.sh" >&2; exit 1; }
[ -s "$ROOT/etc/fstab" ] || { echo "fstab 缺失" >&2; exit 1; }
[ -x "$ROOT/usr/bin/gnome-shell" ] || [ -x "$ROOT/usr/bin/gnome-shell" ] || echo "  ! gnome-shell 不在（继续）"

say "清缓存 / 临时文件"
chroot "$ROOT" apt-get clean || true
rm -rf "$ROOT"/var/lib/apt/lists/* "$ROOT"/tmp/* "$ROOT"/var/tmp/* "$ROOT"/var/cache/apt/archives/*.deb

say "包清单"
{
  chroot "$ROOT" bash -c '. /etc/os-release; echo "# $PRETTY_NAME ($VERSION_CODENAME)"; echo "# generated: '"$(date -u +%FT%TZ)"'"; dpkg -l | awk "/^ii/{print \$2\" \"\$3}"'
  echo "## 包数: $(chroot "$ROOT" dpkg -l | grep -c '^ii')"
  echo "## 体积: $(du -sh "$ROOT" | awk '{print $1}')"
} > /var/tmp/ubuntu-2604-manifest.txt

say "打包（zstd -T0）"
tar -C "$ROOT" --numeric-owner -caf "$OUT" .
sha256sum "$OUT" > "$OUT.sha256"

say "产物"
ls -lh "$OUT" "$OUT.sha256" /var/tmp/ubuntu-2604-manifest.txt
cat "$OUT.sha256"
