// SPDX-License-Identifier: GPL-3.0-only
// Only synthetic data. No executable mapping, account, game or JIT required.
#import <Foundation/Foundation.h>
#import <CommonCrypto/CommonDigest.h>
#include <assert.h>
#include <limits.h>
#include <unistd.h>

extern bool DeckMacSeal(NSString *, NSString *, NSDictionary *);
extern bool DeckMacCheckImage(const char *, FILE *);
extern bool DeckMacImagesReady(void);

extern CFDictionaryRef DeckMacInspectLibraries(const char *, CFArrayRef);
extern NSArray *DeckFM27Preloads(NSString *, NSArray *);
extern NSArray *DeckFM27DuoPlan(NSString *, NSArray *, NSDictionary *);

static NSDictionary *inspect(NSString *path, NSArray *requests) {
    return CFBridgingRelease(DeckMacInspectLibraries(path.fileSystemRepresentation, (__bridge CFArrayRef)requests));
}

// Exercise the real read-only loader with a dynamically opened framework
// and its own dependency. None of the fixture's functions should run.
static void testGraph(void) {
    NSFileManager *fm = NSFileManager.defaultManager;
    NSString *folder = [fm.currentDirectoryPath stringByAppendingPathComponent:@"graph"];
    NSString *alias = [folder stringByAppendingString:@"-alias"];
    assert(!symlink(folder.fileSystemRepresentation, alias.fileSystemRepresentation));
    char actual[PATH_MAX];
    assert(realpath(alias.fileSystemRepresentation, actual));
    NSString *program = [alias stringByAppendingPathComponent:@"Demo.app/Contents/MacOS/Example"];
    NSString *libs = [@(actual) stringByAppendingPathComponent:@"Demo.app/Contents/Frameworks"];
    NSString *plugin = [libs stringByAppendingPathComponent:@"Player.dylib"];
    NSString *child = [libs stringByAppendingPathComponent:@"Support.dylib"];
    NSDictionary *plain = inspect(program, @[]);
    assert(plain && [plain[@"libraries"] count] == 0);
    // Runtime plug-ins can use a sibling's @rpath name with no LC_RPATH.
    // Finding a file on disk must not add it to the selected plug-ins.
    NSString *plugins = [@(actual) stringByAppendingPathComponent:@"Demo.app/Contents/PlugIns"];
    NSString *first = [plugins stringByAppendingPathComponent:@"libFilters.dylib"];
    NSString *second = [plugins stringByAppendingPathComponent:@"libNeighbor.dylib"];
    assert(!inspect(program, @[first]));
    NSArray *choices = @[first, second];
    assert([inspect(program, choices)[@"libraries"] isEqual:choices]);
    NSString *notPlugin = [libs stringByAppendingPathComponent:@"libFilters.dylib"];
    assert([fm copyItemAtPath:first toPath:notPlugin error:nil]);
    assert(!inspect(program, @[notPlugin, second]));
    NSDictionary *loaded = inspect(program, @[plugin]);
    assert(loaded && [loaded[@"bytes"] unsignedLongLongValue] > [plain[@"bytes"] unsignedLongLongValue]);
    NSArray *expected = @[plugin, child];
    assert([loaded[@"libraries"] isEqual:expected]);
    assert([loaded isEqual:inspect(program, @[plugin, plugin])]);
    assert(!inspect(program, @[@"Player.dylib"]));
    assert(!inspect(program, @[@1]));
    NSString *fmRoot = [@(actual) stringByAppendingPathComponent:@"fm.app/Contents"];
    NSString *fmMain = [fmRoot stringByAppendingPathComponent:@"MacOS/Football Manager 27"];
    NSString *bundle = [fmRoot stringByAppendingPathComponent:@"PlugIns/game_plugin.bundle/Contents"];
    NSString *simulation = [bundle stringByAppendingPathComponent:@"MacOS/game_plugin"];
    NSString *party = [bundle stringByAppendingPathComponent:@"Frameworks/PlayFabPartyMac.framework/Versions/A/PlayFabPartyMac"];
    assert(!inspect(fmMain, @[simulation]));
    NSArray *fmChoices = @[party, simulation];
    assert([inspect(fmMain, fmChoices)[@"libraries"] isEqual:fmChoices]);
    NSString *assembly = [fmRoot stringByAppendingPathComponent:@"Frameworks/GameAssembly.dylib"];
    NSArray *stock = @[assembly, simulation];
    NSString *demo = [fmMain stringByAppendingString:@" Demo"];
    NSArray *planned = DeckFM27DuoPlan(demo, stock, nil);
    assert(planned.count == 3 && [planned containsObject:party]);
    assert([DeckFM27DuoPlan(fmMain, stock, nil) isEqual:planned]);
    assert([DeckFM27DuoPlan(program, stock, nil) isEqual:stock]);
    assert([DeckFM27DuoPlan(demo, stock, @{}) isEqual:stock]);
    assert([DeckFM27DuoPlan(demo, stock, @{party:@"verified"}) isEqual:planned]);
    NSString *aliasSDK = [bundle stringByAppendingPathComponent:@"Frameworks/libsteam_api.dylib"];
    assert(!symlink(party.fileSystemRepresentation, aliasSDK.fileSystemRepresentation));
    assert([DeckFM27DuoPlan(demo, stock, nil) isEqual:planned]);
    NSString *helper = [bundle stringByAppendingPathComponent:@"MacOS/helper"];
    assert([fm copyItemAtPath:simulation toPath:helper error:nil]);
    NSArray *wrongCaller = @[party, helper];
    assert(!inspect(fmMain, wrongCaller));

    NSString *outside = [folder stringByAppendingPathComponent:@"Support.dylib"];
    assert([fm moveItemAtPath:child toPath:outside error:nil]);
    assert(!inspect(program, @[outside]));
    assert(!inspect(program, @[plugin]));
    assert(!symlink(outside.fileSystemRepresentation, child.fileSystemRepresentation));
    assert(!inspect(program, @[plugin]));
}

