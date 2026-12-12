#!/bin/zsh
# push-file.sh <localfile> <remotepath> [ip]
# 经 ssh-exec 通道用 base64 分块传文件（tw220 的 scp/SFTP 子系统会挂起，ssh-exec 正常）。
# 远端解码后校验 sha256，与本地一致才算成功。需要 tw220-run.sh 同目录。
set -eu
LOCAL="$1"; REMOTE="$2"; IP="${3:-${TW220_IP:?请提供设备 IP（第 3 参数或 TW220_IP 环境变量）}}"
HERE=${0:A:h}
RUN="$HERE/tw220-run.sh"
[ -f "$LOCAL" ] || { echo "no such file: $LOCAL" >&2; exit 2; }

TMPD=$(mktemp -d)
trap 'rm -rf "$TMPD"' EXIT
base64 -i "$LOCAL" | tr -d '\n' > "$TMPD/f.b64"
split -b 20000 "$TMPD/f.b64" "$TMPD/chunk_"

first=1
for c in "$TMPD"/chunk_*; do
  data=$(cat "$c")
  if [ "$first" = 1 ]; then op='>'; first=0; else op='>>'; fi
  "$RUN" "printf '%s' '$data' $op '$REMOTE.b64'" 90 "$IP" >/dev/null 2>&1
done

LOCAL_SHA=$(sha256sum "$LOCAL" | awk '{print $1}')
OUT=$("$RUN" "base64 -d '$REMOTE.b64' > '$REMOTE' && rm -f '$REMOTE.b64' && sha256sum '$REMOTE'" 90 "$IP" 2>/dev/null | grep -oE '[0-9a-f]{64}' | head -1)
if [ "$OUT" = "$LOCAL_SHA" ]; then
  echo "PUSH_OK $REMOTE ($LOCAL_SHA)"
else
  echo "PUSH_FAIL $REMOTE local=$LOCAL_SHA remote=$OUT" >&2
  exit 1
fi