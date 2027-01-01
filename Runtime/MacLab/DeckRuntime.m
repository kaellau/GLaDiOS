// SPDX-License-Identifier: GPL-3.0-only
// Device entry point. Only this image and the signed translation libraries
// live in Frameworks. Steam owns all files under the game directory.
#import <UIKit/UIKit.h>
#import <fcntl.h>
#import <dlfcn.h>
#import <sys/mman.h>
#import <sys/stat.h>
#import <unistd.h>
#import "HostDiagnostics.h"
#import "NativeCodeMemory.h"
#import "NativeGuest.h"
#import "GuestLink.h"
#import "DeckInput.h"
#import "DeckLaunchEvent.h"

#include "DeckModLog.inc"
#include "DeckFM27Data.h"
#include "DeckFM27Files.h"
#include "DeckFM27Match.h"
#include <execinfo.h>
#include <stdatomic.h>
#include <stdint.h>

static DeckFM27Data fmData;
static int fmReport = -1, fmHostLog = -1;

// The stock launcher can replace its own log. Keep a second, bounded
// per-launch record of fixed asset checks, without paths or guest text.
static int fmOpenLog(NSString *name, bool create) {
    NSString *docs = [NSHomeDirectory() stringByAppendingPathComponent:@"Documents"];
    const char *path = [docs stringByAppendingPathComponent:name].fileSystemRepresentation;
    if (!path) return -1;
    int fd = open(path, O_WRONLY | O_APPEND | O_NOFOLLOW | O_CLOEXEC | O_NONBLOCK |
                        (create ? O_CREAT : 0), 0600);
    struct stat st;
    if (fd < 0) return -1;
    if (fstat(fd, &st) || !S_ISREG(st.st_mode) || st.st_nlink != 1 || (create && st.st_size > 65536)) {
        close(fd);
        return -1;
    }
    return fd;
}

static void fmDataNote(const char *line) {
    int saved = errno;
    if (fmReport >= 0) (void)write(fmReport, line, strlen(line));
    if (fmHostLog >= 0) (void)write(fmHostLog, line, strlen(line));
    errno = saved;
}

bool DeckFM27Read(const char *path, char *found, size_t size) {
    if (!DeckFM27Lookup(&fmData, path, found, size)) return false;
    static atomic_bool reported;
    if (!atomic_exchange(&reported, true)) fmDataNote("[fm27] resolved simulation data fallback\n");
    return true;
}

// Report the first success and first miss for a few fixed file classes.
// Called only from the guest C API wrappers, not from the checks below.
void DeckFM27Observed(const char *path, bool success) {
    if (!fmData.resources[0] || !path || (!success && errno == EFAULT)) return;
    const char *leaf = strrchr(path, '/');
    leaf = leaf ? leaf + 1 : path;
    static const char *const names[] = {
        "special folders.xml", "constants.fmf", "skeletons", "skeleton.json",
        "pack.cat", "locomotion.amd", "simatch.fmf", "sianim", "game_simulation",
        "simatchshared.fmf", "match-assets_assets_all.bundle", "match-scene_assets_all.bundle",
        "match-crowd_assets_assets_data_match_crowd_fm27_runtime.bundle",
        "match-cutscenes_assets_all.bundle", "scenes_scenes_matchplayback.bundle",
        "gamemodules_assets_match.bundle", "shaders_assets_crowdcomputeshader.bundle",
        "shaders_assets_animskinnedarrayed.bundle", "balls3d_assets_all.bundle",
        "crowd.json", "shaders_assets_crowdpeopledirectinstanced.bundle",
        "shaders_assets_crowdpeopleindirectinstanced.bundle",
        "shaders_assets_crowdseatsdirectinstanced.bundle",
        "shaders_assets_crowdseatsindirectinstanced.bundle",
        "stadiumbuilder_assets_all.bundle", "art-stadiums-pitch_assets_all.bundle",
        "stadiums-seats_assets_all.bundle", "art-props-stadiums_assets_common.bundle",
        "art-environments-tiles_assets_stadiums.bundle", "shaders_assets_animskinnedhair.bundle"
    };
    _Static_assert(sizeof names / sizeof *names <= 32, "two bits per asset");
    static atomic_uint_fast64_t seen;
    int saved = errno;
    for (unsigned i = 0; i < sizeof names / sizeof *names; i++) {
        if (strcasecmp(leaf, names[i])) continue;
        uint_fast64_t bit = UINT64_C(1) << (2*i + success);
        if (!(atomic_fetch_or(&seen, bit) & bit)) {
            char line[180];
            snprintf(line, sizeof line, "[fm27] guest %s %s %s errno=%d availableMiB=%zu\n", names[i],
                     *path == '/' ? "absolute" : "relative", success ? "ok" : "miss",
                     success ? 0 : saved, nc_available_memory() >> 20);
            fmDataNote(line);
        }
        break;
    }
    errno = saved;
}

