import Gio from 'gi://Gio';
import Mtk from 'gi://Mtk';
import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';

const BUS_NAME = 'org.sayat.WinVClipboard.Shell';
const OBJECT_PATH = '/org/sayat/WinVClipboard/Shell';

const DBUS_IFACE = `
<node>
  <interface name="org.sayat.WinVClipboard.Shell">
    <method name="ActiveWindow">
      <arg type="u" direction="out" name="id"/>
      <arg type="s" direction="out" name="wm_class"/>
    </method>
    <method name="ActivateWindow">
      <arg type="u" direction="in" name="id"/>
      <arg type="b" direction="out" name="ok"/>
    </method>
    <method name="SetupPanel">
      <arg type="s" direction="in" name="app_id"/>
      <arg type="s" direction="in" name="title"/>
      <arg type="b" direction="in" name="has_pos"/>
      <arg type="i" direction="in" name="x"/>
      <arg type="i" direction="in" name="y"/>
      <arg type="u" direction="out" name="id"/>
      <arg type="b" direction="out" name="ok"/>
    </method>
    <method name="PanelPosition">
      <arg type="u" direction="in" name="id"/>
      <arg type="b" direction="out" name="ok"/>
      <arg type="i" direction="out" name="x"/>
      <arg type="i" direction="out" name="y"/>
    </method>
    <method name="FocusIsWithin">
      <arg type="u" direction="in" name="id"/>
      <arg type="b" direction="out" name="focused"/>
    </method>
  </interface>
</node>
`;

function allWindows() {
    return global.get_window_actors()
        .map(actor => actor.meta_window)
        .filter(win => win !== null && win !== undefined);
}

function findWindowById(id) {
    if (!id)
        return null;
    return allWindows().find(win => win.get_id() === id) ?? null;
}

function findPanelWindow(appId, title) {
    const normalizedApp = (appId || '').toLowerCase();
    return allWindows().find(win => {
        const winApp = (win.get_gtk_application_id?.() || '').toLowerCase();
        const winClass = (win.get_wm_class?.() || '').toLowerCase();
        const winTitle = win.get_title?.() || '';
        const matchesApp = normalizedApp.length > 0 && (
            winApp === normalizedApp ||
            winClass === normalizedApp ||
            winClass.includes('winv')
        );
        return matchesApp && (!title || winTitle === title);
    }) ?? null;
}

function windowClass(win) {
    return win.get_wm_class?.() || win.get_gtk_application_id?.() || '';
}

function positionPanel(win, hasPos, prefX, prefY) {
    const rect = win.get_frame_rect();
    const width = Math.max(rect.width || 480, 1);
    const height = Math.max(rect.height || 600, 1);

    const [ptrX, ptrY] = global.get_pointer();
    const targetRect = new Mtk.Rectangle({
        x: Math.round(hasPos ? prefX : ptrX),
        y: Math.round(hasPos ? prefY : ptrY),
        width: 1,
        height: 1,
    });
    const rawMonitor = global.display.get_monitor_index_for_rect(targetRect);
    const monitor = rawMonitor >= 0 ? rawMonitor : global.display.get_current_monitor();
    const workspace = global.workspace_manager.get_active_workspace();
    const area = workspace.get_work_area_for_monitor(monitor);
    if (!area || area.width <= 0 || area.height <= 0)
        return;

    let x = prefX;
    let y = prefY;
    if (!hasPos) {
        const gap = 12;
        x = ptrX + gap;
        y = ptrY + gap;
        if (x + width > area.x + area.width)
            x = ptrX - width - gap;
        if (y + height > area.y + area.height)
            y = ptrY - height - gap;
    }

    const maxX = Math.max(area.x, area.x + area.width - width);
    const maxY = Math.max(area.y, area.y + area.height - height);
    x = Math.min(Math.max(x, area.x), maxX);
    y = Math.min(Math.max(y, area.y), maxY);
    win.move_frame(true, Math.round(x), Math.round(y));
}

class WinVShellBridge {
    ActiveWindow() {
        const win = global.display.focus_window;
        if (!win)
            return [0, ''];
        return [win.get_id(), windowClass(win)];
    }

    ActivateWindow(id) {
        const win = findWindowById(id);
        if (!win)
            return false;
        win.activate(global.get_current_time());
        return true;
    }

    SetupPanel(appId, title, hasPos, x, y) {
        const win = findPanelWindow(appId, title);
        if (!win)
            return [0, false];
        win.make_above();
        win.stick();
        positionPanel(win, hasPos, x, y);
        win.activate(global.get_current_time());
        return [win.get_id(), true];
    }

    PanelPosition(id) {
        const win = findWindowById(id);
        if (!win)
            return [false, 0, 0];
        const rect = win.get_frame_rect();
        return [true, rect.x, rect.y];
    }

    FocusIsWithin(id) {
        const win = global.display.focus_window;
        return Boolean(win && win.get_id() === id);
    }
}

export default class WinVClipboardExtension extends Extension {
    enable() {
        this._impl = new WinVShellBridge();
        this._dbus = Gio.DBusExportedObject.wrapJSObject(DBUS_IFACE, this._impl);
        this._dbus.export(Gio.DBus.session, OBJECT_PATH);
        this._nameId = Gio.bus_own_name_on_connection(
            Gio.DBus.session,
            BUS_NAME,
            Gio.BusNameOwnerFlags.REPLACE,
            null,
            null
        );
    }

    disable() {
        if (this._nameId) {
            Gio.bus_unown_name(this._nameId);
            this._nameId = 0;
        }
        if (this._dbus) {
            this._dbus.unexport();
            this._dbus = null;
        }
        this._impl = null;
    }
}
