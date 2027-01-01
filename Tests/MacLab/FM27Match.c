// SPDX-License-Identifier: GPL-3.0-only
#include "DeckFM27Match.h"
#include "Adapters/DeckFM27Switch.h"
#include <assert.h>
#include "Adapters/DeckFM27Scroll.h"

static double glide(int hz) {
    DeckFM27Scroll s = {0};
    for (int i = 1; i <= hz / 5; i++)
        assert(FMMove(&s, 700.0 * i / hz, (double)i / hz) > 0);
    assert(FMRelease(&s, .2));
    double distance = 0;
    for (int i = 1; i < 5 * hz; i++) {
        double d = FMCoast(&s, .2 + (double)i / hz);
        if (!d) return distance;
        assert(d > 0);
        distance += d;
    }
    assert(0);
    return 0;
}

#define ROOT "/test/fm.app"
#define GAME ROOT "/Contents/MacOS/Football Manager 27"
#define BURST ROOT "/Contents/PlugIns/lib_burst_generated.bundle"
#define GADSME ROOT "/Contents/PlugIns/GadsmeMacPlugin.bundle/Contents/MacOS/GadsmePlugin"
static GuestLinkSet set;

int main(void) {
    assert(!FMVertical(1, 5) && !FMVertical(25, 18) && FMVertical(1, -10));
    assert(glide(60) > 8 && fabs(glide(60) - glide(120)) < .05);
    DeckFM27Scroll scroll = {0};
    assert(FMMove(&scroll, 32, .02) == 1);
    assert(FMMove(&scroll, 0, .04) == -1 && scroll.speed < 0);
    assert(!FMRelease(&scroll, .2) && !FMCoast(&scroll, 1.2));
    puts("PASS: FM27 swipe classification, reversal, 60/120Hz momentum and stop");
    set.root = ROOT;
    set.executable = GAME " Demo";
    set.count = 2;
    set.libraries[0].path = BURST;
    set.libraries[1].path = GADSME;
    size_t idx = 42;
    assert(!DeckFM27Alias(&set, "lib_burst_generated", &idx) && idx == 42);
    set.libraries[0].slide = set.libraries[1].slide = 4096;
    assert(DeckFM27Alias(&set, "burst_generated", &idx) && idx == 1);
    assert(DeckFM27Alias(&set, "lib_burst_generated.dylib", &idx) && idx == 1);
    assert(DeckFM27Alias(&set, "GadsmeMacPlugin.bundle", &idx) && idx == 2);
    set.executable = GAME;
    assert(DeckFM27Alias(&set, "GadsmeMacPlugin", &idx) && idx == 2);
    assert(!DeckFM27Alias(&set, "../GadsmeMacPlugin", &idx));
    assert(!DeckFM27Alias(&set, "/elsewhere/lib_burst_generated", &idx));
    assert(!DeckFM27Alias(&set, "BacktraceMacUnity", &idx));
    set.libraries[1].path = "/outside" GADSME;
    assert(!DeckFM27Alias(&set, "GadsmeMacPlugin", &idx));
    set.executable = GAME " Other";
    assert(!DeckFM27Alias(&set, "burst_generated", &idx));
    assert(!DeckFM27Module("/private/player info"));
    assert(!strcmp(DeckFM27Module(GADSME), "GadsmePlugin"));
    const char *args[FM27_MAX_ARGS];
    assert(!strcmp(FM27_DISPLAY, "1028x720"));
    for (unsigned mode = 0; mode < 4; ++mode) {
        bool threaded = mode & 1, logging = mode & 2;
        size_t n = DeckFM27Options(args, threaded, logging ? "log" : NULL);
        assert(n == 5u + !threaded + (logging ? 2u : 0u));
        assert(n <= FM27_MAX_ARGS && !strcmp(args[0], "-disable-gpu-skinning"));
        if (!threaded) assert(!strcmp(args[1], "-force-gfx-direct"));
        if (logging) assert(!strcmp(args[n-6], "-logFile") && !strcmp(args[n-5], "log"));
        assert(!strcmp(args[n-4], "-screen-width") && !strcmp(args[n-3], "1028"));
        assert(!strcmp(args[n-2], "-screen-height") && !strcmp(args[n-1], "720"));
    }
    DeckFM27Switch state = {0};
    assert(!DeckFM27Transition(&state, FMActivated));
    for (unsigned i = 0; i < 100; ++i) {
        assert(DeckFM27Transition(&state, FMWillDeactivate) == FMResign);
        assert(!DeckFM27Transition(&state, FMWillDeactivate));
        assert(DeckFM27Transition(&state, FMEnteredBackground) == FMHide);
        assert(!DeckFM27Transition(&state, FMEnteredBackground));
        assert(DeckFM27Transition(&state, FMActivated) == (FMShow | FMResume));
        assert(!DeckFM27Transition(&state, FMActivated));
    }
    assert(DeckFM27Transition(&state, FMWillDeactivate) == FMResign);
    assert(DeckFM27Transition(&state, FMActivated) == FMResume);
    assert(DeckFM27Transition(&state, FMEnteredBackground) == (FMResign | FMHide));
    assert(DeckFM27Transition(&state, FMActivated) == (FMShow | FMResume));
    puts("PASS: FM27 fixed 1028x720, repeated scene switches, cancelled and duplicate transitions");
    puts("PASS: FM27 direct and threaded launch modes, verified plug-in aliases and rejected paths");
}