// Preserve the guest result and record only a few fixed, numeric events.
static void fmEvent(const char *event, int code) {
    if (!fmData.resources[0]) return;
    int saved = errno;
    char line[128];
    snprintf(line, sizeof line, "[fm27] %s code=%d availableMiB=%zu\n",
             event, code, nc_available_memory() >> 20);
    fmDataNote(line);
    errno = saved;
}

void DeckFM27MapFailure(int code) {
    static atomic_uint count;
    if (fmData.resources[0] && atomic_fetch_add(&count, 1) < 4) fmEvent("mmap", code);
}

// Only the two known alternate plug-in names can change a failed lookup.
// Report one open per mapped module, including an eventual alias hit.
bool DeckFM27Open(const GuestLinkSet *set, const char *path, size_t *index, bool found) {
    if (!fmData.resources[0]) return found;
    int saved = errno;
    bool alias = !found && DeckFM27Alias(set, path, index);
    if ((found || alias) && *index && *index <= set->count && *index <= 64) {
        static atomic_uint_fast64_t seen[2];
        uint_fast64_t bit = UINT64_C(1) << (*index - 1);
        if (!(atomic_fetch_or(&seen[alias], bit) & bit)) {
            const char *label = DeckFM27Module(set->libraries[*index - 1].path);
            if (label) {
                char line[120];
                snprintf(line, sizeof line, "[fm27] plugin %s %s\n", label, alias ? "alias" : "opened");
                fmDataNote(line);
            }
        }
    }
    errno = saved;
    return found || alias;
}

// This is the dialog's calling stack, not necessarily the original fault.
// Only report known guest module names and relative code offsets. Do not
// copy alert text, full paths, host addresses or register contents.
extern const GuestLinkSet *DeckFM27Images(void);
static void fmAlert(void) {
    static atomic_bool recorded;
    if (atomic_exchange(&recorded, true)) return;
    int saved = errno;
    fmEvent("application-alert-main-thread", NSThread.isMainThread);
    const GuestLinkSet *set = DeckFM27Images();
    void *frames[48];
    int count = backtrace(frames, 48);
    unsigned logged = 0;
    for (int i = 0; i < count && logged < 16; ++i) {
        uintptr_t address = (uintptr_t)frames[i];
        const GuestLibrary *lib = gl_library_at(set, address);
        const char *module = lib ? DeckFM27Module(lib->path) : NULL;
        if (!module) continue;
        uintptr_t base = lib->image.header_address + lib->slide;
        if (address < base || address - base > UINT32_MAX) continue;
        char line[128];
        snprintf(line, sizeof line, "[fm27] alert caller %u %s +0x%x\n",
                 logged++, module, (unsigned)(address - base));
        fmDataNote(line);
    }
    if (!logged) fmDataNote("[fm27] alert caller unavailable\n");
    errno = saved;
}

// Request CPU skinning for animated meshes. Keep the Unity player log local
// and separate from the fixed labels in the host's diagnostic stream.
static void fmPlayerOptions(void) {
    char path[PATH_MAX];
    NSString *pattern = [NSHomeDirectory() stringByAppendingPathComponent:@"Documents/FM27-Player-XXXXXX.log"];
    int fd = [pattern getFileSystemRepresentation:path maxLength:sizeof path] ? mkstemps(path, 4) : -1;
    if (fd >= 0) close(fd);
    NSString *flag = [NSHomeDirectory() stringByAppendingPathComponent:@"Documents/FM27 Threaded"];
    struct stat st;
    bool threaded = !lstat(flag.fileSystemRepresentation, &st) && S_ISDIR(st.st_mode);
    const char *args[FM27_MAX_ARGS];
    size_t count = DeckFM27Options(args, threaded, fd >= 0 ? path : NULL);
    ng_set_arguments(args, count);
    fmDataNote(threaded ? "[fm27] renderer=default requested\n" : "[fm27] renderer=direct requested\n");
    if (fd < 0) fmDataNote("[fm27] player log unavailable\n");
    [NSNotificationCenter.defaultCenter addObserverForName:@"DeckGuestApplicationError"
        object:nil queue:nil usingBlock:^(NSNotification *note) { (void)note; fmAlert(); }];
}

