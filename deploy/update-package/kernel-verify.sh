#!/bin/bash
# TW220 离线内核升级（EL2 全套）—— 重启后验证（root 运行）
#
# 用法：sudo bash verify.sh [--expect-el1]
# 默认按 EL2 验证（包的默认菜单项就是 EL2）：
#   内核版本与包内 EL2 预期一致 / All CPU(s) started at EL2 + /dev/kvm /
#   ADSP running（CDSP/SLPI 在 EL2 下 -22 是已知缺口，只报信息不算失败）/
#   电池可读 / efivars + rtc0（补丁 0012 的效果）/ msm KMS DSI / renderD128。
# 检测到 EL1 时默认判失败（说明默认项回落了）；确实是手动选 EL1 启动的加 --expect-el1：
#   按 EL1 预期版本 + 三个 DSP running 验证。
# 全部通过 → 状态置 verified；任一失败 → 退出码 1 并提示回滚（不会自动重启）。
set -uo pipefail

EXPECT_EL=el2
for a in "$@"; do
  case "$a" in
    --expect-el1) EXPECT_EL=el1 ;;
    --expect-el2) EXPECT_EL=el2 ;;
    -h|--help) awk 'NR==1{next} /^#/{sub(/^# ?/,""); print; next} {exit}' "$0"; exit 0 ;;
    *) echo "未知参数: $a" >&2; exit 1 ;;
  esac
done

say() { printf '>> %s\n' "$*"; }
fail() { printf '!! %s\n' "$*" >&2; FAILED=1; }
FAILED=0

[ "$(id -u)" -eq 0 ] || { echo "需要 root：sudo bash verify.sh" >&2; exit 1; }
HERE="$(cd "$(dirname "$0")" && pwd)"
STATE_DIR=/var/lib/tw220-update
STATE="$STATE_DIR/state"

EXP_EL1=""
EXP_EL2=""
if [ -f "$STATE" ]; then
  . "$STATE"
  EXP_EL1="${EXPECTED_VERSION_EL1:-}"
  EXP_EL2="${EXPECTED_VERSION_EL2:-}"
fi
if [ -f "$HERE/VERSION.txt" ]; then
  [ -n "$EXP_EL1" ] || EXP_EL1="$(grep '^expected_version_el1:' "$HERE/VERSION.txt" | sed 's/^expected_version_el1: //')"
  [ -n "$EXP_EL2" ] || EXP_EL2="$(grep '^expected_version_el2:' "$HERE/VERSION.txt" | sed 's/^expected_version_el2: //')"
fi

# dmesg 只取一次（dmesg|grep -q 在 pipefail 下会因 SIGPIPE 恒返回 141）
DMESG="$(dmesg)"
if grep -qF 'All CPU(s) started at EL2' <<< "$DMESG"; then
  BOOT_EL=el2
else
  BOOT_EL=el1
fi

say "1/7 启动异常级别（预期 $EXPECT_EL，实际 $BOOT_EL）"
if [ "$BOOT_EL" = "$EXPECT_EL" ]; then
  say "  ✓ $BOOT_EL"
  if [ "$BOOT_EL" = el2 ]; then
    if [ -e /dev/kvm ]; then say "  ✓ /dev/kvm 在位"; else fail "/dev/kvm 缺失（KVM 未初始化）"; fi
  fi
else
  fail "起到的是 $BOOT_EL，预期 $EXPECT_EL —— 默认项可能回落了（查 grubenv el2_pending / Tw220SL）；手动选 EL1 验证请加 --expect-el1"
fi

say "2/7 内核版本"
EXPECTED="$EXP_EL2"
[ "$EXPECT_EL" = el1 ] && EXPECTED="$EXP_EL1"
if [ -n "$EXPECTED" ]; then
  if grep -qF "$EXPECTED" /proc/version; then
    say "  ✓ $(cat /proc/version)"
  else
    fail "运行内核与包不符：$(cat /proc/version)（预期含：$EXPECTED）"
  fi
else
  say "  （无预期版本信息，跳过比对）$(cat /proc/version)"
fi

say "3/7 remoteproc"
if [ "$EXPECT_EL" = el2 ]; then
  # EL2 下只有 ADSP 由内核自启（0011）；CDSP/SLPI 无 iommus 仍 -22，已知缺口不算失败
  ADSP_OK=0
  for r in /sys/class/remoteproc/remoteproc*; do
    [ -d "$r" ] || continue
    n="$(cat "$r/name")"; s="$(cat "$r/state")"
    case "$n" in
      adsp) if [ "$s" = running ]; then ADSP_OK=1; say "  ✓ adsp: $s"; else fail "adsp: $s（应为 running，0011 主机侧 Q6 启动）"; fi ;;
      slpi|cdsp) say "  · $n: $s（EL2 已知缺口，不影响验证）" ;;
    esac
  done
  [ "$ADSP_OK" = 1 ] || fail "没找到 adsp remoteproc 节点"
