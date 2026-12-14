#!/usr/bin/env node
// Exercise GNOME 51 workspace lifetime decisions with isolated suppliers.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const file = path.join(__dirname, '../root-overlay/usr/share/gnome-shell/extensions/fluid-refresh@tb132fu.purepixel/workspace.js');
const src = fs.readFileSync(file, 'utf8').replace(/^import .*;\n/gm, '')
    .replace('export function installOverviewReuse', 'function installOverviewReuse');
class InjectionManager {
    overrideMethod(proto, name, change) {
        const saved = proto[name];
        this.clear = () => { proto[name] = saved; };
        proto[name] = change(saved);
    }
}
let rebuilt = 0;
class Display {
    prepareToEnterOverview() { rebuilt++; }
}
const original = Display.prototype.prepareToEnterOverview;
const workspace = {};
const manager = {n_workspaces: 1, get_workspace_by_index: () => workspace};
const display = new Display();
const view = {_monitorIndex: 0, get_parent: () => display};
const child = {metaWorkspace: workspace, get_parent: () => view};
view._workspaces = [child];
Object.assign(display, {
    _workspacesViews: [view], _primaryIndex: 0, _primaryVisible: true,
    _scrollAdjustment: {get_transition: () => null}, mapped: true, visible: true,
});
const controls = {_workspacesDisplay: display, _stateAdjustment: {value: 1}, _searchController: {}};
const overview = {visible: true, visibleTarget: true, _overview: {controls}};
const layoutManager = {primaryIndex: 0, monitors: [{}]};
const context = {
    InjectionManager, Main: {overview, layoutManager}, global: {workspace_manager: manager},
    ControlsState: {WINDOW_PICKER: 1, APP_GRID: 2},
};
vm.runInNewContext(src, context, {filename: file});
function expectBuild(wanted) {
    const before = rebuilt;
    display.prepareToEnterOverview();
    assert.equal(rebuilt - before, wanted ? 1 : 0);
}
for (let i = 0; i < 4; ++i) {
    const stop = context.installOverviewReuse();
    expectBuild(true); // no prior observation
    for (const page of [1, 2, 1]) {
        controls._stateAdjustment.value = page;
        expectBuild(false);
    }
    layoutManager.monitors = [{}];
    expectBuild(true); // different layout with the same number of monitors
    expectBuild(false);
    const before = rebuilt;
    new Display().prepareToEnterOverview();
    assert.equal(rebuilt, before + 1);
    for (const [obj, key, val] of [
        [controls._stateAdjustment, 'value', 1.3],
        [controls._stateAdjustment, 'value', 0],
        [overview, 'visible', false], [overview, 'visibleTarget', false],
        [overview, 'animationInProgress', true], [display, '_leavingOverview', true],
        [display, 'visible', false], [display, 'mapped', false],
        [display, '_gestureActive', true], [display, '_inWindowDrag', true],
        [display, '_primaryVisible', false], [display, '_workspacesViews', []],
        [controls._searchController, 'searchActive', true],
        [display._scrollAdjustment, 'get_transition', () => ({})],
        [layoutManager, 'primaryIndex', 1], [layoutManager, 'monitors', [{}, {}]],
        [manager, 'n_workspaces', 2], [view, '_monitorIndex', 1],
        [view, '_animating', true], [view, '_gestureActive', true],
        [view, 'get_parent', () => null], [child, 'get_parent', () => null],
        [child, 'metaWorkspace', {}], [child, '_layoutFrozenId', 1],
    ]) {
        const saved = obj[key];
        obj[key] = val;
        expectBuild(true);
        obj[key] = saved;
    }
    stop();
    assert.equal(Display.prototype.prepareToEnterOverview, original);
    expectBuild(true);
}
console.log('Overview reuse PASS with fresh entry, monitor, workspace, drag, teardown and re-enable checks');