static int fmReadable(const char *path) {
    int fd = open(path, O_RDONLY | O_NONBLOCK | O_CLOEXEC);
    if (fd < 0) return 0;
    struct stat st;
    char byte;
    int ok = !fstat(fd, &st) && S_ISREG(st.st_mode) && read(fd, &byte, 1) == 1;
    close(fd);
    return ok;
}

static void prepareFMData(NSString *root, NSDictionary *hashes, uint32_t appID) {
    fmHostLog = fmOpenLog(@"bcd-log.txt", false);
    fmReport = fmOpenLog(@"fm27-data.txt", true);
    fmDataNote("[fm27] resource setup v20\n");
    DeckFM27Data candidate;
    char plugin[PATH_MAX];
    if (!DeckFM27DataRoot(&candidate, root.fileSystemRepresentation) ||
        !DeckFM27PluginPath(&candidate, plugin)) {
        fmDataNote("[fm27] simulation resources unavailable\n");
        return;
    }
    NSString *key = [NSString stringWithUTF8String:plugin];
    if (!key || !hashes[key]) {
        fmDataNote("[fm27] simulation image absent from verified files\n");
        return;
    }
    fmData = candidate;
    NSString *roots = [NSBundle.mainBundle pathForResource:@"CompatibilityRootCertificates" ofType:@"plist"];
    fmDataNote(roots ? "[fm27-tls] root resource present\n" : "[fm27-tls] root resource missing\n");
    // One guest per process. Record only the result of the actual guest
    // query, without making a test connection or changing trust settings.
    [NSNotificationCenter.defaultCenter addObserverForName:@"DeckFM27NativeRoots" object:nil queue:nil
        usingBlock:^(NSNotification *note) {
            if (![note.object isKindOfClass:NSNumber.class]) return;
            char line[96];
            snprintf(line, sizeof line, "[fm27-tls] system roots requested, iOS accepted=%u\n",
                     [note.object unsignedIntValue]);
            fmDataNote(line);
        }];
    DeckFM27Files(NSHomeDirectory(), appID, fmDataNote);
    fmPlayerOptions();
    char dir[PATH_MAX];
    BOOL view = DeckFM27WorkingDirectory(&fmData, NSTemporaryDirectory().fileSystemRepresentation, dir)
                && !chdir(dir);
    BOOL active = view || !chdir(fmData.resources);
    char summary[240];
    snprintf(summary, sizeof summary,
             "[fm27] canonicalized=%d view=%d active=%d folders=%d simulation=%d skeletons=%d male=%d female=%d pack=%d locomotion=%d\n",
             strcmp(root.fileSystemRepresentation, fmData.root) != 0, view, active,
             fmReadable("special folders.xml"), fmReadable("data/game_simulation/constants.fmf"),
             fmReadable("data/sianim/animation/skeletons/config.xml"),
             fmReadable("data/sianim/skeletons/male/skeleton.json"),
             fmReadable("data/sianim/skeletons/female/skeleton.json"),
             fmReadable("animations/pack.cat"), fmReadable("data/sianim/animations/locomotion.amd"));
    fmDataNote(summary);
}

static NativeCodeMemory pool;
static BOOL entered;

// A desktop player can open a window and then call exit() before control
// returns to Swift. The loader owns process termination and the exit code.
static void observeExit(int code, void *context) {
    (void)context;
    fmEvent("exit", code);
    if (code) DeckObserveService(DeckServiceExit, code);
}

// One launch on the main thread. No guest path, user-provided log text,
// arguments, framework path or credentials cross the diagnostic boundary.
static char missingImport[97];
static bool fm27;
static char linkProgress[80];
extern NSArray *DeckFM27Preloads(NSString *, NSArray *);
extern NSArray *DeckFM27DuoPlan(NSString *, NSArray *, NSDictionary *);

// A generic status 9 could mean a fixup, TLS, page mapping or unwinding.
// Only fixed labels may appear on the launch screen.
void DeckLinkProgress(const char *phase, const char *file) {
    if (!fm27) return;
    const char *module = DeckFM27Module(file);
    if (module) {
        snprintf(linkProgress, sizeof linkProgress, "%s / %s", phase, module);
        return;
    }
    snprintf(linkProgress, sizeof linkProgress, "%s", phase);
}

