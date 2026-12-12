#!/bin/zsh
# Usage: tw220-run.sh "<command>" [timeout-seconds] [ip]
# Env: TW220_USER（默认 tw220）/ TW220_PASS（必填，设备密码）/ TW220_IP（设备 IP，也可用第 3 参数）。
# Outer expect handles ssh password; remote sudo gets password via pipe.
CMD="$1"; TIMEOUT="${2:-120}"; IP="${3:-${TW220_IP:?请提供设备 IP（第 3 参数或 TW220_IP 环境变量）}}"
DEV_USER=${TW220_USER:-tw220}
DEV_PASS=${TW220_PASS:?请设置 TW220_PASS 环境变量（设备密码）}
B64=$(printf '%s' "$CMD" | base64 | tr -d '\n')
expect -c "
set timeout $TIMEOUT
log_user 1
spawn zsh -c \"ssh -o StrictHostKeyChecking=no -o ConnectTimeout=10 $DEV_USER@$IP 'echo $DEV_PASS | sudo -S bash -c \\\"echo $B64 | base64 -d | bash\\\"'\"
expect {
    \"password:\" { send \"$DEV_PASS\r\"; exp_continue }
    eof
}
catch wait result
exit \[lindex \$result 3\]
" 2>/dev/null