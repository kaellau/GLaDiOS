// SPDX-License-Identifier: GPL-3.0-only
#include "DeckFM27Match.h"
#include <assert.h>

#define ROOT "/test/fm.app"
#define GAME ROOT "/Contents/MacOS/Football Manager 27"
#define BURST ROOT "/Contents/PlugIns/lib_burst_generated.bundle"
#define GADSME ROOT "/Contents/PlugIns/GadsmeMacPlugin.bundle/Contents/MacOS/GadsmePlugin"
static GuestLinkSet set;

int main(void) {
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
    const char *args[4];
    assert(DeckFM27Options(args, false, "log") == 4);
    assert(!strcmp(args[1], "-force-gfx-direct") && !strcmp(args[2], "-logFile") && !strcmp(args[3], "log"));
    assert(DeckFM27Options(args, false, NULL) == 2);
    assert(DeckFM27Options(args, true, "log") == 3 && !strcmp(args[1], "-logFile"));
    assert(DeckFM27Options(args, true, NULL) == 1 && !strcmp(args[0], "-disable-gpu-skinning"));
    puts("PASS: FM27 direct and threaded launch modes, verified plug-in aliases and rejected paths");
}
