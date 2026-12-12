#!/bin/bash
# 生成 TW220 Recovery initramfs：busybox-static → shell，**自带 Wi-Fi 全栈**
#
# 为什么要把 wifi 打进 initrd：
#   recovery 的使用场景就是 rootfs（sda5）挂掉/起不来，此时 sda5 上的
#   /usr/lib/modules 与 /lib/firmware 都不可信，所以 ath11k 依赖闭包模块、
#   WCN6855 固件、wpa_supplicant/iw 必须全部在 initrd 内自带 —— 不依赖挂 rootfs。
#
# 在 arm64 构建机（推荐 Debian 13）里跑，依赖：
#   - busybox-static（apt install busybox-static，VM 里一般已有）
#   - wifi 用户态包解在 /var/tmp/recwifi/pkg（见 README 12.2 节的 apt-get download）
#
# 用法：bash $HOME/work/tw220/deploy/build-scripts/build-initramfs.sh
#   可选环境变量：WIFI=0 只做最小 busybox 版（回退用）、MODVER / MODTAR / FWDIR / WIFI_PKG
set -euo pipefail

BASE="$(cd "$(dirname "$0")/.." && pwd)"
OUT_DIR=${OUT_DIR:-$BASE/out}
ROOT=${ROOT:-/var/tmp/initrd-root}
BB=${BB:-/bin/busybox}

WIFI=${WIFI:-1}
MODVER=${MODVER:-7.2.12}
MODTAR=${MODTAR:-$BASE/../kernel/out/modules-7.2.12.tar.gz}
DEPCACHE=${DEPCACHE:-/var/tmp/recwifi/$MODVER.modules.dep}
FWDIR=${FWDIR:-$BASE/firmware}
WIFI_PKG=${WIFI_PKG:-/var/tmp/recwifi/pkg}
# 模块闭包目标：ath11k_pci（wifi）+ vfat（recovery 挂镜像分区用；NLS_CP437=y builtin）
MOD_TARGETS="kernel/drivers/net/wireless/ath/ath11k/ath11k_pci.ko.xz
kernel/fs/fat/vfat.ko.xz"

[ -x "$BB" ] || { echo "缺 $BB，请先 apt install busybox-static" >&2; exit 1; }
mkdir -p "$OUT_DIR"
rm -rf "$ROOT"
mkdir -p "$ROOT"/{bin,sbin,dev,proc,sys,tmp,run,lib,etc}

# ---------- busybox ----------
cp "$BB" "$ROOT/bin/busybox"
for applet in sh ls cat mount umount dmesg sleep uname echo printf mkdir ln rm cp mv ps grep sed awk \
              head tail tr wc cut sort readlink basename dirname modprobe insmod rmmod lsmod \
              ifconfig ip route udhcpc ping wget vi sync dd mknod kill killall pkill free date find \
              chmod chown touch df du tar gzip xz; do
    ln -sf busybox "$ROOT/bin/$applet"
done
install -m 0755 "$BASE/initramfs-init" "$ROOT/init"

# ---------- 离线恢复执行端（/bin/recovery-run） ----------
# PARTUUID 从 disk-layout.conf 注入（单一来源），避免两处硬编码。
. "$BASE/build-scripts/disk-layout.conf"
install -m 0755 "$BASE/initramfs-recovery" "$ROOT/bin/recovery-run"
sed -i -e "s/@LINUX_PARTUUID@/$LINUX_PARTUUID/g" \
       -e "s/@BOOT_PARTUUID@/$BOOT_PARTUUID/g" \
       -e "s/@RECOVERY_PARTUUID@/$RECOVERY_PARTUUID/g" \
       "$ROOT/bin/recovery-run"
grep -q "$LINUX_PARTUUID" "$ROOT/bin/recovery-run" \
    || { echo "recovery-run 的 PARTUUID 注入失败" >&2; exit 1; }

# e2fsprogs：resize2fs（rootfs 镜像撑满分区）+ e2fsck（写后校验），连同依赖库
MARCH=aarch64-linux-gnu
mkdir -p "$ROOT/bin" "$ROOT/lib/$MARCH"
for b in resize2fs e2fsck; do
    BIN=$(command -v "$b" || true)
    [ -x "${BIN:-}" ] || { echo "VM 里缺 $b（apt install e2fsprogs）" >&2; exit 1; }
    install -m 0755 "$BIN" "$ROOT/bin/$b"
done
e2fs_libs=$(for b in resize2fs e2fsck; do ldd "$ROOT/bin/$b"; done \
    | awk '/=> \//{print $3} /^\t\/lib\/ld-/{print $1}' | sort -u)
for lib in $e2fs_libs; do
    case "$lib" in
        */ld-linux-aarch64.so.1) : ;;   # wifi 段已装（WIFI=0 时这里兜底装）
        *)
            real=$(readlink -f "$lib")
            install -m 0644 "$real" "$ROOT/lib/$MARCH/$(basename "$lib")"
            ;;
    esac
done
[ -e "$ROOT/lib/ld-linux-aarch64.so.1" ] || \
    install -m 0755 /lib/ld-linux-aarch64.so.1 "$ROOT/lib/ld-linux-aarch64.so.1"
ldconfig -r "$ROOT" 2>/dev/null || true
echo "== e2fsprogs: resize2fs + e2fsck + $(ls "$ROOT/lib/$MARCH" | wc -l) 个库"

