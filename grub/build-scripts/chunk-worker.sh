#!/bin/bash
# 单个分片下载 worker
set -u
i=$1
s=$(( i * CHUNK ))
e=$(( s + CHUNK - 1 ))
[ "$e" -ge "$SIZE" ] && e=$(( SIZE - 1 ))
[ "$s" -ge "$SIZE" ] && exit 0
f=$DL/part_$(printf %03d "$i")
curl -sL --retry 6 --retry-delay 2 --max-time 900 -r "$s-$e" -o "$f" "$URL" || exit 1
[ -s "$f" ] || exit 1