// Do not expose the raw error, which can include arbitrary guest symbols.
void DeckLibraryFailure(const char *error, const char *file) {
    if (!fm27) return;
    const char *phase = "fixups";
    if (strstr(error, "unresolved import ") == error) {
        phase = "import";
        if (strstr(error, "unresolved import _$s") == error) phase = "Swift import";
        else if (strstr(error, "unresolved import __Z") == error) phase = "C++ import";
    } else if (strstr(error, "chained")) phase = "chained fixups";
    else if (strstr(error, "stream 0 at byte") || strstr(error, "rebase count")) phase = "rebase";
    else if (strstr(error, "stream 1 at byte")) phase = "lazy bind";
    else if (strstr(error, "stream 3 at byte")) phase = "weak bind";
    else if (strstr(error, "bind")) phase = "bind";
    DeckLinkProgress(phase, file);
}

void DeckMacMissingImport(const char *name) {
    if (!name || missingImport[0]) return;
    if (!strncmp(name, "OBJC_CLASS_$_", 13)) name += 13;
    if (!strncmp(name, "OBJC_METACLASS_$_", 17)) name += 17;
    size_t length = strnlen(name, sizeof missingImport);
    if (!length || length >= sizeof missingImport ||
        strspn(name, "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_") != length) return;
    const char *const families[] = {"NS","CF","CG","CGL","gl","CV","CA","Sec","AX","IO","AV","MTL","CM","FF","Audio","kCG","kSec","kTIS","kCA"};
    for (size_t i = 0; i < sizeof families / sizeof *families; i++) {
        if (strncmp(name, families[i], strlen(families[i]))) continue;
        memcpy(missingImport, name, length + 1);
        return;
    }
}

__attribute__((visibility("default")))
const char *DeckMacImportIssue(void) { return missingImport[0] ? missingImport : NULL; }

// Read only the class and method from standard Objective-C selector
// failures. Never surface arbitrary exception text or object descriptions.
static void failedSelector(NSException *exception) {
    if (![exception.name isEqual:NSInvalidArgumentException]) return;
    const char *text = exception.reason.UTF8String;
    if (!text || (*text != '-' && *text != '+') || text[1] != '[') return;
    const char *end = strstr(text + 2, "]: unrecognized selector sent to ");
    if (!end || (size_t)(end - text) >= sizeof missingImport - 1) return;
    const char *name = text + 2;
    const char *space = strchr(name, ' ');
    const char *chars = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_";
    if (!space || space <= name || space + 1 >= end || strspn(name, chars) != (size_t)(space - name) ||
        strspn(space + 1, "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_:") != (size_t)(end - space - 1)) return;
    if (strncmp(name, "NS", 2) && strncmp(name, "AK", 2) && strncmp(name, "CA", 2) &&
        strncmp(name, "MTL", 3) && strncmp(name, "UI", 2) && strncmp(name, "AV", 2) &&
        strncmp(name, "AGX", 3) && strncmp(name, "IOAccel", 7)) return;
    snprintf(missingImport, sizeof missingImport, "%.*s", (int)(end + 1 - text), text);
}

static BOOL hades;

void DeckMacRuntimeIssue(int32_t kind, int32_t code) {
    if (!NSThread.isMainThread) return;
    Class<DeckSessionBridge> host = (Class)NSClassFromString(@"DeckMacSession");
    if ([host respondsToSelector:@selector(runtimeIssue:code:)]) [host runtimeIssue:kind code:code];
}
// Some desktop players run their own teardown while an exception is
// unwinding. The teardown can fail before the outer catch gets a chance
// to report the original error. Observe only the exception category and
// validated system selector. Never forward the original message or path.
static bool observingStartup;
void DeckMacObserveException(NSException *error) {
    if (!NSThread.isMainThread || !observingStartup) return;
    static unsigned seen;
    if (seen++ >= 12) return;
    int saved = errno;
    char prior[sizeof missingImport];
    memcpy(prior, missingImport, sizeof prior);
    missingImport[0] = 0;
    failedSelector(error);
    int32_t category = [error.name isEqual:NSInvalidArgumentException] ? 1 :
        [error.name isEqual:NSRangeException] ? 2 :
        [error.name isEqual:NSInternalInconsistencyException] ? 3 :
        [error.name isEqual:NSUndefinedKeyException] ? 4 : 0;
    fmEvent("exception", category);
    DeckMacRuntimeIssue(7, category);
    memcpy(missingImport, prior, sizeof prior);
    errno = saved;
}

