#!/bin/bash
# debian VM 内：并行预取 apt 依赖 .deb 到缓存，再交由 apt 安装（apt 自身校验哈希）
set -u
PKGS="build-essential bc bison flex libssl-dev libelf-dev cpio kmod rsync xz-utils libncurses-dev pkgconf"
CACHE=/var/cache/apt/archives
rm -rf /var/tmp/debcache && mkdir -p "$CACHE"

apt-get install -y --print-uris $PKGS 2>/dev/null > /var/tmp/uris.txt
python3 - <<'EOF' > /var/tmp/jobs.txt
import re
for line in open('/var/tmp/uris.txt'):
    m = re.match(r"('([^']+)') (.*)$", line.rstrip('\n'))
    if not m:
        continue
    url = m.group(2)
    rest = m.group(3).split()
    if not rest:
        continue
    print(url, rest[0])
EOF
echo "packages: $(wc -l < /var/tmp/jobs.txt)"

xargs -P 24 -n 2 bash -c '
  f=/var/cache/apt/archives/$2
  [ -s "$f" ] && exit 0
  curl -sL --retry 6 --retry-delay 2 -o "$f.part" "$1" && mv "$f.part" "$f"' _ < /var/tmp/jobs.txt

echo "--- cached: $(ls /var/cache/apt/archives/*.deb 2>/dev/null | wc -l) debs"
apt-get install -y $PKGS
