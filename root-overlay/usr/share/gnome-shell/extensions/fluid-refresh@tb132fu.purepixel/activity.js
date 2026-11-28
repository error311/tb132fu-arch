// SPDX-License-Identifier: GPL-2.0-or-later
// No polling or hardware access. Times are monotonic milliseconds.
export class ActivityPolicy {
    constructor() {
        this.lastActivity = 0;
        this.ignorePaintUntil = 0;
        this.paintBurst = [];
    }

    input(now) {
        this.lastActivity = now;
        return true;
    }

    paint(now, _high) {
        if (now < this.ignorePaintUntil)
            return false;
        // A clock update or one cursor repaint does not cause a mode switch.
        this.paintBurst = this.paintBurst.filter(t => now - t < 160);
        this.paintBurst.push(now);
        if (this.paintBurst.length < 3)
            return false;
        this.paintBurst = [];
        this.lastActivity = now;
        return true;
    }

    switched(now) {
        // Modesetting itself repaints the desktop. Do not feed it back as input.
        this.ignorePaintUntil = now + 1500;
        this.paintBurst = [];
    }

    idleDelay(now) {
        return Math.max(0, this.lastActivity + 2200 - now);
    }
}