else
  for r in /sys/class/remoteproc/remoteproc*; do
    [ -d "$r" ] || continue
    n="$(cat "$r/name")"; s="$(cat "$r/state")"
    case "$n" in
      slpi|adsp|cdsp)
        if [ "$s" = running ]; then say "  ✓ $n: $s"; else fail "$n: $s（应为 running）"; fi ;;
    esac
  done
fi

say "4/7 电池（pmic-glink battmgr，最多等 30 秒）"
CAP=""
for i in $(seq 30); do
  CAP="$(cat /sys/class/power_supply/qcom-battmgr-bat/capacity 2>/dev/null || true)"
  [ -n "$CAP" ] && [ "$CAP" -ge 1 ] 2>/dev/null && break
  sleep 1
done
if [ -n "$CAP" ] && [ "$CAP" -ge 1 ] 2>/dev/null; then
  say "  ✓ 电量 ${CAP}%  $(cat /sys/class/power_supply/qcom-battmgr-bat/status 2>/dev/null)"
else
  fail "电池不可读（capacity='${CAP:-空}'）"
fi

say "5/7 EFI 变量 + RTC（补丁 0012：SMCCC client ID）"
if [ "$EXPECT_EL" = el2 ]; then
  NVARS="$(ls /sys/firmware/efi/efivars 2>/dev/null | wc -l)"
  if [ "$NVARS" -ge 10 ]; then
    say "  ✓ efivars $NVARS 个变量可读"
  else
    fail "efivars 只有 ${NVARS:-0} 个变量（qseecom 可能仍 -22）"
  fi
  if [ -d /sys/class/rtc/rtc0 ] && [ -f /proc/driver/rtc ]; then
    say "  ✓ rtc0 在位  $(grep -m1 rtc_time /proc/driver/rtc 2>/dev/null)"
  else
    fail "rtc0 缺失（rtc-pm8xxx 仍 deferred？）"
  fi
else
  say "  （EL1 本来就有 efivars/RTC，跳过）"
fi

say "6/7 显示（msm KMS DSI，最多等 30 秒）"
DSI_OK=0
for i in $(seq 30); do
  DSI="$(ls -d /sys/class/drm/card*-DSI-1 2>/dev/null | head -1)"
  if [ -n "$DSI" ] && [ "$(cat "$DSI/status" 2>/dev/null)" = connected ] && [ "$(cat "$DSI/enabled" 2>/dev/null)" = enabled ]; then
    DSI_OK=1; break
  fi
  sleep 1
done
if [ "$DSI_OK" = 1 ]; then
  say "  ✓ $(basename "$DSI") connected+enabled  fb: $(cat /proc/fb)"
else
  fail "DSI connector 异常（${DSI:-无}）"
fi

say "7/7 GPU（Adreno render node，最多等 60 秒）"
GPU_OK=0
for i in $(seq 60); do
  # 直接读 /proc/modules：lsmod|grep -q 在 pipefail 下会因 SIGPIPE 恒返回 141
  if [ -e /dev/dri/renderD128 ] && grep -q '^msm ' /proc/modules; then GPU_OK=1; break; fi
  sleep 1
done
if [ "$GPU_OK" = 1 ]; then
  say "  ✓ renderD128 + msm 已加载"
else
  fail "renderD128 或 msm 缺失"
  say "  诊断：$(systemctl is-active tw220-gpu.service 2>/dev/null)  /dev/dri: $(ls /dev/dri 2>/dev/null | tr '\n' ' ')"
fi

echo
if [ "$FAILED" = 0 ]; then
  if [ -f "$STATE" ]; then
    sed -i 's/^STATUS=.*/STATUS=verified/' "$STATE"
    echo "$(date '+%F %T') verified TS=${TS:-?} EL=$BOOT_EL" >> "$STATE_DIR/verify.log"
  fi
  say "全部通过 ✓（状态 verified，$BOOT_EL）"
  exit 0
else
  say "验证失败。回滚：sudo bash rollback.sh --reboot"
  [ -f "$STATE" ] && sed -i 's/^STATUS=.*/STATUS=verify-failed/' "$STATE"
  exit 1
fi