extern bool DeckMacSeal(NSString *, NSString *, NSDictionary *);
extern bool DeckMacImagesReady(void);
#if GLADIOS_MAC_STEAM_USB
extern bool DeckUSBBegin(uint32_t app, NSDictionary *verified);
extern void DeckUSBFinish(void);
#endif
extern int DeckMonoConfigure(NSString *, NSDictionary *, NSDictionary *);
extern int DeckCLRConfigure(NSString *program, NSDictionary *hashes, NSDictionary *managed);

bool DeckIsHades(void) {
    return hades;
}

// The host owns the JIT pool for the process lifetime. Use only its checked,
// contiguous prefix. Never ask the loader to allocate, attach or detach.
bool DeckUseHostPool(NativeCodeMemory *memory, size_t bytes) {
    if (!bytes || bytes != pool.size || !pool.published || !DeckMacImagesReady()) return false;
    *memory = pool;
    pool = (NativeCodeMemory){0};
    return true;
}

static BOOL archiveNames(NSString *root) {
    NSString *source = [root stringByAppendingPathComponent:@"archive/Mac"];
    NSString *alias = [root stringByAppendingPathComponent:@"archive/mac"];
    if (![source.stringByResolvingSymlinksInPath isEqual:source]) return NO;
    struct stat a, b;
    if (stat(source.fileSystemRepresentation, &a) || !S_ISDIR(a.st_mode)) return NO;
    if (stat(alias.fileSystemRepresentation, &b) && errno == ENOENT) {
        if (symlink("Mac", alias.fileSystemRepresentation)) return NO;
    }
    return !stat(alias.fileSystemRepresentation, &b) && a.st_dev == b.st_dev && a.st_ino == b.st_ino;
}

// Unity 2020 obtains Metal through the runtime's global symbol table.
// It can receive the native device before any directly linked client has
// initialized the signed Metal adapter. Let the adapter see the default
// device once before entering Unity, including the older dynamic path.
// The handle must live as long as its device methods.
static void prepareUnityMetal(NSString *frameworks, NSDictionary *verified) {
    for (NSString *path in verified) {
        if (![path hasSuffix:@"/Frameworks/UnityPlayer.dylib"]) continue;
        NSString *image = [frameworks stringByAppendingPathComponent:@"akMetal.dylib"];
        static void *adapter;
        adapter = dlopen(image.fileSystemRepresentation, RTLD_NOW | RTLD_LOCAL | RTLD_FIRST);
        typedef id (*DeviceFactory)(void) __attribute__((ns_returns_retained));
        DeviceFactory create = adapter ? (DeviceFactory)dlsym(adapter, "MTLCreateSystemDefaultDevice") : NULL;
        id device = create ? create() : nil;
        if (![device respondsToSelector:NSSelectorFromString(@"isLowPower")])
            DeckMacRuntimeIssue(8, !adapter ? 1 : !create ? 2 : !device ? 3 : 4);
        break;
    }
}

