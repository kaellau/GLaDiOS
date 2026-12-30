// SPDX-License-Identifier: GPL-3.0-only
#include "DeckLaunchEvent.h"
#include <stdatomic.h>
#include <string.h>

// The Steamworks SDK returns ESteamAPIInitResult to its caller. Observe
// the original result before a game that requires Steam exits. Pass both
// input and diagnostic buffer straight through. Never read or store them.
typedef int32_t (*DeckClientInit)(const char *, char *);
static _Atomic(DeckClientInit) deckClientInit;

static int32_t DeckObserveClientInit(const char *versions, char *error) {
    DeckClientInit original = atomic_load(&deckClientInit);
    int32_t result = original(versions, error);
    DeckObserveService(DeckServiceSteam, result);
    return result;
}

// Older Steamworks versions return a boolean. The API does not identify
// which condition failed. Never turn this into a claim of missing ownership
// or a failed game launch. A number of games continue in single-player mode.
typedef bool (*DeckLegacyInit)(void);
static _Atomic(DeckLegacyInit) deckBooleanInit;

static bool DeckObserveBooleanInit(void) {
    DeckLegacyInit original = atomic_load(&deckBooleanInit);
    bool result = original();
    DeckObserveService(DeckServiceSteam, result ? 0 : 1);
    return result;
}

static void *DeckServiceSymbol(const GuestLinkSet *set, const char *symbol, void *value) {
    if (!set || !symbol || !value) return value;
    bool modern = !strcmp(symbol, "SteamInternal_SteamAPI_Init");
#if !GLADIOS_MAC_STEAM_USB
    if (!modern && strcmp(symbol, "SteamAPI_Init")) return value;
#endif
    const GuestLibrary *lib = gl_library_at(set, (uintptr_t)value);
    if (!lib || !lib->path) return value;
    const char *leaf = strrchr(lib->path, '/');
    if (!leaf || (strcmp(leaf + 1, "libsteam_api.dylib") &&
                  (strcmp(leaf + 1, "steam_api") ||
                   !strstr(lib->path, "/steam_api.bundle/Contents/MacOS/steam_api")))) return value;
#if GLADIOS_MAC_STEAM_USB
    extern void *DeckUSBResolve(const char *, const char *, void *);
    value = DeckUSBResolve(lib->path, symbol, value);
    if (!value || (!modern && strcmp(symbol, "SteamAPI_Init"))) return value;
#endif
    if (modern) {
        DeckClientInit known = NULL, original = (DeckClientInit)value;
        if (!atomic_compare_exchange_strong(&deckClientInit, &known, original) && known != original)
            return value;
        return (void *)DeckObserveClientInit;
    }
    DeckLegacyInit known = NULL, original = (DeckLegacyInit)value;
    if (!atomic_compare_exchange_strong(&deckBooleanInit, &known, original) && known != original)
        return value;
    return (void *)DeckObserveBooleanInit;
}

// FM27 imports Steam through a Unity bundle. Match the verified importer and
// supplier in the same application, using GuestLink's canonical paths.
static bool DeckFM27SteamImport(const GuestBinder *binder, const GuestLibrary *lib, const char *symbol) {
    if (strcmp(symbol, "_SteamInternal_SteamAPI_Init") && strcmp(symbol, "_SteamAPI_Init")) return false;
    const GuestLinkSet *set = binder->set;
    if (!set->root || !set->executable || !lib->path) return false;
    const char *bundle = strrchr(set->root, '/');
    if (!bundle || strcmp(bundle, "/fm.app")) return false;
    size_t n = strlen(set->root);
    if (strncmp(set->executable, set->root, n) ||
        (strcmp(set->executable + n, "/Contents/MacOS/Football Manager 27") &&
         strcmp(set->executable + n, "/Contents/MacOS/Football Manager 27 Demo"))) return false;
    if (strncmp(lib->path, set->root, n) ||
        strcmp(lib->path + n, "/Contents/PlugIns/game_plugin.bundle/Contents/Frameworks/libsteam_api.dylib"))
        return false;
    for (size_t i = 0; i < set->count; i++) {
        const GuestLibrary *caller = &set->libraries[i];
        if (&caller->image == binder->image)
            return caller->path && !strncmp(caller->path, set->root, n) &&
                !strcmp(caller->path + n, "/Contents/PlugIns/game_plugin.bundle/Contents/MacOS/game_plugin");
    }
    return false;
}

// Only accept a direct import from the verified library that actually
// supplied the entry. Neither look up nor supply missing APIs.
static uint64_t DeckNativeService(const GuestBinder *binder, int ordinal, const char *symbol,
                                  const char *provider, uint64_t value) {
    if (!value || !symbol || symbol[0] != '_' || strncmp(symbol + 1, "Steam", 5) ||
        ordinal <= 0 || !provider || !binder || !binder->set || !binder->image) return value;
    const GuestLibrary *lib = gl_library_at(binder->set, value);
    if (!lib || !lib->install_name || strcmp(provider, lib->install_name)) return value;
    if (binder->image != binder->set->executable_image && !DeckFM27SteamImport(binder, lib, symbol)) return value;
    return (uintptr_t)DeckServiceSymbol(binder->set, symbol + 1, (void *)(uintptr_t)value);
}
