#!/bin/bash
# Ubuntu 26.04.1 LTS rootfs 构建 · 阶段 0：基线展开 + chroot 环境 + apt 源
#
# 在 arm64 构建机上以 root 跑：
#   sudo bash $HOME/work/tw220/rootfs/build-scripts/ubuntu-2604/00-chroot-env.sh
#
# 基线：ubuntu-base-26.04.1-base-arm64.tar.gz（官方 SHA256SUMS 已校验）
# 产物：/var/tmp/u2604（chroot 根）
set -euo pipefail

BASE_TARBALL=${BASE_TARBALL:-/var/tmp/ubuntu-base-26.04.1-base-arm64.tar.gz}
ROOT=${ROOT:-/var/tmp/u2604}
# 基线 rootfs 没有 CA 证书包，HTTPS 会 certificate verify failed；先用 http，装完 ca-certificates 再切 https
MIRROR=${MIRROR:-http://mirrors.aliyun.com/ubuntu}
SUITE=${SUITE:-resolute}

say() { printf '>> %s\n' "$*"; }

[ "$(id -u)" -eq 0 ] || { echo "需要 root（sudo）" >&2; exit 1; }
[ -s "$BASE_TARBALL" ] || { echo "缺基线包：$BASE_TARBALL" >&2; exit 1; }

say "展开基线 → $ROOT"
# 上一轮可能留着 bind mount，先拆（否则 rm -rf 会顺着 bind 删掉宿主 /dev 里的设备节点）
for m in dev/pts dev proc sys; do
  mountpoint -q "$ROOT/$m" 2>/dev/null && umount -l "$ROOT/$m" || true
done
if mount | grep -q " $ROOT/"; then
  echo "仍有挂载点残留在 $ROOT，拒绝 rm -rf（否则会删宿主 /dev）" >&2
  mount | grep " $ROOT/"
  exit 1
fi
rm -rf "$ROOT"; mkdir -p "$ROOT"
tar -xpzf "$BASE_TARBALL" -C "$ROOT"

say "写 apt 源（$MIRROR, suite=$SUITE）"
cat > "$ROOT/etc/apt/sources.list" <<EOF
deb $MIRROR $SUITE main restricted universe multiverse
deb $MIRROR $SUITE-updates main restricted universe multiverse
deb $MIRROR $SUITE-security main restricted universe multiverse
EOF
rm -rf "$ROOT/etc/apt/sources.list.d"/*
mkdir -p "$ROOT/etc/apt/apt.conf.d"
cat > "$ROOT/etc/apt/apt.conf.d/99chroot" <<'EOF'
APT::Install-Recommends "true";
Dpkg::Options { "--force-confdef"; "--force-confold"; }
EOF

say "DNS / policy-rc.d（chroot 里不许起服务）"
# 官方 rootfs 把 /etc/resolv.conf 软链到 ../run/systemd/resolve/stub-resolv.conf，
# 而 rootfs 里没有 systemd-resolved —— 软链悬空，直接 '>' 写会 ENOENT。先删链再写。
rm -f "$ROOT/etc/resolv.conf"
printf 'nameserver 223.5.5.5\nnameserver 1.1.1.1\n' > "$ROOT/etc/resolv.conf"
cat > "$ROOT/usr/sbin/policy-rc.d" <<'EOF'
#!/bin/sh
exit 101
EOF
chmod +x "$ROOT/usr/sbin/policy-rc.d"

say "挂 /dev /dev/pts /proc /sys"
for m in dev dev/pts proc sys; do
  mkdir -p "$ROOT/$m"
  mountpoint -q "$ROOT/$m" || mount --bind "/$m" "$ROOT/$m"
done

say "apt update"
chroot "$ROOT" apt-get update -qq

say "基线信息"
chroot "$ROOT" sh -c '. /etc/os-release; echo "$PRETTY_NAME / $VERSION_CODENAME"; dpkg -l | grep -c "^ii"'
