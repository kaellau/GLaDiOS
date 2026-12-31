// SPDX-License-Identifier: GPL-3.0-only
#pragma once
#include "GuestPaths.h"
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#include <sys/stat.h>
#include <unistd.h>
#include <fcntl.h>

#define FM27_RESOURCES "fm.app/Contents/PlugIns/game_plugin.bundle/Contents/Resources"

typedef struct {
    char root[PATH_MAX];
    char resources[PATH_MAX];
} DeckFM27Data;

static inline bool DeckFM27DataRoot(DeckFM27Data *data, const char *root) {
    *data = (DeckFM27Data){0};
    char path[PATH_MAX], actual[PATH_MAX];
    if (!root || !realpath(root, data->root)) return false;
    int n = snprintf(path, sizeof path, "%s/" FM27_RESOURCES, data->root);
    if (n <= 0 || (size_t)n >= sizeof path || !realpath(path, actual) || strcmp(actual, path))
        return false;
    memcpy(data->resources, path, n + 1);
    return true;
}

static inline bool fm27Component(const char *path, const char *name) {
    size_t n = strlen(name);
    return !strncasecmp(path, name, n) && (!path[n] || path[n] == '/');
}

// Look only inside the simulation's Resources. Reject symlinks, including
// intermediate links, and preserve the actual spelling for the caller.
static inline bool fm27Find(const DeckFM27Data *data, const char *dir, const char *name,
                            char *out, size_t size) {
    char path[PATH_MAX], actual[PATH_MAX];
    int n = snprintf(path, sizeof path, "%s/%s%s", data->resources, dir, name);
    if (n <= 0 || (size_t)n >= sizeof path) return false;
    while (n && path[n-1] == '/') path[--n] = 0;
    if (!realpath(path, actual)) {
        char variant[PATH_MAX];
        if (!gp_case_insensitive(NULL, path, variant, sizeof variant) ||
            !realpath(variant, actual) || strcmp(variant, actual)) return false;
    } else if (strcmp(path, actual)) return false;
    struct stat st;
    if (lstat(actual, &st) || !(S_ISDIR(st.st_mode) || S_ISREG(st.st_mode))) return false;
    size_t length = strlen(actual);
    if (length >= size) return false;
    memcpy(out, actual, length + 1);
    return true;
}

// Only after an unsuccessful read or metadata lookup. FM uses both
// simulation-relative and shared-relative names for the same assets.
static inline bool DeckFM27Lookup(const DeckFM27Data *data, const char *path, char *out, size_t size) {
    if (!data->resources[0] || !path || !*path || !out || !size) return false;
    if (*path == '/') {
        const char *base = data->root;
        if (!strncmp(base, "/private/var/", 13) && !strncmp(path, "/var/", 5)) base += 8;
        size_t len = strlen(base);
        if (strncmp(path, base, len) || path[len] != '/') return false;
        path += len + 1;
    }
    while (!strncmp(path, "./", 2)) path += 2;
    const char *const prefixes[] = {
        FM27_RESOURCES "/", "fm.app/Contents/PlugIns/game_plugin.bundle/Contents/MacOS/../Resources/",
        "fm.app/Contents/PlugIns/game_plugin.bundle/Contents/MacOS/",
        "fm.app/Contents/MacOS/../Resources/",
        "fm.app/Contents/Resources/", "fm.app/Contents/MacOS/", "fm.app/Contents/",
        "fm.app/", "Contents/Resources/", "Resources/"
    };
    for (size_t i = 0; i < sizeof prefixes / sizeof *prefixes; i++) {
        size_t len = strlen(prefixes[i]);
        if (!strncasecmp(path, prefixes[i], len)) { path += len; break; }
    }
    while (!strncmp(path, "./", 2)) path += 2;
    if (strstr(path, "..") || strchr(path, '\\')) return false;
    if (fm27Component(path, "shared/data/sianim/animation/skeletons")) path += strlen("shared/");
    if (fm27Component(path, "shared") || !strcasecmp(path, "special folders.xml") ||
        !strcasecmp(path, "icudt65l.dat"))
        return fm27Find(data, "", path, out, size);
    if (fm27Component(path, "data")) {
        if (fm27Find(data, "", path, out, size) || fm27Find(data, "shared/", path, out, size))
            return true;
        if (!path[4]) return false;
        path += 5;
    }
    if (fm27Component(path, "game_simulation"))
        return fm27Find(data, "data/", path, out, size);
    if (fm27Component(path, "sianim")) {
        if (fm27Find(data, "shared/data/", path, out, size)) return true;
        if (!path[6]) return false;
        path += 7;
    }
    if (fm27Component(path, "animation/skeletons")) path += strlen("animation/");
    if (fm27Component(path, "animations") || fm27Component(path, "skeletons") ||
        fm27Component(path, "schemas"))
        return fm27Find(data, "shared/data/sianim/", path, out, size);
    if (fm27Component(path, "database") || fm27Component(path, "sicomps") ||
        !strcasecmp(path, "simatch.fmf") || !strcasecmp(path, "simatchshared.fmf") ||
        !strcasecmp(path, "editor.fmf"))
        return fm27Find(data, "shared/data/", path, out, size);
    return false;
}

