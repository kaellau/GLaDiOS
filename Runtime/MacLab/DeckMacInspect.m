// SPDX-License-Identifier: GPL-3.0-only
// Read images with the very same parser and link resolver as NativeGuest.
// No guest binding, executable mapping, initializer or application entry here.
#import <Foundation/Foundation.h>
#import <CommonCrypto/CommonDigest.h>
#import <limits.h>
#import <stdlib.h>
#import <string.h>
#import <sys/stat.h>
#import "GuestLink.h"
#import "DeckOptionalDylib.h"

static const size_t limit = 512UL << 20;

static bool sameImage(const char *path, const struct stat *opened);

static bool fm27Program(NSString *program) {
    return [program hasSuffix:@"/fm.app/Contents/MacOS/Football Manager 27 Demo"] ||
           [program hasSuffix:@"/fm.app/Contents/MacOS/Football Manager 27"];
}

// Both inspection and launch must give GuestLink identical entry points.
// An explicit dependency still pulls the reporter into the graph normally.
static NSString *optionalReporter(NSString *program, NSArray *files) {
    if (!fm27Program(program)) return nil;
    NSString *contents = program.stringByDeletingLastPathComponent.stringByDeletingLastPathComponent;
    NSString *reporter = [contents stringByAppendingPathComponent:
        @"PlugIns/BacktraceMacUnity.bundle/Contents/MacOS/BacktraceMacUnity"];
    return [files containsObject:reporter] ? reporter : nil;
}

static bool validLibrary(NSString *file) {
    const char *path = file.fileSystemRepresentation;
    struct stat entry;
    GuestImage image = {0};
    char error[128];
    if (!path || lstat(path, &entry) || !sameImage(path, &entry) ||
        !gi_load_library(path, &image, error, sizeof error)) return false;
    gi_destroy(&image);
    return true;
}

// The pinned iOS 27 host predates the FM-specific Swift plug-in list.
// Inspection returns these files in the normal graph so that Swift still
// checks each one against the Steam manifest. At launch take only files
// from the verified graph, without rescanning the installation.
NSArray *DeckFM27DuoPlan(NSString *program, NSArray *requested, NSDictionary *hashes) {
    if (!fm27Program(program)) return requested;
    NSString *base = program.stringByDeletingLastPathComponent.stringByDeletingLastPathComponent;
    NSString *plugin = [base stringByAppendingPathComponent:@"PlugIns/game_plugin.bundle/Contents"];
    if (![requested containsObject:[plugin stringByAppendingPathComponent:@"MacOS/game_plugin"]] ||
        ![requested containsObject:[base stringByAppendingPathComponent:@"Frameworks/GameAssembly.dylib"]])
        return requested;
    NSString *frameworks = [plugin stringByAppendingPathComponent:@"Frameworks"];
    NSMutableArray *files = [requested mutableCopy];
    for (NSString *file in @[
        [base stringByAppendingPathComponent:@"PlugIns/GadsmeMacPlugin.bundle/Contents/MacOS/GadsmePlugin"],
        [frameworks stringByAppendingPathComponent:@"PlayFabMultiplayerFramework_macOS.framework/Versions/A/PlayFabMultiplayerFramework_macOS"],
        [frameworks stringByAppendingPathComponent:@"PlayFabPartyMac.framework/Versions/A/PlayFabPartyMac"],
        [frameworks stringByAppendingPathComponent:@"libEOSSDK-Mac-Shipping.dylib"],
        [frameworks stringByAppendingPathComponent:@"libsteam_api.dylib"]
    ]) {
        if ([files containsObject:file]) continue;
        if (hashes ? !hashes[file] : !validLibrary(file)) continue;
        [files addObject:file];
    }
    return [files sortedArrayUsingSelector:@selector(compare:)];
}

static bool usable(const GuestImage *image, const GuestLinkSet *set, const char *file) {
    if (image->tls_initializer_count) return false;
    for (size_t i = 0; i < image->dylib_count; i++) {
        const char *name = image->dylibs[i];
        if (gl_carried(set, image, file, name)) continue;
        if (DeckOptionalDylib(image, i)) continue;
        // No guessed substitute for a missing carried image or a desktop
        // package-manager installation. Platform libraries use the adapters.
        if (strncmp(name, "/System/Library/", 16) && strncmp(name, "/usr/lib/", 9)) return false;
        if (strstr(name, "/../") || strstr(name, "/./")) return false;
    }
    return true;
}