static int start(uint32_t appID, const char *directory, void *rx, void *rw, size_t length,
                 const char *display, int compact, NSString *program, NSDictionary *hashes, NSArray *supplemental, NSDictionary *managed) {
    if (entered || !NSThread.isMainThread || !directory || !display) return 1;
    const char *identifier;
    NSString *relative;
    // Select a dedicated adapter only for its verified build. A different
    // public build can use the same generic Steam path as any other game.
    if (program) {
        if (!appID || !hashes) return 1;
        identifier = "steam-macos";
        relative = nil;
    } else switch (appID) {
        case 1091500:
            identifier = "cyberpunk-2077";
            relative = @"Cyberpunk2077.app/Contents/MacOS/Cyberpunk2077";
            break;
        case 1086940:
            identifier = "baldurs-gate-3";
            relative = @"Baldur's Gate 3.app/Contents/MacOS/Baldur's Gate 3";
            break;
        case 1145350:
            identifier = "hades-ii";
            relative = @"Hades II.app/Contents/MacOS/Hades II";
            break;
        default: return 1;
    }
    if (!rx || !rw || rx == rw || !length || length > NC_MAX_ARENA ||
        !hd_is_executable(rx) || (hd_protection(rx) & PROT_WRITE) ||
        !(hd_protection(rw) & PROT_WRITE) || (hd_protection(rw) & PROT_EXEC) ||
        hd_debugger_attached()) return 2;
    entered = YES;
    fm27 = program && (appID == 4530370 || appID == 4530410);
    BOOL originalHost = fm27 && [NSBundle.mainBundle.infoDictionary[@"IDeckBuild"] isEqual:@"fm27duo"];
    hades = !program && appID == 1145350;
    NSString *root = [NSString stringWithUTF8String:directory];
    NSString *path = program ?: [root stringByAppendingPathComponent:relative];
    if (!root.isAbsolutePath) return 3;
    if (program) {
        if (![supplemental isKindOfClass:NSArray.class] || supplemental.count > GL_MAX_LIBRARIES ||
            !DeckMacSeal(program, root, hashes)) return 7;
        if (managed && ![managed isKindOfClass:NSDictionary.class]) return 7;
        NSString *scripts = [program.stringByDeletingLastPathComponent.stringByDeletingLastPathComponent
            stringByAppendingPathComponent:@"Resources/Data/Managed/mscorlib.dll"];
        if (managed[scripts]) {
            int failure = DeckMonoConfigure(program, hashes, managed);
            if (failure) return failure;
        } else if (managed) {
            int failure = DeckCLRConfigure(program, hashes, managed);
            if (failure) return failure;
        }
        // Reconstruct the inspected request before filtering optional preloads.
        // GuestLink discovers dependencies itself, including transitive ones.
        if (originalHost) {
            for (id file in supplemental) if (![file isKindOfClass:NSString.class]) return 7;
            supplemental = DeckFM27DuoPlan(program, supplemental, hashes);
            if (supplemental.count > GL_MAX_LIBRARIES) return 7;
        }
        if (fm27) {
            supplemental = DeckFM27Preloads(program, supplemental);
            if (!supplemental) return 7;
        }
        const char *paths[GL_MAX_LIBRARIES];
        size_t count = 0;
        for (NSString *file in supplemental) {
            if (![file isKindOfClass:NSString.class] || !hashes[file] || [file isEqual:program] ||
                [file.lastPathComponent isEqual:@"Info.plist"]) return 7;
            paths[count++] = file.fileSystemRepresentation;
        }
        ng_set_libraries(NULL, paths, count);
        DeckConfigureModLog(appID, program, hashes, NSHomeDirectory());
    } else if (![path.stringByResolvingSymlinksInPath isEqual:path] ||
               (appID == 1091500 && !archiveNames(root))) return 3;
    NSString *frameworks = NSBundle.mainBundle.privateFrameworksPath;
    NSString *map = [NSBundle.mainBundle.resourcePath stringByAppendingPathComponent:@"MacRuntime/libraries.json"];
    Class<DeckSessionBridge> bridge = (Class)NSClassFromString(@"DeckMacSession");
    if (!frameworks || !map || !bridge) return 4;
    // Guest diagnostics can include personal paths and command-line arguments.
    // The app reports only the stage and the error code.
    FILE *sink = fopen("/dev/null", "w");
    int previous = open(".", O_RDONLY | O_DIRECTORY);
    if (!sink || previous < 0 || chdir(root.fileSystemRepresentation) != 0) {
        if (previous >= 0) close(previous);
        if (sink) fclose(sink);
        return 3;
    }
    if (fm27) prepareFMData(root, hashes, appID);
    pool = (NativeCodeMemory){.executable = rx, .writable = rw, .size = length, .published = true};
    ng_set_profile_identifier(identifier);
    setenv("IDECK_MAC_DISPLAY", fm27 ? FM27_DISPLAY : display, 1);
    if (fm27 && fmData.resources[0]) {
        setenv("GLADIOS_FM27_RESUME", "1", 1);
        NSString *classic = [NSHomeDirectory() stringByAppendingPathComponent:@"Documents/FM27 Classic Scroll"];
        if (![NSFileManager.defaultManager fileExistsAtPath:classic]) {
            setenv("GLADIOS_FM27_SCROLL", "1", 1);
            fmDataNote("[fm27] direct touch momentum enabled\n");
        }
        fmDataNote("[fm27] fixed display " FM27_DISPLAY " scene resume enabled\n");
    }
    setenv("TOLKARA_BACKING_SCALE", "1", 1);
    setenv("TOLKARA_ADAPTERS", DeckMacAdapters(bridge, appID), 1);
    setenv("TOLKARA_LOCAL_SHADERS_ONLY", "1", 1);
    // CoreAudio and the translated AudioUnit must agree on the device
    // selected by AVAudioSession. The mobile process has no desktop HAL.
    if (program) setenv("TOLKARA_SESSION_AUDIO_ONLY", "1", 1);
    if (!program && appID == 1086940) {
        if (compact) setenv("TOLKARA_GPU_MEMORY_MB", "1024", 1);
        // Same temporary argument domain as the macOS game's -NoLauncher
        // preference. Do not write to persistent game settings or consent.
        NSUserDefaults *defaults = NSUserDefaults.standardUserDefaults;
        NSMutableDictionary *args = [[defaults volatileDomainForName:NSArgumentDomain] mutableCopy];
        args[@"NoLauncher"] = @YES;
        [defaults setVolatileDomain:args forName:NSArgumentDomain];
    }
    bool ok = false;
    observingStartup = program != nil;
    @try {
        if (program) {
            ng_set_exit_observer(observeExit, NULL);
            prepareUnityMetal(frameworks, hashes);
        }
#if GLADIOS_MAC_STEAM_USB
        if (program && !DeckUSBBegin(appID, hashes)) return 12;
#endif
        ok = ng_initialize(path.fileSystemRepresentation, frameworks.fileSystemRepresentation,
                           map.fileSystemRepresentation, sink, true);
    } @catch (NSException *exception) {
        if (!program || ![exception.name isEqual:NSInvalidArgumentException]) @throw;
        failedSelector(exception);
        return 11;
    } @finally {
        observingStartup = false;
#if GLADIOS_MAC_STEAM_USB
        if (program) DeckUSBFinish();
#endif
        // Hooks and worker threads can outlive main. Retain the sink, but
        // always return to the host directory, including on an exception.
        fchdir(previous);
        close(previous);
    }
    int code;
    if (ng_main_returned(&code)) {
        if (program) observeExit(code, NULL);
        return code == 0 ? 0 : 6;
    }
    if (!ok && program) {
        if (missingImport[0]) return 8;
        const char *phase = ng_startup_step().step;
        if (phase && !strcmp(phase, "linking the app with system libraries")) {
            if (fm27 && linkProgress[0]) {
                strcpy(missingImport, linkProgress);
                // v0.5.0 only displays the library label for status 8.
                if (originalHost) return 8;
            }
            return 9;
        }
        if (phase && !strcmp(phase, "using GLaDiOS execution memory")) return 10;
    }
    return ok ? 0 : 5;
}

