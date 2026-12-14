// SPDX-License-Identifier: GPL-2.0-or-later
import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import {QuickToggle, SystemIndicator} from 'resource:///org/gnome/shell/ui/quickSettings.js';
import {ActivityPolicy} from './activity.js';
import {installOverviewReuse} from './workspace.js';

const IFACE = `<node><interface name="org.gnome.Mutter.DisplayConfig">
<method name="GetCurrentState"><arg type="u" direction="out"/>
<arg type="a((ssss)a(siiddada{sv})a{sv})" direction="out"/>
<arg type="a(iiduba(ssss)a{sv})" direction="out"/>
<arg type="a{sv}" direction="out"/></method>
<method name="ApplyMonitorsConfig"><arg type="u" direction="in"/>
<arg type="u" direction="in"/><arg type="a(iiduba(ssa{sv}))" direction="in"/>
<arg type="a{sv}" direction="in"/></method>
<signal name="MonitorsChanged"/>
<property name="PowerSaveMode" type="i" access="readwrite"/>
<property name="HasExternalMonitor" type="b" access="read"/>
</interface></node>`;
const DisplayConfig = Gio.DBusProxy.makeProxyWrapper(IFACE);
const HIGH = '2560x1536@120.000';
const LOW = '2560x1536@60.000';
const OBSERVE = Symbol('current mode');
const now = () => GLib.get_monotonic_time() / 1000;
function unpack(v) {
    if (v instanceof GLib.Variant)
        return unpack(v.deepUnpack());
    if (Array.isArray(v))
        return v.map(unpack);
    if (v !== null && typeof v === 'object')
        return Object.fromEntries(Object.entries(v).map(([k, x]) => [k, unpack(x)]));
    return v;
}

let retirement = Promise.resolve();
export default class FluidRefresh extends Extension {
    enable() {
        const controller = new RefreshController(this.getSettings());
        this._controller = controller;
        retirement.then(() => {
            if (controller._alive)
                controller.start();
        }).catch(error => console.error(`TB132FU refresh startup: ${error.message}`));
    }

    disable() {
        const controller = this._controller;
        this._controller = null;
        if (controller)
            retirement = Promise.all([retirement, controller.stop()]).then(() => {});
    }
}

class RefreshController {
    constructor(settings) {
        this._settings = settings;
        this._alive = true;
        this._actors = new Map();
        this._clientFrame = false;
    }