// Steam hashes use the canonical POSIX root. A Foundation path on iOS
// can omit /private and is not a suitable dictionary key.
static inline bool DeckFM27PluginPath(const DeckFM27Data *data, char out[PATH_MAX]) {
    if (!data->resources[0]) return false;
    int n = snprintf(out, PATH_MAX, "%s/fm.app/Contents/PlugIns/game_plugin.bundle/Contents/MacOS/game_plugin",
                     data->root);
    return n > 0 && n < PATH_MAX;
}

// C++ streams and Foundation can bypass the guest's imported C functions.
// Make both simulation and shared data visible to relative system calls in
// a fresh session directory. Never place aliases inside the Steam install.
static inline bool DeckFM27WorkingDirectory(const DeckFM27Data *data, const char *tmp,
                                             char dir[PATH_MAX]) {
    if (!data->resources[0] || !tmp || *tmp != '/') return false;
    int n = snprintf(dir, PATH_MAX, "%s/FM27-XXXXXX", tmp);
    if (n <= 0 || n >= PATH_MAX || !mkdtemp(dir)) return false;
    int fd = open(dir, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
    if (fd < 0) return false;
    bool ready = !mkdirat(fd, "data", 0700) && !mkdirat(fd, "data/sianim", 0700) &&
                 !mkdirat(fd, "data/sianim/animation", 0700);
    const char *const aliases[][2] = {
        {"special folders.xml", "special folders.xml"},
        {"data/game_simulation", "data/game_simulation"},
        {"shared", "shared"},
        {"data/sianim/animations", "shared/data/sianim/animations"},
        {"data/sianim/skeletons", "shared/data/sianim/skeletons"},
        {"data/sianim/animation/skeletons", "shared/data/sianim/skeletons"},
        {"animations", "shared/data/sianim/animations"},
        {"icudt65l.dat", "icudt65l.dat"},
        {"game_simulation", "data/game_simulation"},
        {"data/sianim/schemas", "shared/data/sianim/schemas"},
        {"data/sianim/skeletons_dev_ui_data", "shared/data/sianim/skeletons_dev_ui_data"},
        {"data/database", "shared/data/database"},
        {"data/shared", "shared/data/shared"},
        {"data/sicomps", "shared/data/sicomps"},
        {"data/editor.fmf", "shared/data/editor.fmf"},
        {"data/simatch.fmf", "shared/data/simatch.fmf"},
        {"data/simatchshared.fmf", "shared/data/simatchshared.fmf"}
    };
    for (size_t i = 0; ready && i < sizeof aliases / sizeof *aliases; i++) {
        char target[PATH_MAX];
        if (!fm27Find(data, "", aliases[i][1], target, sizeof target)) {
            // The basic bundle layout is required. Other files vary by depot.
            if (!strcmp(aliases[i][0], "special folders.xml") || !strcmp(aliases[i][0], "data/game_simulation") ||
                !strcmp(aliases[i][0], "shared")) ready = false;
            continue;
        }
        if (symlinkat(target, fd, aliases[i][0])) ready = false;
    }
    // Unity's match bundles live outside the simulation plug-in. Expose
    // their existing directory to relative reads without replacing data/.
    if (ready) {
        char path[PATH_MAX], target[PATH_MAX];
        struct stat st;
        n = snprintf(path, sizeof path, "%s/fm.app/Contents/Resources/Data/StreamingAssets", data->root);
        if (n > 0 && n < PATH_MAX && realpath(path, target) && !strcmp(path, target) &&
            !lstat(target, &st) && S_ISDIR(st.st_mode)) {
            (void)symlinkat(target, fd, "StreamingAssets");
            (void)symlinkat(target, fd, "data/StreamingAssets");
            // On case-insensitive volumes data/ already handles Data/.
            if (!mkdirat(fd, "Data", 0700)) (void)symlinkat(target, fd, "Data/StreamingAssets");
        }
    }
    close(fd);
    return ready;
}