__attribute__((visibility("default")))
int DeckMacRun(uint32_t appID, const char *directory, void *rx, void *rw, size_t length,
               const char *display, int compact) {
    return start(appID, directory, rx, rw, length, display, compact, nil, nil, nil, nil);
}

__attribute__((visibility("default")))
int DeckMacRunProduct(uint32_t appID, const char *directory, void *rx, void *rw, size_t length,
                   const char *display, const char *executable, CFDictionaryRef hashes, CFArrayRef supplemental, CFDictionaryRef managed) {
    if (!executable || !hashes) return 1;
    NSString *path = [NSString stringWithUTF8String:executable];
    return path ? start(appID, directory, rx, rw, length, display, 0, path, (__bridge NSDictionary *)hashes,
                        (__bridge NSArray *)supplemental,
                        (__bridge NSDictionary *)managed) : 1;
}

__attribute__((visibility("default")))
int DeckMacRunPlan(uint32_t appID, const char *directory, void *rx, void *rw, size_t length,
                   const char *display, const char *executable, CFDictionaryRef hashes, CFArrayRef supplemental) {
    return DeckMacRunProduct(appID, directory, rx, rw, length, display, executable, hashes, supplemental, NULL);
}

// Preserve the ABI used by earlier hosts for a strictly linked graph.
__attribute__((visibility("default")))
int DeckMacRunTrial(uint32_t appID, const char *directory, void *rx, void *rw, size_t length,
                    const char *display, const char *executable, CFDictionaryRef hashes) {
    return DeckMacRunPlan(appID, directory, rx, rw, length, display, executable, hashes, (__bridge CFArrayRef)@[]);
}