    start() {
        const [, compatible] = Gio.File.new_for_path('/proc/device-tree/compatible').load_contents(null);
        if (!new TextDecoder().decode(compatible).split('\0').includes('lenovo,tb132fu'))
            return;
        this._alive = true;
        this._busy = false;
        this._timer = 0;
        this._monitorEpoch = 0;
        this._actualEpoch = -1;
        this._connections = [];
        this._policy = new ActivityPolicy();
        this._releaseOverview = installOverviewReuse();
        this._indicator = new SystemIndicator();
        this._toggle = new QuickToggle({title: 'Fluid refresh',
            subtitle: '60–120 Hz', iconName: 'view-refresh-symbolic', toggleMode: true});
        this._settings.bind('fluid-refresh-enabled', this._toggle, 'checked', Gio.SettingsBindFlags.DEFAULT);
        this._indicator.quickSettingsItems.push(this._toggle);
        Main.panel.statusArea.quickSettings.addExternalIndicator(this._indicator);
        this._connect(this._settings, 'changed::fluid-refresh-enabled', () => this._changed());
        this._lastMotion = global.get_pointer().slice(0, 2);
        this._connect(global.stage, 'captured-event', (_stage, event) => {
            const flags = event.get_flags();
            if (flags & (Clutter.EventFlags.FLAG_SYNTHETIC |
                Clutter.EventFlags.FLAG_GRAB_NOTIFY | Clutter.EventFlags.FLAG_POINTER_EMULATED))
                return Clutter.EVENT_PROPAGATE;
            if (event.type() === Clutter.EventType.MOTION) {
                const [x, y] = event.get_coords();
                const moved = Math.abs(x - this._lastMotion[0]) + Math.abs(y - this._lastMotion[1]);
                this._lastMotion = [x, y];
                if (moved < 0.25)
                    return Clutter.EVENT_PROPAGATE;
            }
            if (this._canRun() && [Clutter.EventType.MOTION, Clutter.EventType.BUTTON_PRESS,
                Clutter.EventType.SCROLL, Clutter.EventType.KEY_PRESS,
                Clutter.EventType.TOUCH_BEGIN, Clutter.EventType.TOUCH_UPDATE,
                Clutter.EventType.TOUCHPAD_SWIPE, Clutter.EventType.TOUCHPAD_PINCH,
                Clutter.EventType.TOUCHPAD_HOLD].includes(event.type())) {
                this._policy.input(now());
                // Input keeps an active display fast. At idle, the resulting
                // frames tell us whether there is sustained content to boost.
                if (this._actual === HIGH && !this._shellBusy() && !this._menuBusy())
                    this._boost();
            }
            return Clutter.EVENT_PROPAGATE;
        });
        // GNOME 51 hides Overview on monitors-changed, even for a refresh-only
        // commit. Keep both edges of that commit outside the whole interaction.
        const gestureActivity = () => this._shellMotion();
        for (const tracker of [Main.overview._swipeTracker,
            Main.wm._workspaceAnimation?._swipeTracker]) {
            if (tracker) {
                this._connect(tracker, 'begin', gestureActivity);
                this._connect(tracker, 'update', gestureActivity);
                this._connect(tracker, 'end', gestureActivity);
            }
        }
        this._connect(Main.overview, 'showing', gestureActivity);
        this._connect(Main.overview, 'hiding', gestureActivity);
        this._connect(Main.overview, 'hidden', gestureActivity);
        this._quickMenu = Main.panel.statusArea.quickSettings.menu;
        this._connect(this._quickMenu, 'open-state-changed', gestureActivity);
        this._connect(this._quickMenu, 'menu-closed', gestureActivity);
        // The cursor is composited on the tablet. Stage redraws alone can be
        // cursor movement or a Shell fade. Count frames containing actual
        // Wayland client damage, including video on a subsurface.
        for (const actor of global.get_window_actors())
            this._watchWindow(actor);
        this._connect(global.display, 'window-created', (_display, window) =>
            this._watchWindow(window.get_compositor_private()));
        this._connect(global.window_manager, 'map', (_wm, actor) =>
            this._watchWindow(actor));
        this._connect(global.stage, 'after-paint', () => this._afterPaint());
        this._proxy = new DisplayConfig(Gio.DBus.session, 'org.gnome.Mutter.DisplayConfig',
            '/org/gnome/Mutter/DisplayConfig', (_proxy, error) => {
                if (error) {
                    console.error(`TB132FU fluid refresh unavailable: ${error.message}`);
                    return;
                }
                if (!this._alive)
                    return;
                this._powerMode = this._proxy.PowerSaveMode;
                this._external = this._proxy.HasExternalMonitor;
                this._connect(this._proxy, 'g-properties-changed', () => {
                    // Backlight/brightness notifications follow a mode commit.
                    // Only a real power/external-display transition resumes us.
                    const power = this._proxy.PowerSaveMode;
                    const external = this._proxy.HasExternalMonitor;
                    if (power === this._powerMode && external === this._external)
                        return;
                    this._powerMode = power;
                    this._external = external;
                    if (this._busy)
                        return;
                    if (power !== 0)
                        this._clearTimer();
                    else
                        this._changed();
                });
                this._monitorSignal = this._proxy.connectSignal('MonitorsChanged', () => {
                    this._monitorEpoch++;
                    if (this._alive && !this._busy)
                        this._observeExternalChange();
                });
                this._ready = true;
                this._changed();
            });
    }

    _connect(object, signal, callback) {
        this._connections.push([object, object.connect(signal, callback)]);
    }

    _watchWindow(actor) {
        if (!actor || this._actors.has(actor) || actor.is_destroyed())
            return;
        const damage = actor.connect('damaged', () => {
            if (!this._clientFrame && actor.mapped && !actor.is_destroyed() &&
                actor.get_meta_window()?.showing_on_its_workspace())
                this._clientFrame = true;
        });
        const destroy = actor.connect('destroy', () => this._unwatchWindow(actor));
        this._actors.set(actor, [damage, destroy]);
    }

