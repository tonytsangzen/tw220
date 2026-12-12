#!/bin/bash
# TW220：把 BOOT(p2) 和 EWOKOS(p3) 设为默认挂载
set -e

BOOT_PU=818edf0c-8df4-4c16-8f25-908fd4b4ce26
EWO_PU=fb883841-387a-4199-8513-4974f5d2da10

cp -a /etc/fstab "/etc/fstab.bak.$(date +%Y%m%d%H%M%S)"
mkdir -p /mnt/boot /mnt/ewokos

# 幂等：先删掉旧的同名条目
sed -i "/${BOOT_PU}/d; /${EWO_PU}/d" /etc/fstab

cat >> /etc/fstab <<EOF
PARTUUID=${BOOT_PU}  /mnt/boot    vfat  noatime,nofail,fmask=0022,dmask=0022,codepage=437,iocharset=ascii,shortname=mixed,errors=remount-ro  0 2
PARTUUID=${EWO_PU}  /mnt/ewokos  ext3  noatime,nofail  0 2
EOF

systemctl daemon-reload
mount /mnt/boot
mount /mnt/ewokos

echo "== fstab"
cat /etc/fstab
echo "== findmnt"
findmnt /mnt/boot /mnt/ewokos
echo "== BOOT 内容"
ls /mnt/boot
echo "== EWOKOS 内容"
ls /mnt/ewokos | head -15
echo "== 挂载单元"
systemctl is-active mnt-boot.mount mnt-ewokos.mount