static NSString *writeImage(NSString *path, NSString *text) {
    NSData *data = [text dataUsingEncoding:NSUTF8StringEncoding];
    assert([data writeToFile:path atomically:YES]);
    unsigned char digest[CC_SHA256_DIGEST_LENGTH];
    CC_SHA256(data.bytes, (CC_LONG)data.length, digest);
    NSMutableString *value = [NSMutableString string];
    for (size_t i = 0; i < sizeof digest; i++) [value appendFormat:@"%02x", digest[i]];
    return value;
}

// Compare the launch-size graph with the stock launcher's full request.
// The fixtures are ARM64 Mac images read as data, even on an Intel runner.
static void testFM27Size(void) {
    char resolved[PATH_MAX];
    assert(realpath("fixture/fm.app/Contents", resolved));
    NSString *base = @(resolved);
    NSString *reporter = [base stringByAppendingPathComponent:
        @"PlugIns/BacktraceMacUnity.bundle/Contents/MacOS/BacktraceMacUnity"];
    NSString *engine = [base stringByAppendingPathComponent:@"Frameworks/GameAssembly.dylib"];
    NSString *required = [base stringByAppendingPathComponent:@"PlugIns/Required.dylib"];
    for (NSString *name in @[@"Football Manager 27 Demo", @"Football Manager 27", @"Other"]) {
        NSString *program = [[base stringByAppendingPathComponent:@"MacOS"] stringByAppendingPathComponent:name];
        NSDictionary *plain = inspect(program, @[]);
        NSDictionary *launch = inspect(program, @[engine]);
        NSDictionary *requested = inspect(program, @[reporter, engine]);
        assert(plain && launch && requested);
        assert([launch[@"bytes"] unsignedLongLongValue] > [plain[@"bytes"] unsignedLongLongValue]);
        assert([requested[@"libraries"] count] == 2 && [requested[@"libraries"] containsObject:reporter]);
        if ([name isEqual:@"Other"]) {
            assert([requested[@"bytes"] unsignedLongLongValue] > [launch[@"bytes"] unsignedLongLongValue]);
        } else {
            assert([requested[@"bytes"] isEqual:launch[@"bytes"]]);
            NSDictionary *linked = inspect(program, @[required]);
            assert([linked[@"libraries"] count] == 2 && [linked[@"libraries"] containsObject:reporter]);
            assert([linked isEqual:inspect(program, @[reporter, required])]);
        }
    }
}