    _unwatchWindow(actor) {
        const ids = this._actors.get(actor);
        if (!ids)
            return;
        this._actors.delete(actor);
        for (const id of ids)
            actor.disconnect(id);
    }

    _menuBusy() {
        // isOpen becomes false at the *start* of closing. The actor remains
        // mapped through the closing animation. A stationary menu may idle.
        return Main.modalCount > 0 || this._quickMenu?.isOpen ||
            this._quickMenu?.actor?.mapped || Boolean(Main.panel?.menuManager?.activeMenu);
    }

    _afterPaint() {
        const clientFrame = this._clientFrame;
        this._clientFrame = false;
        if (!this._canRun())
            return;
        if (this._shellBusy())
            this._shellMotion();
        else if (clientFrame && !this._menuBusy() && this._policy.paint(now(), this._actual === HIGH))
            this._boost();
    }

    _canRun() {
        return this._alive && this._ready && this._settings.get_boolean('fluid-refresh-enabled') &&
            !this._failed && this._proxy.PowerSaveMode === 0 && !this._proxy.HasExternalMonitor;
    }

    _shellBusy() {
        const wm = Main.wm;
        return Main.overview.visible || Main.overview.animationInProgress ||
            Boolean(wm._workspaceAnimation?._switchData ||
                wm._mapping?.size || wm._destroying?.size || wm._resizing?.size ||
                wm._minimizing?.size || wm._unminimizing?.size);
    }

    _shellMotion() {
        this._clientFrame = false;
        if (!this._canRun())
            return;
        this._policy.shellMotion(now());
        // Do not poll a stationary Overview. The hidden signal restarts idle.
        if (Main.overview.visible)
            this._clearTimer();
        else if (this._actual === HIGH || this._busy)
            this._armIdle();
    }

    _showMode() {
        if (!this._alive || !this._toggle)
            return;
        if (this._proxy?.HasExternalMonitor) {
            this._toggle.subtitle = 'External display';
            return;
        }
        const hz = this._actual === HIGH ? 120 : this._actual === LOW ? 60 : null;
        const control = this._settings.get_boolean('fluid-refresh-enabled') ? 'auto' : 'fixed';
        this._toggle.subtitle = hz ? `${hz} Hz · ${control}` : '60–120 Hz';
    }

    _clearTimer() {
        if (this._timer)
            GLib.source_remove(this._timer);
        this._timer = 0;
    }

    _armIdle() {
        if (this._timer || !this._canRun())
            return;
        this._timer = GLib.timeout_add(GLib.PRIORITY_DEFAULT,
            Math.max(50, Math.ceil(this._policy.idleDelay(now()))), () => {
                this._timer = 0;
                if (this._canRun()) {
                    if (this._shellBusy())
                        this._shellMotion();
                    else if (this._policy.idleDelay(now()) > 0)
                        this._armIdle();
                    else
                        this._request(LOW);
                }
                return GLib.SOURCE_REMOVE;
            });
    }

    _boost() {
        this._request(HIGH);
        this._armIdle();
    }

    _changed() {
        this._clearTimer();
        this._clientFrame = false;
        this._showMode();
        if (this._canRun()) {
            // Login, unlocking and enabling the switch are not a frame burst.
            this._policy.shellMotion(now());
            this._request(OBSERVE);
        } else if (this._ready) {
            this._request(this._saved ?? OBSERVE);
        }
    }

    async _state() {
        const epoch = this._monitorEpoch;
        const [serial, monitors, logical, properties] = unpack(await this._proxy.GetCurrentStateAsync());
        if (monitors.length !== 1 || logical.length !== 1 ||
            !monitors[0][2]['is-builtin'] || monitors[0][0][0] !== 'DSI-1' ||
            logical[0][5].length !== 1)
            return null;
        const modes = monitors[0][1];
        if (![HIGH, LOW].every(id => modes.some(m => m[0] === id)))
            return null;
        const current = modes.find(m => m[6]['is-current']);
        if (!current)
            return null;
        return {serial, logical, properties, monitor: monitors[0], current: current[0], epoch};
    }

