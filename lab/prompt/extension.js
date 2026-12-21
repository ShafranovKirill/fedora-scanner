import Clutter from 'gi://Clutter';
import GLib from 'gi://GLib';
import St from 'gi://St';
import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';

const placement = /^Place your (?:(?:right|left) (?:thumb|(?:index|middle|ring|little) finger)|finger) on the fingerprint reader\.?$/i;

export default class ScannerPrompt extends Extension {
    enable() {
        this._dialogs = new Map();
        this._opened = Main.layoutManager.connect('system-modal-opened', () => {
            for (const dialog of Main.layoutManager.modalDialogGroup.get_children()) {
                if (this._dialogs.has(dialog) || !dialog.actionId ||
                    !dialog._infoMessageLabel || !dialog._errorMessageLabel ||
                    !dialog._passwordEntry || !dialog._okButton || !dialog._userAvatar ||
                    !dialog._userLabel || dialog._mode !== 0)
                    continue;
                this._watch(dialog);
            }
        });
    }

    _watch(dialog) {
        const [header] = dialog.contentLayout.get_children();
        const info = dialog._infoMessageLabel;
        const error = dialog._errorMessageLabel;
        const avatar = dialog._userAvatar;
        const user = dialog._userLabel;
        const ok = dialog._okButton;
        if (!header || !header.title || !header.description)
            return;

        // Only observe visibility. GNOME owns all input, focus and authentication.
        const title = header.title;
        const localUser = dialog.userNames?.length === 1 &&
            dialog.userNames[0] === GLib.get_user_name();
        let icon = null;
        let original = null;
        let updating = false;
        const sync = () => {
            if (updating)
                return;
            const password = dialog._passwordEntry.visible;
            const prompt = info.visible && placement.test(info.text);
            const missed = error.visible && error.text === 'Failed to match fingerprint';
            if (!icon && (!prompt || password))
                return;
            updating = true;
            try {
                if (!icon) {
                    icon = new St.Icon({
                        icon_name: 'auth-fingerprint-symbolic',
                        icon_size: 52,
                        x_align: Clutter.ActorAlign.CENTER,
                        style_class: 'scanner-prompt-icon',
                    });
                    header.insert_child_at_index(icon, 0);
                    avatar.hide();
                    if (localUser)
                        user.hide();
                    dialog.dialogLayout.add_style_class_name('scanner-compact');
                }
                if (prompt) {
                    original = info.text;
                    info.text = 'Touch the sensor';
                }
                const scan = !password && (prompt || missed ||
                    (info.visible && info.text === 'Touch the sensor'));
                icon.visible = scan;
                icon.icon_name = missed ? 'dialog-warning-symbolic' : 'auth-fingerprint-symbolic';
                if (missed)
                    icon.add_style_class_name('scanner-miss');
                else
                    icon.remove_style_class_name('scanner-miss');
                header.title = scan ? null : password ? 'Enter password' : title;
                ok.visible = !scan;
                if (password && info.visible &&
                    ['Touch the sensor', 'Verification timed out'].includes(info.text))
                    info.hide();
            } finally {
                updating = false;
            }
        };
        const hooks = [];
        for (const actor of [info, error, dialog._passwordEntry])
            hooks.push([actor, actor.connect('notify::visible', sync)]);
        for (const actor of [info, error])
            hooks.push([actor, actor.connect('notify::text', sync)]);
        const destroy = dialog.connect('destroy', () => this._dialogs?.delete(dialog));
        this._dialogs.set(dialog, () => {
            dialog.disconnect(destroy);
            for (const [actor, id] of hooks)
                actor.disconnect(id);
            if (!icon)
                return;
            icon.destroy();
            header.title = title;
            avatar.show();
            user.show();
            ok.show();
            if (info.text === 'Touch the sensor' && original)
                info.text = original;
            dialog.dialogLayout.remove_style_class_name('scanner-compact');
        });
        sync();
    }

    disable() {
        Main.layoutManager.disconnect(this._opened);
        for (const restore of this._dialogs.values())
            restore();
        this._dialogs.clear();
    }
}
