// SPDX-License-Identifier: GPL-3.0-only
#import "DeckFM27Files.h"
#include <assert.h>

static NSString *const support = @"Library/Application Support/Sports Interactive/";
static NSString *const documents = @"Documents/Sports Interactive/";
static NSString *const demo = @"Football Manager 27 Demo";
static NSString *const retail = @"Football Manager 27";
static NSFileManager *fs;
static NSMutableString *report;

static void note(const char *line) { [report appendString:@(line)]; }
static void run(NSString *home, uint32_t app) {
    report = [NSMutableString new];
    DeckFM27Files(home, app, note);
}
static NSString *at(NSString *base, NSString *path) { return [base stringByAppendingPathComponent:path]; }
static void make(NSString *dir) {
    assert([fs createDirectoryAtPath:dir withIntermediateDirectories:YES attributes:nil error:NULL]);
}
static void put(NSString *path, NSString *text) {
    make(path.stringByDeletingLastPathComponent);
    assert([text writeToFile:path atomically:YES encoding:NSUTF8StringEncoding error:NULL]);
}
static NSString *readText(NSString *path) {
    return [NSString stringWithContentsOfFile:path encoding:NSUTF8StringEncoding error:NULL];
}
static bool exists(NSString *path) { return [fs fileExistsAtPath:path]; }

int main(void) {
    @autoreleasepool {
        fs = NSFileManager.defaultManager;
        NSString *base = at(fs.currentDirectoryPath, NSUUID.UUID.UUIDString);
        NSString *home = at(base, @"container A");
        NSString *si = at(home, support), *old = at(si, demo), *live = at(at(home, documents), demo);
        NSString *save = @"games/My Career.fm";
        put(at(old, save), @"original");
        put(at(old, @"tactics/test.fmf"), @"tactic");
        put(at(old, @"cloud/games/another.fm"), @"cloud");
        put(at(si, @"Other Game/private"), @"private");
        run(home, 42);
        assert(!report.length && !exists(live));
        run(home, 4530410);
        assert([report containsString:@"moved-with-backup"]);
        assert(!exists(at(at(home, documents), retail)) && !exists(at(at(home, documents), @"Other Game")));
        struct stat st;
        assert(!lstat(live.fileSystemRepresentation, &st) && S_ISDIR(st.st_mode));
        assert(!lstat(old.fileSystemRepresentation, &st) && S_ISLNK(st.st_mode));
        assert([readText(at(live, save)) isEqual:@"original"]);
        assert([readText(at(live, @"tactics/test.fmf")) isEqual:@"tactic"]);
        assert([readText(at(live, @"cloud/games/another.fm")) isEqual:@"cloud"]);
        assert(exists(at(live, @"graphics")));
        put(at(live, @"graphics/logos/config.xml"), @"logos");
        put(at(live, @"graphics/faces/test.png"), @"face");
        assert([readText(at(old, @"graphics/logos/config.xml")) isEqual:@"logos"]);
        assert([readText(at(old, @"graphics/faces/test.png")) isEqual:@"face"]);
        put(at(old, save), @"new career");
        assert([readText(at(live, save)) isEqual:@"new career"]);
        run(home, 4530410);
        assert([report containsString:@"linked"]);
        int backups = 0;
        for (NSString *child in [fs contentsOfDirectoryAtPath:si error:NULL]) {
            if (![child hasPrefix:@".GLaDiOS-original-"]) continue;
            ++backups;
            assert([readText(at(at(si, child), save)) isEqual:@"original"]);
        }
        assert(backups == 1);
        NSString *relocated = at(base, @"container B");
        assert([fs moveItemAtPath:home toPath:relocated error:NULL]);
        run(relocated, 4530410);
        assert([report containsString:@"linked"]);
        assert([readText(at(at(at(relocated, support), demo), save)) isEqual:@"new career"]);
        puts("PASS: FM27 private backup, live game saves, logo and face imports, relaunch and relocation");

        home = at(base, @"retail");
        old = at(at(home, support), retail);
        live = at(at(home, documents), retail);
        put(at(old, save), @"retail");
        run(home, 4530410);
        assert([readText(at(live, save)) isEqual:@"retail"]);
        assert(!exists(at(at(home, documents), demo)));
        run(home, 4530370);
        assert([report containsString:@"linked"]);
        home = at(base, @"clean");
        make(home);
        run(home, 4530370);
        assert(exists(at(at(at(home, documents), retail), @"graphics")));
        assert(!exists(at(at(home, documents), demo)));
        home = at(base, @"already-visible");
        put(at(at(at(home, documents), demo), save), @"existing");
        run(home, 4530410);
        assert([readText(at(at(at(home, support), demo), save)) isEqual:@"existing"]);
        puts("PASS: FM27 demo using retail layout, fresh install and existing Files directory");

        home = at(base, @"conflict");
        old = at(at(home, support), demo);
        live = at(at(home, documents), demo);
        put(at(old, save), @"private");
        put(at(live, save), @"visible");
        run(home, 4530410);
        assert([report containsString:@"conflict-kept-both"]);
        assert([readText(at(old, save)) isEqual:@"private"]);
        assert([readText(at(live, save)) isEqual:@"visible"]);
        home = at(base, @"redirect");
        old = at(at(home, support), demo);
        put(at(old, save), @"private");
        make(at(home, @"Documents"));
        assert(!symlink(base.fileSystemRepresentation, at(home, @"Documents/Sports Interactive").fileSystemRepresentation));
        run(home, 4530410);
        assert([report containsString:@"permissions or links"]);
        assert(!exists(at(base, demo)) && [readText(at(old, save)) isEqual:@"private"]);
        home = at(base, @"unexpected-link");
        make(at(home, support));
        assert(!symlink(base.fileSystemRepresentation, at(at(home, support), demo).fileSystemRepresentation));
        run(home, 4530410);
        assert([report containsString:@"check-link-or-missing-folder"]);
        assert(!exists(at(base, @"graphics")));
        puts("PASS: FM27 conflicting folders and unexpected symlinks preserved");
    }
    return 0;
}
