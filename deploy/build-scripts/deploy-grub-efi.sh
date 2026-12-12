#!/bin/bash
# 部署去掉了 USB 键盘提示行的新 GRUB EFI（已用 MOK 重签）
set -e
TS=$(date +%Y%m%d%H%M%S)
for p in /boot/efi/EFI/Boot/grubaa64.efi /boot/efi/EFI/tw220/grubaa64.efi; do
    cp -a "$p" "$p.bak.$TS"
    install -m 0644 /tmp/grub_new.efi "$p"
done
sync
echo "== 新文件"
sha256sum /boot/efi/EFI/Boot/grubaa64.efi /boot/efi/EFI/tw220/grubaa64.efi
echo "== 目录"
ls -l /boot/efi/EFI/Boot/