# ---------- Wi-Fi 载荷 ----------
if [ "$WIFI" != "0" ]; then
    echo "== Wi-Fi 载荷 =="

    # 1) 模块闭包：ath11k_pci → ath11k/mac80211/cfg80211/rfkill/qmi_helpers/mhi/libarc4
    #               + vfat → fat（RECOVERY 分区挂载）
    [ -s "$MODTAR" ] || { echo "缺模块包 $MODTAR" >&2; exit 1; }
    mkdir -p "$(dirname "$DEPCACHE")"
    if [ ! -s "$DEPCACHE" ]; then
        echo "   抽 modules.dep ..."
        tmpd=$(mktemp -d)
        tar -xzf "$MODTAR" -C "$tmpd" "$MODVER/modules.dep"
        mv "$tmpd/$MODVER/modules.dep" "$DEPCACHE"
        rm -rf "$tmpd"
    fi

    WORK=/var/tmp/initramfs-modlist
    rm -rf "$WORK"; mkdir -p "$WORK"
    TARGET_ARGS=""
    for t in $MOD_TARGETS; do TARGET_ARGS="$TARGET_ARGS --target $t"; done
    python3 "$BASE/build-scripts/initramfs-module-closure.py" \
        --dep "$DEPCACHE" $TARGET_ARGS \
        --list-out "$WORK/list.txt" --dep-out "$WORK/modules.dep" | sed 's/^/   /'

    echo "   从 $(basename "$MODTAR") 里按闭包挑成员（单次流式扫整包）..."
    mapfile -t ARGS < <(sed "s|^|$MODVER/|" "$WORK/list.txt")
    mkdir -p "$ROOT/lib/modules"
    tar -xzf "$MODTAR" -C "$ROOT/lib/modules" "${ARGS[@]}"
    install -m 0644 "$WORK/modules.dep" "$ROOT/lib/modules/$MODVER/modules.dep"
    # 再跑一次 depmod 生成 .bin 索引（busybox 读文本 modules.dep，kmod 读 .bin，两边都齐）
    depmod -b "$ROOT" "$MODVER" 2>/dev/null || echo "   (depmod 报缺 modules.order/builtin，属正常，文本 dep 已可用)"
    echo "   模块: $(find "$ROOT/lib/modules" -name '*.ko*' | wc -l) 个, $(du -sh "$ROOT/lib/modules" | cut -f1)"

    # 2) 固件（ath11k/WCN6855/hw2.1：amss.bin / m3.bin / board-2.bin / regdb.bin）
    [ -d "$FWDIR/ath11k" ] || { echo "缺固件目录 $FWDIR/ath11k" >&2; exit 1; }
    mkdir -p "$ROOT/lib/firmware"
    cp -a "$FWDIR/ath11k" "$ROOT/lib/firmware/ath11k"
    echo "   固件: $(du -sh "$ROOT/lib/firmware/ath11k" | cut -f1)"

    # 3) 用户态：wpa_supplicant / wpa_cli / iw + 动态库
    for b in wpa_supplicant wpa_cli iw; do
        [ -x "$WIFI_PKG/usr/sbin/$b" ] || { echo "缺 $WIFI_PKG/usr/sbin/$b（先按 README 12.2 解包）" >&2; exit 1; }
        install -m 0755 "$WIFI_PKG/usr/sbin/$b" "$ROOT/bin/$b"
    done
    install -m 0755 "$BASE/initramfs-wifi" "$ROOT/bin/wifi"

    MARCH=aarch64-linux-gnu
    mkdir -p "$ROOT/lib/$MARCH" "$ROOT/etc"
    libs=$(for b in wpa_supplicant wpa_cli iw; do
        LD_LIBRARY_PATH="$WIFI_PKG/lib/$MARCH:$WIFI_PKG/usr/lib/$MARCH" ldd "$ROOT/bin/$b"
    done | awk '/=> \//{print $3} /^\t\/lib\/ld-/{print $1}' | sort -u)
    for lib in $libs; do
        case "$lib" in
            */ld-linux-aarch64.so.1) install -m 0755 "$lib" "$ROOT/lib/ld-linux-aarch64.so.1" ;;
            *)
                real=$(readlink -f "$lib")
                soname=$(basename "$lib")
                install -m 0644 "$real" "$ROOT/lib/$MARCH/$soname"
                ;;
        esac
    done
    ldconfig -r "$ROOT" 2>/dev/null || true
    echo "   用户态库: $(du -sh "$ROOT/lib/$MARCH" | cut -f1) / $(ls "$ROOT/lib/$MARCH" | wc -l) 个文件"
fi

# ---------- 打包 ----------
# 打包前自检：modules.dep 里每个依赖目标都必须在 initrd 里真实存在
if [ "$WIFI" != "0" ]; then
    miss=0
    while read -r dep_mod; do
        [ -f "$ROOT/lib/modules/$MODVER/$dep_mod" ] || { echo "缺模块文件: $dep_mod" >&2; miss=1; }
    done < <(python3 - "$ROOT/lib/modules/$MODVER/modules.dep" <<'PY'
import sys
for line in open(sys.argv[1]):
    if ':' not in line:
        continue
    head, _, rest = line.partition(':')
    print(head)
    for dep in rest.split():
        print(dep)
PY
    )
    [ "$miss" = 0 ] && echo "== 自检：modules.dep 引用的模块文件全部存在 ==" || exit 1
fi

# cpio newc + gzip（内核 CONFIG_RD_GZIP=y）
( cd "$ROOT" && find . -print0 | cpio --null -o -H newc 2>/dev/null | gzip -9 ) > "$OUT_DIR/initrd.img"

echo
ls -lh "$OUT_DIR/initrd.img"
echo "== 顶层清单 =="
zcat "$OUT_DIR/initrd.img" | cpio -t 2>/dev/null | awk -F/ 'NF<=3' | sort | head -30
