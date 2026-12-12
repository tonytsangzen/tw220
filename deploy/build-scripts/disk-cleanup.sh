#!/bin/bash
# 阶段 E（清理）：校验 PASS 后删除本次的临时备份目录。
# 前置：$BACKUP_DIR/verify-report.txt 最后一行是 PASS（或显式 --force）。
# 注意：不动历史存档 $HOME/work/tw220/disk-backup/（旧 ESP 出厂备份 + SB 关键件）。
#
# 用法: bash $HOME/work/tw220/deploy/build-scripts/disk-cleanup.sh
set -euo pipefail
BASE="$(cd "$(dirname "$0")/../.." && pwd)"
. "$BASE/deploy/build-scripts/disk-common.sh"

if [ "${1:-}" = "--force" ]; then
    echo "--force：跳过校验结果检查"
else
    [ -f "$BACKUP_DIR/verify-report.txt" ] || { echo "ERROR: 没有 verify-report.txt，先跑 disk-verify.sh" >&2; exit 1; }
    tail -1 "$BACKUP_DIR/verify-report.txt" | grep -q "校验结果: PASS" \
        || { echo "ERROR: 校验未 PASS，拒绝删除备份（要看报告再加 --force）" >&2; exit 1; }
fi

echo "删除临时备份目录：$BACKUP_DIR"
du -sh "$BACKUP_DIR"
rm -rf "$BACKUP_DIR"
echo "已删除。历史存档 work/tw220/disk-backup/（旧 ESP 出厂 tar + SB 关键件 + 旧 GPT 备份）保持原样。"
