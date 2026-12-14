#!/usr/bin/env node
// Run the actual controller with an isolated compositor supplier. No device I/O.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const filename = path.join(__dirname, '../root-overlay/usr/share/gnome-shell/extensions/fluid-refresh@tb132fu.purepixel/extension.js');
const source = fs.readFileSync(filename, 'utf8')
    .replace(/^import .*;\n/gm, '')
    .replace('export default class ', 'class ') + '\nglobalThis.Controller = RefreshController;';
const policySource = fs.readFileSync(path.join(path.dirname(filename), 'activity.js'), 'utf8')
    .replace('export class ', 'class ') + '\nglobalThis.Policy = ActivityPolicy;';
const HIGH = '2560x1536@120.000', LOW = '2560x1536@60.000';
const tick = () => new Promise(resolve => setImmediate(resolve));
function deferred() {
    let resolve;
    const promise = new Promise(r => { resolve = r; });
    return {promise, resolve};
}
function appWindow() {
    const callbacks = new Map();
    let id = 0;
    return {
        mapped: true, showing: true, dead: false,
        is_destroyed() { return this.dead; },
        get_meta_window() { return {showing_on_its_workspace: () => this.showing}; },
        connect(name, fn) { callbacks.set(++id, {name, fn}); return id; },
        disconnect(n) { assert.ok(callbacks.delete(n)); },
        emit(name) {
            for (const cb of [...callbacks.values()])
                if (cb.name === name) cb.fn(this);
            if (name === 'destroy') this.dead = true;
        },
        get listenerCount() { return callbacks.size; },
    };
}
function harness(initial = LOW) {
    const state = {mode: initial, reads: 0, applies: [], enabled: true, errors: [], holdRead: null, holdApply: null};
    const shell = {overview: {visible: false}, wm: {}, modalCount: 0,
        panel: {menuManager: {activeMenu: null}}};
    const timers = new Map();
    let now = 1000, nextId = 1;
    const advance = ms => {
        now += ms;
        for (const [id, timer] of [...timers]) {
            if (timer.due <= now && timers.delete(id))
                timer.cb();
        }
    };
    const context = {
        Main: shell,
        Extension: class {},
        Gio: {DBusProxy: {makeProxyWrapper: () => function () {}}},
        GLib: {Variant: class {}, get_monotonic_time: () => now * 1000,
            source_remove(id) { timers.delete(id); },
            timeout_add(_priority, delay, cb) {
                const id = nextId++;
                timers.set(id, {due: now + delay, cb});
                return id;
            }},
        console: {log() {}, error: message => state.errors.push(message)},
    };
    vm.runInNewContext(policySource, context);
    vm.runInNewContext(source, context, {filename});
    const settings = {get_boolean: () => state.enabled,
        set_boolean: (_key, value) => { state.enabled = value; }};
    const controller = new context.Controller(settings);
    Object.assign(controller, {_ready: true, _busy: false, _failed: false,
        _monitorEpoch: 0, _actualEpoch: -1, _connections: [], _timer: 0,
        _quickMenu: {isOpen: false, actor: {mapped: false}},
        _policy: new context.Policy(), _toggle: {subtitle: ''}});
    controller._proxy = {
        PowerSaveMode: 0, HasExternalMonitor: false,
        async GetCurrentStateAsync() {
            state.reads++;
            const modes = [HIGH, LOW].map(mode =>
                [mode, 2560, 1536, 60, 1, [], {'is-current': mode === state.mode}]);
            const snapshot = [1, [[['DSI-1'], modes, {'is-builtin': true}]],
                [[0, 0, 1, 0, true, [['DSI-1']]]], {}];
            const wait = state.holdRead; state.holdRead = null;
            if (wait) await wait.promise;
            return snapshot;
        },
        async ApplyMonitorsConfigAsync(_serial, _method, logical) {
            const target = logical[0][5][0][1];
            state.applies.push(target);
            const wait = state.holdApply; state.holdApply = null;
            if (wait) await wait.promise;
            state.mode = target;
            controller._monitorEpoch++; // Actual MonitorsChanged callback.
        },
    };
    return {controller, state, shell, timers, advance};
}

