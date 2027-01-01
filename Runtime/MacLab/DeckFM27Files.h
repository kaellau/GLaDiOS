// SPDX-License-Identifier: GPL-3.0-only
#pragma once
#import <Foundation/Foundation.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <stdio.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

// The real directory must live under Documents. Files does not expose a
// link from Documents back into Library. Keep the game's original path
// working with a relative link that survives an iOS container relocation.
static int fmFilesDir(int parent, const char *name) {
    if (parent < 0 || (mkdirat(parent, name, 0700) && errno != EEXIST)) return -1;
    return openat(parent, name, O_RDONLY | O_DIRECTORY | O_CLOEXEC | O_NOFOLLOW);
}

static int fmFilesType(int parent, const char *name) {
    struct stat st;
    if (!fstatat(parent, name, &st, AT_SYMLINK_NOFOLLOW)) return st.st_mode & S_IFMT;
    return errno == ENOENT ? 0 : -1;
}

static bool fmFilesLinked(int support, int documents, const char *name, const char *target) {
    char path[PATH_MAX];
    ssize_t n = readlinkat(support, name, path, sizeof path);
    if (n < 0 || (size_t)n != strlen(target) || memcmp(path, target, n)) return false;
    struct stat link, live;
    return !fstatat(documents, name, &live, AT_SYMLINK_NOFOLLOW) && S_ISDIR(live.st_mode) &&
           !fstatat(support, name, &link, 0) && link.st_dev == live.st_dev && link.st_ino == live.st_ino;
}

static const char *fmFilesExpose(NSString *home, int support, int documents, NSString *folder) {
    const char *name = folder.fileSystemRepresentation;
    NSString *relative = [@"../../../Documents/Sports Interactive" stringByAppendingPathComponent:folder];
    const char *target = relative.fileSystemRepresentation;
    int src = fmFilesType(support, name), dst = fmFilesType(documents, name);
    if (src == S_IFLNK) {
        if (!fmFilesLinked(support, documents, name, target)) return "check-link-or-missing-folder";
    } else {
        if ((src && src != S_IFDIR) || (dst && dst != S_IFDIR)) return "unsafe-path";
        if (src && dst) return "conflict-kept-both";
        if (src) {
            // Finish the independent private snapshot before moving any
            // live data. An interrupted copy never becomes the live folder.
            NSString *base = [home stringByAppendingPathComponent:@"Library/Application Support/Sports Interactive"];
            NSString *original = [base stringByAppendingPathComponent:folder];
            NSString *snapshot = [NSString stringWithFormat:@".GLaDiOS-original-%@-%@", folder, NSUUID.UUID.UUIDString];
            NSString *backup = [base stringByAppendingPathComponent:snapshot];
            if (![NSFileManager.defaultManager copyItemAtPath:original toPath:backup error:NULL])
                return "backup-failed-kept-original";
            if (renameatx_np(support, name, documents, name, RENAME_EXCL))
                return "move-failed-kept-original";
        } else if (!dst && mkdirat(documents, name, 0700)) {
            return "create-failed";
        }
        // A launch interrupted just after the rename resumes here with
        // only a public directory. Never replace another folder or link.
        if (symlinkat(target, support, name)) {
            if (src && !renameatx_np(documents, name, support, name, RENAME_EXCL))
                return "link-failed-restored-original";
            return "link-failed-data-in-files";
        }
        if (!fmFilesLinked(support, documents, name, target)) return "check-link-or-missing-folder";
    }
    int live = openat(documents, name, O_RDONLY | O_DIRECTORY | O_CLOEXEC | O_NOFOLLOW);
    if (live < 0) return "open-failed";
    int graphics = fmFilesDir(live, "graphics");
    int games = fmFilesDir(live, "games");
    if (graphics >= 0) close(graphics);
    if (games >= 0) close(games);
    close(live);
    if (graphics < 0 || games < 0) return "check-graphics-or-games";
    return src == S_IFDIR ? "moved-with-backup" : "linked";
}

// Scope access to FM27. Do not share the rest of Application Support,
// other games, or Steam's private state. Only fixed labels reach the log.
static void DeckFM27Files(NSString *home, uint32_t app, void (*note)(const char *)) {
    if (app != 4530410 && app != 4530370) return;
    if (!home.isAbsolutePath) return;
    int root = open(home.fileSystemRepresentation, O_RDONLY | O_DIRECTORY | O_CLOEXEC | O_NOFOLLOW);
    int docs = fmFilesDir(root, "Documents");
    int publicSI = fmFilesDir(docs, "Sports Interactive");
    int library = fmFilesDir(root, "Library");
    int support = fmFilesDir(library, "Application Support");
    int privateSI = fmFilesDir(support, "Sports Interactive");
    if (publicSI < 0 || privateSI < 0) {
        note("[fm27] Files: check Sports Interactive directory permissions or links\n");
    } else {
        // The demo can use the retail folder. Prefer existing data and
        // never combine separate careers from two editions.
        NSString *retail = @"Football Manager 27", *demo = @"Football Manager 27 Demo";
        bool hasRetail = fmFilesType(privateSI, retail.UTF8String) || fmFilesType(publicSI, retail.UTF8String);
        bool hasDemo = fmFilesType(privateSI, demo.UTF8String) || fmFilesType(publicSI, demo.UTF8String);
        for (NSString *folder in @[demo, retail]) {
            if ([folder isEqual:demo] && (app != 4530410 || (!hasDemo && hasRetail))) continue;
            if ([folder isEqual:retail] && app == 4530410 && !hasRetail && hasDemo) continue;
            const char *status = fmFilesExpose(home, privateSI, publicSI, folder);
            char line[180];
            snprintf(line, sizeof line, "[fm27] Files: Sports Interactive/%s %s\n", folder.UTF8String, status);
            note(line);
        }
    }
    int descriptors[] = {privateSI, support, library, publicSI, docs, root};
    for (unsigned i = 0; i < sizeof descriptors / sizeof *descriptors; ++i)
        if (descriptors[i] >= 0) close(descriptors[i]);
}