__attribute__((visibility("default")))
CFDictionaryRef DeckMacInspectLibraries(const char *path, CFArrayRef requested) {
    if (!path || *path != '/') return NULL;
    GuestImage main = {0};
    GuestLinkSet *set = calloc(1, sizeof *set);
    char reason[256];
    NSDictionary *result = nil;
    NSString *reporter = nil;
    NSMutableArray *libraries = [NSMutableArray array];
    if (!set || !gi_load(path, &main, reason, sizeof reason)) goto done;
    if (!gl_load(set, &main, path, reason, sizeof reason) || set->refused ||
        !usable(&main, set, path)) goto done;
    if (requested) {
        NSArray *additional = (__bridge NSArray *)requested;
        if (![additional isKindOfClass:NSArray.class] || additional.count > GL_MAX_LIBRARIES) goto done;
        NSString *program = [NSString stringWithUTF8String:set->executable];
        if ([NSBundle.mainBundle.infoDictionary[@"IDeckBuild"] isEqual:@"fm27duo"]) {
            for (id file in additional) if (![file isKindOfClass:NSString.class]) goto done;
            additional = DeckFM27DuoPlan(program, additional, nil);
            if (additional.count > GL_MAX_LIBRARIES) goto done;
        }
        reporter = optionalReporter(program, additional);
        const char *paths[GL_MAX_LIBRARIES];
        size_t count = 0;
        for (NSString *file in additional) {
            if (![file isKindOfClass:NSString.class] || !file.isAbsolutePath) goto done;
            if ([file isEqual:reporter]) continue;
            paths[count++] = file.fileSystemRepresentation;
        }
        if (count && (!gl_carry(set, NULL, paths, count, reason, sizeof reason) || set->refused)) goto done;
    }
    // Match NativeGuest's single slot. The main image starts at its Mach header.
    uint64_t end = main.header_address;
    for (size_t i = 0; i < main.segment_count; i++) {
        const GISegment *s = &main.segments[i];
        if (s->prot && s->address + s->size > end) end = s->address + s->size;
    }
    uint64_t bytes = end - main.header_address;
    for (size_t i = 0; i < set->count; i++) {
        GuestLibrary *lib = &set->libraries[i];
        if (!usable(&lib->image, set, lib->path)) goto done;
        NSString *file = [NSString stringWithUTF8String:lib->path];
        if (!file) goto done;
        [libraries addObject:file];
        uint64_t length = gi_extent(&lib->image, NULL);
        if (!length || length > UINT64_MAX - bytes) goto done;
        bytes += length;
    }
    // The stock launcher checks every request against the Steam manifest.
    // Keep a verification-only file in that list without charging its mapped
    // size to the exact byte count passed to DeckUseHostPool.
    if (reporter && ![libraries containsObject:reporter]) {
        if (libraries.count >= GL_MAX_LIBRARIES || !validLibrary(reporter)) goto done;
        [libraries addObject:reporter];
    }
    if (bytes) result = @{@"bytes": @(MIN(bytes, limit + 1)), @"libraries": libraries};
done:
    if (set) gl_destroy(set);
    free(set);
    gi_destroy(&main);
    return CFBridgingRetain(result);
}

__attribute__((visibility("default")))
CFDictionaryRef DeckMacInspect(const char *path) {
    return DeckMacInspectLibraries(path, NULL);
}

// Armed only between final acceptance and entry into the single guest.
// Recheck the actual open descriptor. A late link change, extra library,
// omitted dependency, modified file or plaintext replacement stops startup.
static NSDictionary<NSString *, NSString *> *digests;
static NSMutableSet<NSString *> *pending;
static bool refused;

static bool sameImage(const char *path, const struct stat *opened) {
    struct stat named;
    char resolved[PATH_MAX];
    return S_ISREG(opened->st_mode) && opened->st_nlink == 1 && realpath(path, resolved) &&
           !strcmp(path, resolved) && !lstat(path, &named) && S_ISREG(named.st_mode) &&
           named.st_dev == opened->st_dev && named.st_ino == opened->st_ino;
}