    async _observeExternalChange() {
        try {
            const state = await this._state();
            if (!this._alive || this._busy || !state || state.epoch !== this._monitorEpoch)
                return;
            const previous = this._actual;
            this._actual = state.current;
            this._actualEpoch = state.epoch;
            if (previous && state.current !== previous) {
                // Respect a manual rate selection in GNOME Settings.
                this._saved = state.current;
                this._settings.set_boolean('fluid-refresh-enabled', false);
            }
            this._showMode();
        } catch (error) {
            console.error(`TB132FU refresh observation: ${error.message}`);
        }
    }

    _request(mode) {
        this._desired = mode;
        // Input/paint only extends the active interval once this exact mode is
        // known. Any monitor change or pending commit requires a fresh read.
        if (!this._busy && this._actual === mode && this._actualEpoch === this._monitorEpoch)
            return;
        this._synchronize();
    }

    _synchronize() {
        if (this._busy)
            return this._syncPromise;
        if (!this._ready)
            return Promise.resolve();
        this._syncPromise = this._applyLoop();
        return this._syncPromise;
    }

    async _applyLoop() {
        this._busy = true;
        try {
            while (this._desired) {
                if (this._proxy.PowerSaveMode !== 0)
                    break;
                const state = await this._state();
                if (!state)
                    break;
                if (state.epoch !== this._monitorEpoch)
                    continue;
                if (this._proxy.PowerSaveMode !== 0)
                    break;
                this._saved ??= state.current;
                this._actual = state.current;
                this._actualEpoch = state.epoch;
                this._showMode();
                const target = this._alive ? this._desired : this._saved;
                if (target === OBSERVE) {
                    if (state.current === HIGH && !Main.overview.visible)
                        this._armIdle();
                    break;
                }
                if (target === state.current)
                    break;
                // An animation can start while GetCurrentState is in flight.
                // A disabled controller still owns restoration of the saved rate.
                if (this._canRun() && (this._shellBusy() || (target === HIGH && this._menuBusy()))) {
                    this._shellMotion();
                    break;
                }
                // Preserve compositor-owned geometry, scale, rotation and color.
                const l = state.logical[0];
                const options = {};
                for (const [key, type] of [['color-mode', 'u'], ['underscanning', 'b'], ['rgb-range', 'u']]) {
                    if (key in state.monitor[2])
                        options[key] = new GLib.Variant(type, state.monitor[2][key]);
                }
                const props = {};
                if ('layout-mode' in state.properties)
                    props['layout-mode'] = new GLib.Variant('u', state.properties['layout-mode']);
                this._policy.switched(now());
                this._actualEpoch = -1;
                await this._proxy.ApplyMonitorsConfigAsync(state.serial, 1,
                    [[l[0], l[1], l[2], l[3], l[4], [['DSI-1', target, options]]]], props);
                this._actual = target;
                this._showMode();
                console.log(`TB132FU fluid refresh: ${target}`);
                if (target === this._desired)
                    break;
            }
        } catch (error) {
            this._failed = true;
            this._clearTimer();
            console.error(`TB132FU fluid refresh stopped: ${error.message}`);
        } finally {
            this._busy = false;
            if (!this._alive)
                this._proxy = null;
        }
    }

    stop() {
        this._alive = false;
        this._clearTimer();
        this._releaseOverview?.();
        this._releaseOverview = null;
        for (const [object, id] of this._connections ?? [])
            object.disconnect(id);
        this._connections = [];
        for (const actor of this._actors.keys())
            this._unwatchWindow(actor);
        this._clientFrame = false;
        this._quickMenu = null;
        if (this._monitorSignal)
            this._proxy.disconnectSignal(this._monitorSignal);
        for (const item of this._indicator?.quickSettingsItems ?? [])
            item.destroy();
        this._indicator?.destroy();
        this._indicator = null;
        // Do not cancel a compositor commit midway. Its continuation restores
        // the prior rate and owns the proxy until the last operation completes.
        if (this._saved) {
            this._desired = this._saved;
            return this._synchronize();
        }
        return this._syncPromise ?? Promise.resolve();
    }
}
