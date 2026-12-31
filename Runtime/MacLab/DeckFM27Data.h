// SPDX-License-Identifier: GPL-3.0-only
#pragma once
#include "GuestPaths.h"
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#include <sys/stat.h>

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
