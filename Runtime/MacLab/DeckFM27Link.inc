// SPDX-License-Identifier: GPL-3.0-only
// Called only after the normal @rpath search failed. Some Steam installs
// have versioned framework binaries but no usable unversioned alias.
// Resolve only a dependency of FM's verified game_plugin already in the
// link set. Never search the game directory or add another image.
static bool deckFM27Resolve(const GuestLinkSet *set, const GuestImage *from,
                           const char *file, const char *name, char *out, size_t size) {
    const char *bundle = strrchr(set->root, '/');
    if (!bundle || strcmp(bundle, "/fm.app") || !from || !file) return false;
    const GuestLibrary *caller = library_of(set, from);
    const size_t root = strlen(set->root);
    if (!caller || !caller->path || strcmp(caller->path, file) ||
        strncmp(file, set->root, root) ||
        strcmp(file + root, "/Contents/PlugIns/game_plugin.bundle/Contents/MacOS/game_plugin"))
        return false;
    const char *target = NULL;
    if (!strcmp(name, "libsteam_api.dylib") || !strcmp(name, "libEOSSDK-Mac-Shipping.dylib"))
        target = name;
    else if (!strcmp(name, "PlayFabPartyMac.framework/PlayFabPartyMac") ||
             !strcmp(name, "PlayFabPartyMac.framework/Versions/A/PlayFabPartyMac"))
        target = "PlayFabPartyMac.framework/Versions/A/PlayFabPartyMac";
    else if (!strcmp(name, "PlayFabMultiplayerFramework_macOS.framework/PlayFabMultiplayerFramework_macOS") ||
             !strcmp(name, "PlayFabMultiplayerFramework_macOS.framework/Versions/A/PlayFabMultiplayerFramework_macOS"))
        target = "PlayFabMultiplayerFramework_macOS.framework/Versions/A/PlayFabMultiplayerFramework_macOS";
    if (!target) return false;
    char path[PATH_MAX];
    int n = snprintf(path, sizeof path, "%s/Contents/PlugIns/game_plugin.bundle/Contents/Frameworks/%s",
                     set->root, target);
    if (n < 0 || (size_t)n >= sizeof path) return false;
    for (size_t i = 0; i < set->count; ++i) {
        if (set->libraries[i].path && !strcmp(set->libraries[i].path, path))
            return accept(set, path, out, size) && !strcmp(out, path);
    }
    return false;
}