bool DeckMacDigestMatches(const char *path, FILE *stream, NSString *expected) {
    if (!path || !stream) return false;
    struct stat before, after;
    int fd = fileno(stream);
    if (!expected || fstat(fd, &before) || !sameImage(path, &before) ||
        before.st_size <= 0 || before.st_size > (2LL << 30)) return false;
    CC_SHA256_CTX ctx;
    CC_SHA256_Init(&ctx);
    uint8_t buffer[32768], digest[CC_SHA256_DIGEST_LENGTH];
    off_t remaining = before.st_size;
    while (remaining > 0) {
        size_t length = (size_t)MIN((off_t)sizeof buffer, remaining);
        if (fread(buffer, 1, length, stream) != length) return false;
        CC_SHA256_Update(&ctx, buffer, (CC_LONG)length);
        remaining -= length;
    }
    CC_SHA256_Final(digest, &ctx);
    if (fstat(fd, &after) || !sameImage(path, &after) || after.st_size != before.st_size ||
        after.st_mtimespec.tv_sec != before.st_mtimespec.tv_sec ||
        after.st_mtimespec.tv_nsec != before.st_mtimespec.tv_nsec || fseeko(stream, 0, SEEK_SET)) return false;
    NSMutableString *value = [NSMutableString string];
    for (size_t i = 0; i < sizeof digest; i++) [value appendFormat:@"%02x", digest[i]];
    return [expected isEqualToString:value];
}

bool DeckMacCheckImage(const char *path, FILE *stream) {
    if (!digests) return true;
    if (!path || !stream || !pending || refused) return false;
    refused = true;
    NSString *key = [NSString stringWithUTF8String:path];
    if (!key || !DeckMacDigestMatches(path, stream, digests[key])) return false;
    [pending removeObject:key];
    refused = false;
    return true;
}

// The stock launcher requires every requested Unity plug-in in its inspected
// graph. Verify the crash reporter against that same seal, but do not make
// its desktop exception handlers a prerequisite for entering the game.
// GuestLink still discovers and binds any actual Mach-O dependencies.
NSArray *DeckFM27Preloads(NSString *program, NSArray *files) {
    NSString *reporter = optionalReporter(program, files);
    if (!reporter) return files;
    const char *path = reporter.fileSystemRepresentation;
    FILE *stream = path && digests[reporter] ? fopen(path, "rb") : NULL;
    if (!stream) return nil;
    bool ok = DeckMacCheckImage(path, stream);
    fclose(stream);
    if (!ok) return nil;
    NSMutableArray *preloads = [files mutableCopy];
    [preloads removeObject:reporter];
    return preloads;
}

bool DeckMacSeal(NSString *executable, NSString *root, NSDictionary *hashes) {
    if (digests || !executable || ![hashes isKindOfClass:NSDictionary.class] ||
        hashes.count < 1 || hashes.count > GL_MAX_LIBRARIES + 2) return false;
    // The inspector and actual loader both use POSIX realpath. Foundation's
    // container alias is valid only at the root, never for an image beneath it.
    char physical[PATH_MAX];
    if (!root.isAbsolutePath || !realpath(root.fileSystemRepresentation, physical)) return false;
    NSString *directory = [NSString stringWithUTF8String:physical];
    if (!directory) return false;
    NSString *macOS = executable.stringByDeletingLastPathComponent;
    BOOL standalone = [macOS isEqual:directory];
    NSString *contents = standalone ? directory : macOS.stringByDeletingLastPathComponent;
    NSString *info = nil;
    if (!hashes[executable]) return false;
    if (standalone) {
        if (hashes.count > GL_MAX_LIBRARIES + 1 || [executable.lastPathComponent hasPrefix:@"."] ||
            [executable.pathExtension.lowercaseString isEqual:@"app"]) return false;
    } else {
        NSString *bundle = contents.stringByDeletingLastPathComponent;
        info = [contents stringByAppendingPathComponent:@"Info.plist"];
        if (![macOS.lastPathComponent isEqual:@"MacOS"] || ![contents.lastPathComponent isEqual:@"Contents"] ||
            ![bundle.pathExtension.lowercaseString isEqual:@"app"] ||
            ![bundle hasPrefix:[directory stringByAppendingString:@"/"]] || !hashes[info]) return false;
    }
    for (NSString *file in hashes) {
        if (![file isKindOfClass:NSString.class] || ![file hasPrefix:[contents stringByAppendingString:@"/"]] ||
            !realpath(file.fileSystemRepresentation, physical) || strcmp(physical, file.fileSystemRepresentation) ||
            ![hashes[file] isKindOfClass:NSString.class] || [hashes[file] length] != 64) return false;
    }
    digests = [hashes copy];
    pending = [NSMutableSet setWithArray:digests.allKeys];
    if (standalone) return true;
    FILE *stream = fopen(info.fileSystemRepresentation, "rb");
    if (!stream) return false;
    bool ok = DeckMacCheckImage(info.fileSystemRepresentation, stream);
    fclose(stream);
    return ok;
}

bool DeckMacImagesReady(void) {
    if (!digests) return true;
    if (refused || !pending || pending.count) return false;
    pending = nil;
    return true;
}
