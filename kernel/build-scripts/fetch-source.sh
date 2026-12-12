#!/bin/bash
# 分块并发下载：该环境单连接约 20KB/s，多连接可叠加
set -u
URL="$1"; OUT="$2"; N="${3:-48}"
SIZE=$(curl -sIL --max-time 60 "$URL" | awk 'tolower($1)=="content-length:"{v=$2} END{gsub("\r","",v); print v}')
[ -z "$SIZE" ] && { echo "no content-length"; exit 1; }
CHUNK=$(( (SIZE + N - 1) / N ))
export URL SIZE CHUNK
export DL="${OUT}.parts"
rm -rf "$DL"; mkdir -p "$DL"
echo "size=$SIZE chunks=$N chunk=$CHUNK"
seq 0 $((N-1)) | xargs -P "$N" -n 1 bash "$(dirname "$0")/chunk-worker.sh" || { echo "chunk download failed"; exit 1; }
cat "$DL"/part_* > "$OUT"
GOT=$(stat -f%z "$OUT")
[ "$GOT" -eq "$SIZE" ] || { echo "size mismatch: got $GOT want $SIZE"; exit 1; }
rm -rf "$DL"
echo "ok $OUT $GOT"
