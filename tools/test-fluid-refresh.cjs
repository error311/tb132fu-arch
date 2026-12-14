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
function harness(initial = LOW) {
    const state = {mode: initial, reads: 0, applies: [], enabled: true, errors: [], holdRead: null, holdApply: null};
    const shell = {overview: {visible: false}, wm: {}};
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
        for (const t of [333, 403, 449, 450, 490, 530, 570])
            assert.equal(p.paint(t, false), false);
        assert.equal(p.paint(610, false), true, 'Sustained content must still boost');
        p.switched(615);
        for (let t = 620; t < 2115; t += 20) assert.equal(p.paint(t, true), false);
        assert.equal(p.paint(2120, true), false);
        assert.equal(p.paint(2160, true), false);
        assert.equal(p.paint(2200, true), true);
        assert.equal(p.idleDelay(4400), 0);
    }
    console.log('Refresh controller PASS including Shell transitions, idle restoration and sustained motion');
})().catch(error => { console.error(error); process.exitCode = 1; });
