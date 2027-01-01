// SPDX-License-Identifier: GPL-3.0-only
#include "DeckFM27Data.h"
#include <assert.h>
#include <unistd.h>

static void fixture(const char *name) {
    char path[PATH_MAX];
    assert(strlen(name) < sizeof path);
    strcpy(path, name);
    for (char *p = path; *p; p++) {
        if (*p != '/') continue;
        *p = 0;
        if (access(path, F_OK)) assert(!mkdir(path, 0700));
        *p = '/';
    }
    FILE *f = fopen(path, "wb");
    assert(f && fputs("test", f) >= 0 && !fclose(f));
}

int main(void) {
    DeckFM27Data data = {0};
    char actual[PATH_MAX], expected[PATH_MAX], full[PATH_MAX];
    assert(!DeckFM27Lookup(&data, "animations/pack.cat", actual, sizeof actual));
    const char *cases[][2] = {
        {"special folders.xml", "special folders.xml"},
        {"data/game_simulation/constants.fmf", "data/game_simulation/constants.fmf"},
        {"data/sianim/animation/skeletons/", "shared/data/sianim/skeletons"},
        {"data/sianim/animation/skeletons/config.xml", "shared/data/sianim/skeletons/config.xml"},
        {"animations/pack.cat", "shared/data/sianim/animations/pack.cat"},
        {"data/sianim/animations/locomotion.amd", "shared/data/sianim/animations/locomotion.amd"},
        {"data/database/db/2700/data.dat", "shared/data/database/db/2700/data.dat"},
        {"fm.app/Contents/Resources/data/simatch.fmf", "shared/data/simatch.fmf"},
        {"./game_simulation/quick starts/China.qfm", "data/game_simulation/quick starts/China.qfm"}
    };
    assert(!mkdir("fm-files", 0700) && !chdir("fm-files"));
    fixture(FM27_RESOURCES "/special folders.xml");
    assert(DeckFM27DataRoot(&data, "."));
    for (size_t i = 0; i < sizeof cases / sizeof *cases; i++) {
        const char *request = cases[i][0];
        snprintf(full, sizeof full, FM27_RESOURCES "/%s", cases[i][1]);
        if (request[strlen(request)-1] == '/') {
            fixture(FM27_RESOURCES "/shared/data/sianim/skeletons/config.xml");
        } else fixture(full);
        assert(realpath(full, expected));
        assert(DeckFM27Lookup(&data, request, actual, sizeof actual) && !strcmp(actual, expected));
        size_t len = strlen(data.root);
        assert(len + 2 + strlen(request) <= sizeof full);
        strcpy(full, data.root);
        strcat(full, "/");
        strcat(full, request);
        assert(DeckFM27Lookup(&data, full, actual, sizeof actual) && !strcmp(actual, expected));
        assert(!DeckFM27Lookup(&data, request, actual, 4));
    }
    assert(!symlink(data.root, FM27_RESOURCES "/shared/data/sianim/animations/link"));
    const char *denied[] = {"/elsewhere/animations/pack.cat", "animations/link",
        "data/../special folders.xml", "animations/absent", "fm.app/Contents/MacOS/other"};
    for (size_t i = 0; i < sizeof denied / sizeof *denied; i++)
        assert(!DeckFM27Lookup(&data, denied[i], actual, sizeof actual));
    // The launcher may use a different root spelling from the image seal.
    // Resolve only the root and verify the exact nested plug-in path.
    fixture("fm.app/Contents/PlugIns/game_plugin.bundle/Contents/MacOS/game_plugin");
    assert(realpath("fm.app/Contents/PlugIns/game_plugin.bundle/Contents/MacOS/game_plugin", expected));
    assert(!symlink(".", "foundation-alias"));
    DeckFM27Data alias;
    assert(DeckFM27DataRoot(&alias, "foundation-alias"));
    assert(DeckFM27PluginPath(&alias, actual) && !strcmp(actual, expected));
    assert(!strcmp(alias.resources, data.resources));
    fixture(FM27_RESOURCES "/shared/data/sianim/skeletons/male/skeleton.json");
    fixture(FM27_RESOURCES "/shared/data/sianim/skeletons/female/skeleton.json");
    assert(!symlink(data.root, FM27_RESOURCES "/shared/data/sicomps"));
    fixture(FM27_RESOURCES "/shared/data/simatchshared.fmf");
    fixture("fm.app/Contents/Resources/Data/StreamingAssets/aa/StandaloneOSX/match-scene_assets_all.bundle");
    assert(DeckFM27WorkingDirectory(&alias, data.root, full));
    assert(!chdir(full));
    assert(access("data/sicomps", F_OK) != 0);
    const char *reads[] = {
        "data/simatch.fmf", "data/simatchshared.fmf",
        "StreamingAssets/aa/StandaloneOSX/match-scene_assets_all.bundle",
        "Data/StreamingAssets/aa/StandaloneOSX/match-scene_assets_all.bundle",
        "data/StreamingAssets/aa/StandaloneOSX/match-scene_assets_all.bundle",
        "data/sianim/animation/skeletons/config.xml",
        "data/sianim/skeletons/male/skeleton.json",
        "data/sianim/skeletons/female/skeleton.json",
        "animations/pack.cat", "data/sianim/animations/locomotion.amd",
        "shared/data/sianim/animations/pack.cat", "data/database/db/2700/data.dat",
        "data/game_simulation/constants.fmf", "special folders.xml"
    };
    for (size_t i = 0; i < sizeof reads / sizeof *reads; i++) {
        FILE *f = fopen(reads[i], "rb");
        assert(f && fgetc(f) == 't' && !fclose(f));
    }
    puts("PASS: FM27 canonical plugin key and direct reads from the session directory");
    assert(!chdir(data.resources));
    assert(!access("data/game_simulation/constants.fmf", R_OK));
    assert(DeckFM27Lookup(&data, "animations/pack.cat", actual, sizeof actual));
    assert(!chdir(data.root));
    assert(!rename("fm.app/Contents/Resources/Data/StreamingAssets", "real-streaming"));
    assert(!symlink(data.root, "fm.app/Contents/Resources/Data/StreamingAssets"));
    assert(DeckFM27WorkingDirectory(&alias, data.root, full) && !chdir(full));
    assert(access("StreamingAssets", F_OK) && access("Data/StreamingAssets", F_OK));
    assert(!access("data/simatchshared.fmf", R_OK));
    puts("PASS: FM27 match bundles and rejection of redirected StreamingAssets");
    puts("PASS: FM27 simulation data, skeletons, animation catalogue and locomotion lookups");
}
