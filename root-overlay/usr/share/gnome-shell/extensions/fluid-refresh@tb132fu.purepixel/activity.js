// SPDX-License-Identifier: GPL-2.0-or-later
// No polling or hardware access. Times are monotonic milliseconds.
// A short GTK animation can repaint for 350–400 ms. Switching during its
// last few frames is costly and carries 120 Hz into the next Shell gesture.
const SUSTAINED_PAINT_MS = 500;

export class ActivityPolicy {
    constructor() {
        this.lastActivity = 0;
        this.ignorePaintUntil = 0;
        this._resetBurst();
    }

    _resetBurst() {
        this.burstStart = 0;
        this.lastPaint = 0;
        this.paintCount = 0;
    }

    input(now) {
        this.lastActivity = now;
    }

    shellMotion(now) {
        this.input(now);
        // Final repaints of an animated window are not application motion.
        this.ignorePaintUntil = Math.max(this.ignorePaintUntil, now + 120);
        this._resetBurst();
    }

    paint(now, high) {
        if (now < this.ignorePaintUntil)
            return false;
        // Wait for sustained content before rebuilding the monitor. One tap,
        // a keypress or an isolated repaint can begin a Shell transition.
        if (!this.paintCount || now - this.lastPaint > 100) {
            this.burstStart = now;
            this.paintCount = 0;
        }
        this.lastPaint = now;
        this.paintCount++;
        if (this.paintCount < 3 || (!high && now - this.burstStart < SUSTAINED_PAINT_MS))
            return false;
        this._resetBurst();
        this.lastActivity = now;
        return true;
    }

    switched(now) {
        // Modesetting itself repaints the desktop. Do not feed it back as input.
        this.ignorePaintUntil = now + 1500;
        this._resetBurst();
    }

    idleDelay(now) {
        return Math.max(0, this.lastActivity + 2200 - now);
    }
}
