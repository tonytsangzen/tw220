// TW220：把「重启到 EwokOS」注入顶栏快速设置的电源下拉菜单。
//
// GNOME 50 的电源子菜单由 js/ui/status/system.js 的 ShutdownItem 构建
// （Suspend / Restart… / Power Off… ──分隔线── Log Out… / Switch User…）。
// ShutdownItem 未导出，但 SystemItem 把 shutdownItem.menu 暴露为 item.menu，
// SystemItem 实例挂在 Main.panel.statusArea 各 indicator 的 quickSettingsItems。
//
// 时序坑（2026-11-20 实测）：panel 的 indicator 是 session 'updated' 时懒加载
// （panel.js _ensureIndicator），扩展 enable() 可能跑在它之前——首找落空必须
// 轮询重试，否则菜单项永远不出现。诊断写 /tmp/tw220-ext.log。
import GLib from 'gi://GLib';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as PopupMenu from 'resource:///org/gnome/shell/ui/popupMenu.js';

const GUI = '/usr/local/bin/tw220-reboot-ewokos-gui';
const LABEL = 'Reboot to EwokOS…';
const LOG = '/tmp/tw220-ext.log';

function diag(msg) {
    try {
        const line = `${new Date().toISOString()} ${msg}\n`;
        let old = '';
        try {
            const [ok, contents] = GLib.file_get_contents(LOG);
            if (ok)
                old = new TextDecoder().decode(contents);
        } catch (e) { /* 文件不存在 */ }
        GLib.file_set_contents(LOG, old + line);
    } catch (e) { /* 日志失败不影响功能 */ }
}

// GNOME 50 起无 Extension 基类：默认导出类构造收 metadata，
// 实现 enable()/disable() 即可（ui/extensionSystem.js _callExtensionInit）。
export default class RebootEwokosExtension {
    constructor(metadata) {
        this._uuid = metadata.uuid;
    }

    enable() {
        this._item = null;
        this._menu = null;
        this._openId = 0;
        this._retryId = 0;
        this._tries = 0;
        diag(`enable v3; statusArea=[${Object.keys(Main.panel.statusArea)}]`);
        if (!this._inject()) {
            // indicator 尚未挂载：每秒重试，最多 60 次
            this._retryId = GLib.timeout_add_seconds(GLib.PRIORITY_DEFAULT, 1, () => {
                this._tries++;
                if (this._inject() || this._tries >= 60) {
                    this._retryId = 0;
                    return GLib.SOURCE_REMOVE;
                }
                return GLib.SOURCE_CONTINUE;
            });
        }
    }

    disable() {
        if (this._retryId) {
            GLib.source_remove(this._retryId);
            this._retryId = 0;
        }
        if (this._menu && this._openId)
            this._menu.disconnect(this._openId);
        this._openId = 0;
        if (this._item) {
            this._item.destroy();
            this._item = null;
        }
        this._menu = null;
    }

    _findPowerMenu() {
        // GNOME 50：系统 indicator 不在 statusArea 里（日志实测 miss 37 次），
        // 而是 QuickSettings 按钮的内部成员 _system（panel.js:321）。
        const qs = Main.panel.statusArea.quickSettings;
        const system = qs && qs._system;
        if (system && system.quickSettingsItems) {
            for (const item of system.quickSettingsItems) {
                if (item.menu && item.reactive === false) {
                    diag('found power menu via quickSettings._system');
                    return item.menu;
                }
            }
        }
        // 兜底：扫 statusArea 里自带 quickSettingsItems 的 indicator
        for (const [role, indicator] of Object.entries(Main.panel.statusArea)) {
            const items = indicator.quickSettingsItems;
            if (!items)
                continue;
            for (const item of items) {
                if (item.menu && item.reactive === false) {
                    diag(`found power menu via role=${role}`);
                    return item.menu;
                }
            }
        }
        return null;
    }

    _inject() {
        const menu = this._findPowerMenu();
        if (!menu) {
            diag(`inject miss #${this._tries}; statusArea=[${Object.keys(Main.panel.statusArea)}]`);
            return false;
        }
        this._menu = menu;
        // 菜单重建（会话模式切换）后旧 item 已销毁，open 时幂等补注入
        this._openId = menu.connect('open', () => this._ensureItem());
        this._ensureItem();
        return true;
    }

    _ensureItem() {
        if (this._item && !this._item.is_finalized())
            return;
        const menu = this._menu;
        const item = new PopupMenu.PopupMenuItem(LABEL);
        item.connect('activate', () => {
            Main.panel.closeQuickSettings();
            try {
                GLib.spawn_command_line_async(GUI);
            } catch (e) {
                logError(e, 'reboot-ewokos: failed to launch dialog');
            }
        });
        // 插在 Power Off… 之后、分隔线之前（与系统动作同组）
        const boxes = menu.box.get_children();
        let pos = boxes.length;
        for (let i = 0; i < boxes.length; i++) {
            if (boxes[i] instanceof PopupMenu.PopupSeparatorMenuItem) {
                pos = i;
                break;
            }
        }
        menu.addMenuItem(item, pos);
        this._item = item;
        diag(`item injected at pos=${pos}, menu children=${boxes.length}`);
    }
}