// SPDX-License-Identifier: GPL-3.0-only
#pragma once
#include "GuestLink.h"
#include <string.h>
#include <stdint.h>

// The Unity plug-in name need not be the executable name. Only resolve
// these specific leaf aliases after a normal lookup failed, and only to
// binaries already present in the verified, mapped game. No new file I/O.
static inline bool DeckFM27Alias(const GuestLinkSet *set, const char *name, size_t *index) {
    if (!set || !set->root || !set->executable || !name || !index) return false;
    const char *bundle = strrchr(set->root, '/');
    if (!bundle || strcmp(bundle, "/fm.app")) return false;
    size_t root = strlen(set->root);
    if (strncmp(set->executable, set->root, root)) return false;
    const char *program = set->executable + root;
    if (strcmp(program, "/Contents/MacOS/Football Manager 27 Demo") &&
        strcmp(program, "/Contents/MacOS/Football Manager 27")) return false;
    const char *target;
    if (!strcmp(name, "GadsmeMacPlugin") || !strcmp(name, "GadsmeMacPlugin.bundle") ||
        !strcmp(name, "GadsmePlugin.bundle"))
        target = "/Contents/PlugIns/GadsmeMacPlugin.bundle/Contents/MacOS/GadsmePlugin";
    else if (!strcmp(name, "lib_burst_generated") || !strcmp(name, "burst_generated") ||
             !strcmp(name, "lib_burst_generated.dylib"))
        target = "/Contents/PlugIns/lib_burst_generated.bundle";
    else return false;
    for (size_t i = 0; i < set->count; ++i) {
        const GuestLibrary *lib = &set->libraries[i];
        if (lib->slide && lib->path && !strncmp(set->root, lib->path, root) &&
            !strcmp(lib->path + root, target)) {
            *index = i + 1;
            return true;
        }
    }
    return false;
}

// A diagnostic may contain only a fixed label, never the caller's path.
static inline const char *DeckFM27Module(const char *path) {
    if (!path) return NULL;
    const char *leaf = strrchr(path, '/');
    leaf = leaf ? leaf + 1 : path;
    static const char *const names[] = {
        "game_plugin", "UnityPlayer.dylib", "GameAssembly.dylib", "libsteam_api.dylib",
        "libEOSSDK-Mac-Shipping.dylib", "PlayFabPartyMac", "PlayFabMultiplayerFramework_macOS",
        "GadsmePlugin", "BacktraceMacUnity", "lib_burst_generated.bundle"
    };
    for (size_t i = 0; i < sizeof names / sizeof *names; ++i)
        if (!strcmp(leaf, names[i])) return names[i];
    return NULL;
}

// One virtual monitor, independent of the folded/unfolded host window.
#define FM27_WIDTH "1028"
#define FM27_HEIGHT "720"
#define FM27_DISPLAY FM27_WIDTH "x" FM27_HEIGHT
enum { FM27_MAX_ARGS = 8 };

// Unity consumes argv during initialization. A folder can only select the
// previous rendering mode. Its contents are never read or executed.
static inline size_t DeckFM27Options(const char **args, bool threaded, const char *log) {
    size_t n = 0;
    args[n++] = "-disable-gpu-skinning";
    if (!threaded) args[n++] = "-force-gfx-direct";
    if (log) { args[n++] = "-logFile"; args[n++] = log; }
    args[n++] = "-screen-width";
    args[n++] = FM27_WIDTH;
    args[n++] = "-screen-height";
    args[n++] = FM27_HEIGHT;
    return n;
}