int main(int argc, const char *argv[]) {
    @autoreleasepool {
        assert(argc == 2);
        NSString *mode = @(argv[1]);
        if ([mode isEqual:@"fm-size"]) { testFM27Size(); return 0; }
        if ([mode isEqual:@"graph"]) { testGraph(); return 0; }
        NSFileManager *fm = NSFileManager.defaultManager;
        NSString *root = [fm.currentDirectoryPath stringByAppendingPathComponent:mode];
        NSString *alias = [root stringByAppendingString:@"-alias"];
        assert([fm createDirectoryAtPath:root withIntermediateDirectories:NO attributes:nil error:nil]);
        assert(!symlink(root.fileSystemRepresentation, alias.fileSystemRepresentation));
        char actual[PATH_MAX];
        assert(realpath(alias.fileSystemRepresentation, actual));
        if ([mode isEqual:@"standalone"]) {
            NSString *program = [@(actual) stringByAppendingPathComponent:@"Example"];
            NSString *outside = [fm.currentDirectoryPath stringByAppendingPathComponent:@"Extra"];
            NSString *hidden = [@(actual) stringByAppendingPathComponent:@".hidden"];
            NSString *wrapped = [@(actual) stringByAppendingPathComponent:@"Fake.app"];
            NSString *digest = writeImage(program, @"standalone");
            assert(!DeckMacSeal(hidden, alias, @{hidden:writeImage(hidden, @"hidden")}));
            assert(!DeckMacSeal(wrapped, alias, @{wrapped:writeImage(wrapped, @"fake")}));
            assert(!DeckMacSeal(program, alias, @{program:digest, outside:writeImage(outside, @"extra")}));
            assert(DeckMacSeal(program, alias, @{program:digest}));
            FILE *stream = fopen(program.fileSystemRepresentation, "rb");
            assert(stream && DeckMacCheckImage(program.fileSystemRepresentation, stream));
            assert(ftell(stream) == 0 && DeckMacImagesReady());
            fclose(stream);
            return 0;
        }
        BOOL reporter = [mode hasPrefix:@"reporter"];
        NSString *base = [@(actual) stringByAppendingPathComponent:
            reporter ? @"fm.app/Contents" : @"Demo.app/Contents"];
        NSString *main = [base stringByAppendingPathComponent:
            reporter ? @"MacOS/Football Manager 27 Demo" : @"MacOS/Game"];
        NSString *file = [base stringByAppendingPathComponent:@"Frameworks/Demo.dylib"];
        if (reporter) file = [base stringByAppendingPathComponent:
            @"PlugIns/BacktraceMacUnity.bundle/Contents/MacOS/BacktraceMacUnity"];
        NSString *info = [base stringByAppendingPathComponent:@"Info.plist"];
        for (NSString *path in @[main, file]) {
            assert([fm createDirectoryAtPath:path.stringByDeletingLastPathComponent
                 withIntermediateDirectories:YES attributes:nil error:nil]);
        }
        NSDictionary *images = @{main:writeImage(main, @"main"), file:writeImage(file, @"library"),
                                 info:writeImage(info, @"metadata")};
        if ([mode isEqual:@"link"]) {
            assert(!unlink(file.fileSystemRepresentation));
            assert(!symlink(main.fileSystemRepresentation, file.fileSystemRepresentation));
            assert(!DeckMacSeal(main, alias, images));
            return 0;
        }
        assert(DeckMacSeal(main, alias, images));
        FILE *program = fopen(main.fileSystemRepresentation, "rb");
        assert(program && DeckMacCheckImage(main.fileSystemRepresentation, program));
        assert(ftell(program) == 0);
        fclose(program);
        assert(!DeckMacImagesReady());
        if (reporter) {
            NSArray *other = @[@"game_plugin", @"libsteam_api.dylib", @"other/BacktraceMacUnity"];
            assert([DeckFM27Preloads(main, other) isEqual:other]);
            assert(!DeckMacImagesReady());
            BOOL changed = [mode isEqual:@"reporter-changed"];
            if (changed) writeImage(file, @"changed");
            NSArray *plan = DeckFM27Preloads(main, [other arrayByAddingObject:file]);
            assert(changed ? !plan : [plan isEqual:other]);
            assert(DeckMacImagesReady() == !changed);
            return 0;
        }
        if ([mode isEqual:@"changed"]) writeImage(file, @"changed");
        if ([mode isEqual:@"hardlink"]) {
            NSString *other = [root stringByAppendingPathComponent:@"another-name"];
            assert(!link(file.fileSystemRepresentation, other.fileSystemRepresentation));
        }
        if ([mode isEqual:@"parent"]) {
            NSString *frameworks = file.stringByDeletingLastPathComponent;
            NSString *outside = [root stringByAppendingPathComponent:@"unlisted"];
            assert([fm moveItemAtPath:frameworks toPath:outside error:nil]);
            assert(!symlink(outside.fileSystemRepresentation, frameworks.fileSystemRepresentation));
        }
        FILE *library = fopen(file.fileSystemRepresentation, "rb");
        if ([mode isEqual:@"replaced"]) writeImage(file, @"library");
        bool valid = [mode isEqual:@"valid"];
        assert(library && DeckMacCheckImage(file.fileSystemRepresentation, library) == valid);
        fclose(library);
        assert(DeckMacImagesReady() == valid);
    }
    return 0;
}
