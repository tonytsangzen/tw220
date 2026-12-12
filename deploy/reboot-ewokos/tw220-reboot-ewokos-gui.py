#!/usr/bin/env python3
"""「重启到 EwokOS」桌面入口：GNOME 确认对话框 -> 写一次性启动标志 -> 重启。

由 /usr/share/applications/tw220-reboot-ewokos.desktop 拉起（普通用户 tw220）。
提权只用于写标志（pkexec tw220-boot-flag，polkit 免密规则）；重启用
systemctl reboot 走 logind，本地活跃会话本来就允许，不需要 root。

  --dry-run  弹窗与流程照走，写标志/重启只打印不执行（部署验证用）
"""
import os
import subprocess
import sys

import gi
gi.require_version("Gtk", "3.0")
from gi.repository import Gtk

DRY = "--dry-run" in sys.argv
HELPER = "/usr/local/libexec/tw220-boot-flag"


def confirm():
    dlg = Gtk.MessageDialog(
        modal=True,
        message_type=Gtk.MessageType.WARNING,
        buttons=Gtk.ButtonsType.NONE,
        text="重启到 EwokOS？")
    dlg.format_secondary_text(
        "设备将立即重启并进入 EwokOS（原厂微内核系统）。\n"
        "这是一次性启动：在 EwokOS 里再重启会自动回到 Ubuntu。")
    dlg.add_button("取消", Gtk.ResponseType.CANCEL)
    btn = dlg.add_button("重启到 EwokOS", Gtk.ResponseType.OK)
    btn.get_style_context().add_class("destructive-action")
    resp = dlg.run()
    dlg.destroy()
    return resp == Gtk.ResponseType.OK


def error(msg):
    dlg = Gtk.MessageDialog(
        modal=True, message_type=Gtk.MessageType.ERROR,
        buttons=Gtk.ButtonsType.CLOSE, text="无法设置启动标志")
    dlg.format_secondary_text(msg)
    dlg.run()
    dlg.destroy()


def set_flag():
    cmd = [HELPER, "ewokos"] if os.geteuid() == 0 else ["pkexec", HELPER, "ewokos"]
    if DRY:
        print("dry-run: would run %s" % cmd)
        return True
    return subprocess.run(cmd).returncode == 0


def main():
    if not confirm():
        return 0
    if not set_flag():
        error("写 ESP grubenv 失败（pkexec 被取消或 ESP 未挂载）。\n未重启，系统保持现状。")
        return 1
    if DRY:
        print("dry-run: would run ['systemctl', 'reboot']")
        return 0
    subprocess.run(["systemctl", "reboot"])
    return 0


if __name__ == "__main__":
    sys.exit(main())