(async () => {
    {
        const {controller: c, state: s} = harness();
        c._request(HIGH); await c._syncPromise;
        c._request(HIGH); await c._syncPromise; // Verify the completed change once.
        const reads = s.reads;
        for (let i = 0; i < 1000; i++) c._request(HIGH);
        assert.equal(s.reads, reads, 'Steady activity must not query the compositor again');
        assert.deepEqual(s.applies, [HIGH]);
        assert.equal(reads, 2);
        s.mode = LOW; c._monitorEpoch++;
        await c._observeExternalChange();
        assert.equal(s.enabled, false, 'A manual mode choice must disable automatic switching');
        assert.equal(c._saved, LOW);
        await c.stop(); assert.equal(s.mode, LOW);
    }
    {
        const {controller: c, state: s} = harness();
        const wait = deferred(); s.holdRead = wait;
        c._request(HIGH); await tick();
        s.mode = HIGH; c._monitorEpoch++; wait.resolve();
        await c._syncPromise;
        assert.equal(s.reads, 2, 'An invalidated read must be replaced');
        assert.deepEqual(s.applies, [], 'Never apply a stale serial/configuration');
        await c.stop();
    }
    {
        const {controller: c, state: s} = harness();
        const wait = deferred(); s.holdApply = wait;
        c._request(HIGH); await tick();
        const stopped = c.stop();
        assert.equal(c._busy, true, 'Stop must join the actual pending commit');
        wait.resolve(); await stopped;
        assert.equal(s.mode, LOW);
        assert.deepEqual(s.applies, [HIGH, LOW]);
        assert.equal(c._proxy, null);
    }
    {
        const {controller: c, state: s} = harness();
        const wait = deferred(); s.holdRead = wait;
        c._request(HIGH); await tick();
        c._proxy.PowerSaveMode = 3; wait.resolve();
        await c._syncPromise;
        assert.deepEqual(s.applies, [], 'Do not issue a mode change after screen power-off');
        c._proxy.PowerSaveMode = 0;
        await c.stop();
    }
    {
        const {controller: c, state: s, shell, timers, advance} = harness(HIGH);
        c._policy.input(1000);
        c._boost(); await c._syncPromise;
        assert.equal(timers.size, 1);
        shell.overview.visible = true;
        c._shellMotion();
        advance(9000);
        assert.equal(timers.size, 0, 'Overview must not be polled while stationary');
        assert.deepEqual(s.applies, []);
        shell.overview.visible = false;
        c._shellMotion();
        advance(2200); await c._syncPromise;
        assert.deepEqual(s.applies, [LOW]);
        await c.stop();
        assert.equal(s.mode, HIGH);
        assert.equal(timers.size, 0);
    }
    for (const target of [LOW, HIGH]) {
        const initial = target === HIGH ? LOW : HIGH;
        const {controller: c, state: s, shell} = harness(initial);
        const wait = deferred(); s.holdRead = wait;
        c._request(target); await tick();
        shell.overview.visible = true;
        wait.resolve(); await c._syncPromise;
        assert.deepEqual(s.applies, [], 'Overview can begin during a state read');
        shell.overview.visible = false;
        for (const key of ['_mapping', '_minimizing', '_resizing', '_unminimizing', '_destroying', '_workspaceAnimation']) {
            shell.wm[key] = key === '_workspaceAnimation' ? {_switchData: {}} : new Set([1]);
            c._request(target); await c._syncPromise;
            assert.deepEqual(s.applies, [], key);
            delete shell.wm[key];
        }
        c._request(target); await c._syncPromise;
        assert.deepEqual(s.applies, [target]);
        shell.overview.visible = true;
        await c.stop();
        assert.equal(s.mode, initial, 'Stop must still restore the manual selection');
        assert.deepEqual(s.errors, []);
    }
    {
        const {controller: c} = harness();
        const p = c._policy;
        p.input(0);
        for (const t of [0, 20, 40, 60, 80, 110, 130, 150])
            assert.equal(p.paint(t, false), false, 'Ignore short tap feedback');
        assert.equal(p.paint(300, false), false, 'Do not combine separate bursts');
        p.shellMotion(330);
        for (const t of [333, 403, 449, 450, 490, 530, 570, 610, 680, 750, 820, 890, 949])
            assert.equal(p.paint(t, false), false);
        assert.equal(p.paint(950, false), true, 'Sustained content must still boost');
        p.switched(955);
        for (let t = 960; t < 2455; t += 20) assert.equal(p.paint(t, true), false);
        assert.equal(p.paint(2460, true), false);
        assert.equal(p.paint(2500, true), false);
        assert.equal(p.paint(2540, true), true);
        assert.equal(p.idleDelay(4740), 0);
    }
    for (const [count, spacing] of [[11, 33], [21, 17]]) {
        const {controller: c} = harness();
        for (const start of [1000, 1600, 3200]) {
            for (let i = 0; i < count; i++)
                assert.equal(c._policy.paint(start + i * spacing, false), false,
                    'An isolated short animation must not change the display mode');
        }
    }
    for (const period of [42, 33, 20, 17]) {
        const {controller: c} = harness();
        const p = c._policy;
        const first = Array.from({length: 50}, (_, i) => i * period)
            .find(t => p.paint(t, false));
        assert.ok(first >= 500 && first < 500 + period, 'Boost sustained content without polling');
        p.shellMotion(first + 30);
        for (let t = first + 60; t < first + 640; t += period)
            assert.equal(p.paint(t, false), false, 'A gesture starts a new observation interval');
    }
    {
        const {controller: c, state: s, shell, advance, timers} = harness();
        const app = appWindow();
        c._watchWindow(null);
        c._watchWindow(app);
        c._watchWindow(app);
        assert.equal(app.listenerCount, 2);
        const frame = (damage = false) => {
            advance(20);
            if (damage) app.emit('damaged');
            c._afterPaint();
        };
        c._changed(); await c._syncPromise;
        assert.equal(c._toggle.subtitle, '60 Hz · auto');
        for (let i = 0; i < 180; i++) frame();
        assert.equal(s.reads, 1, 'A software cursor must not cause a mode query');
        c._quickMenu.isOpen = c._quickMenu.actor.mapped = true;
        c._shellMotion();
        for (let i = 0; i < 50; i++) frame(true);
        c._quickMenu.isOpen = false;
        c._shellMotion();
        for (let i = 0; i < 20; i++) frame(true); // fade is still mapped
        c._quickMenu.actor.mapped = false;
        c._shellMotion();
        for (let i = 0; i < 8; i++) frame(true); // last client repaints
        shell.wm._workspaceAnimation = {_switchData: {}};
        for (let i = 0; i < 24; i++) frame(true);
        shell.wm._workspaceAnimation._switchData = null;
        shell.overview.visible = true;
        for (let i = 0; i < 75; i++) frame(true);
        shell.overview.visible = false; c._shellMotion();
        shell.modalCount = 1;
        for (let i = 0; i < 24; i++) frame(true);
        shell.modalCount = 0;
        app.showing = false;
        for (let i = 0; i < 24; i++) frame(true);
        app.showing = true; app.mapped = false;
        for (let i = 0; i < 24; i++) frame(true);
        assert.deepEqual(s.applies, []);
        app.mapped = true;
        for (let i = 0; i < 14; i++) app.emit('damaged');
        frame();
        assert.equal(c._policy.paintCount, 1, 'Coalesce multiple surface commits in one paint');
        for (let i = 0; i < 24; i++) frame(true);
        assert.deepEqual(s.applies, [], 'Do not switch in the middle of a short animation');
        frame(true);
        await c._syncPromise;
        assert.deepEqual(s.applies, [HIGH]);
        assert.equal(c._toggle.subtitle, '120 Hz · auto');
        c._quickMenu.isOpen = c._quickMenu.actor.mapped = true;
        c._shellMotion();
        advance(2200); await c._syncPromise;
        assert.deepEqual(s.applies, [HIGH, LOW], 'An idle open menu may return to 60 Hz');
        assert.equal(c._toggle.subtitle, '60 Hz · auto');
        app.emit('destroy');
        assert.equal(app.listenerCount, 0);
        assert.equal(c._actors.size, 0);
        c._watchWindow(app);
        assert.equal(c._actors.size, 0);
        const live = appWindow();
        c._watchWindow(live);
        await c.stop();
        assert.equal(live.listenerCount, 0);
        assert.equal(timers.size, 0);
        assert.deepEqual(s.errors, []);
    }
    {
        const {controller: c, state: s} = harness(HIGH);
        s.enabled = false;
        c._changed(); await c._syncPromise;
        assert.equal(c._toggle.subtitle, '120 Hz · fixed');
        s.mode = LOW; c._monitorEpoch++;
        await c._observeExternalChange();
        assert.equal(c._toggle.subtitle, '60 Hz · fixed');
        s.enabled = true;
        c._changed(); await c._syncPromise;
        assert.equal(c._toggle.subtitle, '60 Hz · auto');
        const wait = deferred(); s.holdRead = wait;
        c._boost(); await tick();
        c._quickMenu.isOpen = true;
        wait.resolve(); await c._syncPromise;
        assert.deepEqual(s.applies, [], 'Menu opened while a rate request was reading state');
        c._quickMenu.isOpen = false;
        c._boost(); await c._syncPromise;
        s.enabled = false;
        c._changed(); await c._syncPromise;
        assert.equal(c._toggle.subtitle, '60 Hz · fixed');
        assert.equal(s.mode, LOW);
        await c.stop();
    }
    console.log('Refresh controller PASS including client damage, menus, labels, teardown and mode restoration');
})().catch(error => { console.error(error); process.exitCode = 1; });
