// SPDX-License-Identifier: GPL-2.0-or-later
import {InjectionManager} from 'resource:///org/gnome/shell/extensions/extension.js';
import {ControlsState} from 'resource:///org/gnome/shell/ui/overviewControls.js';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';

// GNOME 51 prepares the workspace display on every vertical swipe, even
// between two already open Overview pages. Those live views track window,
// workspace and stacking changes until vfunc_hide() or prepareToLeaveOverview().
function canKeepViews(display, controls, currentMonitors) {
    const overview = Main.overview;
    const monitors = Main.layoutManager.monitors;
    if (monitors !== currentMonitors || monitors.length !== 1 ||
        !overview.visible || !overview.visibleTarget || overview.animationInProgress ||
        display._leavingOverview || display._inWindowDrag || display._gestureActive ||
        !display.visible || !display.mapped || !display._primaryVisible ||
        controls._searchController.searchActive ||
        display._scrollAdjustment.get_transition('value') ||
        display._workspacesViews.length !== 1 ||
        display._primaryIndex !== Main.layoutManager.primaryIndex)
        return false;

    const page = controls._stateAdjustment.value;
    if (page !== ControlsState.WINDOW_PICKER && page !== ControlsState.APP_GRID)
        return false;

    const view = display._workspacesViews[0];
    const manager = global.workspace_manager;
    return view?.get_parent() === display && !view._animating && !view._gestureActive &&
        view._monitorIndex === display._primaryIndex &&
        view._workspaces?.length === manager.n_workspaces &&
        view._workspaces.every((ws, i) => ws.metaWorkspace === manager.get_workspace_by_index(i) &&
            ws.get_parent() === view && !ws._layoutFrozenId);
}

export function installOverviewReuse() {
    const controls = Main.overview?._overview?.controls;
    const display = controls?._workspacesDisplay;
    if (!display || typeof display.prepareToEnterOverview !== 'function' ||
        !Array.isArray(display._workspacesViews) || !display._scrollAdjustment ||
        !controls._stateAdjustment || !controls._searchController)
        return () => {};

    const proto = Object.getPrototypeOf(display);
    if (proto.prepareToEnterOverview !== display.prepareToEnterOverview)
        return () => {};
    const injection = new InjectionManager();
    let currentMonitors = null;
    injection.overrideMethod(proto, 'prepareToEnterOverview', original => {
        return function (...args) {
            if (this !== display)
                return original.apply(this, args);
            if (canKeepViews(this, controls, currentMonitors))
                return;
            currentMonitors = null;
            const result = original.apply(this, args);
            currentMonitors = Main.layoutManager.monitors;
            return result;
        };
    });
    return () => injection.clear();
}
