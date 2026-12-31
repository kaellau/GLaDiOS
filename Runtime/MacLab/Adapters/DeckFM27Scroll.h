// SPDX-License-Identifier: GPL-3.0-only
#pragma once
#include <math.h>
#include <stdbool.h>

// Distances are UIKit points, independent of the guest's resolution.
typedef struct {
    double lastY, lastTime, speed;
    bool scrolling;
} DeckFM27Scroll;

static inline bool FMVertical(double dx, double dy) {
    return fabs(dy) >= 7 && fabs(dy) > 1.2 * fabs(dx);
}

static inline double FMMove(DeckFM27Scroll *s, double y, double now) {
    double dy = y - s->lastY, dt = now - s->lastTime;
    if (dt <= 0) return 0;
    double v = fmax(-1800, fmin(1800, dy / fmax(dt, .005)));
    if (dt > .08 || v * s->speed < 0) s->speed = 0;
    s->speed += (v - s->speed) * (1 - exp(-dt / .032));
    s->lastY = y;
    s->lastTime = now;
    return dy / 32;
}

static inline bool FMRelease(DeckFM27Scroll *s, double now) {
    s->scrolling = false;
    if (now - s->lastTime > .075 || fabs(s->speed) < 110) return false;
    s->lastTime = now;
    return true;
}

// Integrate UIScrollView's normal 0.998/ms decay over the actual frame
// interval. Discard stalled frames instead of jumping after a scene switch.
static inline double FMCoast(DeckFM27Scroll *s, double now) {
    double dt = now - s->lastTime;
    if (dt <= 0 || dt > .1 || fabs(s->speed) < 16) return 0;
    double rate = -1000 * log(.998);
    double next = s->speed * exp(-rate * dt);
    double delta = (s->speed - next) / rate;
    s->lastTime = now;
    s->speed = next;
    return delta / 32;
}
