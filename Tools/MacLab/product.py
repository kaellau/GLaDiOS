"""Build the signed-in-package Mac runtime. No installed games or lab products."""
from __future__ import annotations

import argparse
import concurrent.futures
import os
import plistlib
import sys
from pathlib import Path
import shutil
import subprocess

from game import ROOT, sha256
from package_files import ADAPTERS, ENGINE, RESOURCES, ROOTS, validate, CLR_PACKAGE, unpack_clr
import prepare
import mono_build

prepare.SOURCES.update(mono_build.SOURCES)

LAB = ROOT / "Runtime/MacLab"


def resolve(cache: Path, offline: bool) -> None:
    for name, (_, digest) in prepare.SOURCES.items():
        path = cache / name
        if path.is_symlink() or offline and (not path.is_file() or sha256(path) != digest):
            raise ValueError(f"缺少可信的 Mac 运行环境构建依赖 {name}")
        prepare.fetch(cache, name)


def package_roots(source: Path, out: Path) -> None:
    # Only the public candidates in the digest-verified Tolkara archive.
    # The iOS adapter independently evaluates each one before use.
    pem = source / "translation/Security/PublicRoots/cacert.pem"
    if sha256(pem) != "427c064216761a1e72a8b30f0d954d08cb6e4435a82091fb865afd20c8497285":
        raise ValueError("Unexpected public certificate input")
    dest = out / ROOTS
    if dest.exists() or dest.is_symlink():
        raise FileExistsError(dest)
    subprocess.run([sys.executable, "-B", source / "tools/package_public_roots.py", pem, dest], check=True)
    certs = plistlib.loads(dest.read_bytes())
    if not isinstance(certs, list) or len(certs) != 118 or len(set(certs)) != 118:
        raise ValueError("Unexpected public certificate count")


def configure(source: Path) -> None:
    """Only the host's existing JIT session may supply execution memory."""
    prepare.configure_bg3(source)
    runtime = source / "runtime"
    change = prepare.change
    memory = runtime / "NativeCodeMemory.c"
    # No second address-space reservation when the library is opened.
    change(memory, "__attribute__((constructor)) static void reserve_low_arena(void)",
           "static void reserve_low_arena(void)")
    guest = runtime / "NativeGuest.m"
    # Validate the file descriptor that the loader actually consumes. The
    # signed profiles still use their original host-side fingerprints.
    change(runtime / "GuestImage.c", '    GuestImage staged = {0};', '''    extern bool DeckMacCheckImage(const char *, FILE *);
    if (!DeckMacCheckImage(path, f)) {
        fclose(f);
        return fail(error, error_size, "Steam image changed");
    }
    GuestImage staged = {0};''')
    change(guest, '    void *handle=dlopen(path,mode);', '''    if ([native_profile_identifier isEqualToString:@"steam-macos"] &&
        ((strncmp(path,"/System/Library/",16) && strncmp(path,"/usr/lib/",9)) ||
         strstr(path,"/../") || strstr(path,"/./")))
        return refuse_dlopen(shown,"not a verified Steam image or system library");
    void *handle=dlopen(path,mode);''')
    code = guest.read_text()
    start = code.index("    // An arena an enabler provided earlier:")
    end = code.index("    if (!arena_ready) {", start)
    change(guest, code[start:end], """    extern bool DeckUseHostPool(NativeCodeMemory *, size_t);
    if (local || external || signed_backend || jit_probe || pool_size) goto done;
    startup_begin("using GLaDiOS execution memory",0);
    arena_ready=DeckUseHostPool(&guest.arena,total);
""")
    # iOS exports aborting implementations for some desktop shell calls.
    # A phone has no shell or external desktop client to launch. Keep these
    # decisions local to the guest, including the system(NULL) probe.
    start = code.index("static int guest_system(const char *command) {")
    end = code.index("// The runtime spawning its own executable", start)
    change(guest, code[start:end], """static int guest_system(const char *command) {
    if (!command) return 0;
    errno = ENOSYS;
    return -1;
}
static FILE *guest_popen(const char *command, const char *mode) {
    errno = ENOSYS;
    return NULL;
}
""")
    change(guest, "int result=posix_spawn(pid,path,actions,attributes,argv,envp);",
           "int result=ENOSYS;")
    change(guest, "static void *hook(const char *name) {", """#include "DeckImageList.inc"
#include "DeckComputerName.h"
static void *hook(const char *name) {
    if ([native_profile_identifier isEqualToString:@"steam-macos"]) {
        if (!strcmp(name,"SCDynamicStoreCopyComputerName")) return (void *)DeckCopyComputerName;
        if (!strcmp(name,"_dyld_image_count")) return (void *)DeckImageCount;
        if (!strcmp(name,"_dyld_get_image_header")) return (void *)DeckImageHeader;
        if (!strcmp(name,"_dyld_get_image_name")) return (void *)DeckImageName;
        if (!strcmp(name,"_dyld_get_image_vmaddr_slide")) return (void *)DeckImageSlide;
    }
    if (DeckIsHades()) {
        void *binding = DeckHadesImport(name);
        if (binding) return binding;
    }""")
    # Scope name fallbacks to a verified FM27 session. Preserve handle
    # construction and RTLD_FIRST in the upstream loader.
    opened = "    if (gl_placed(set,caller?&caller->image:&guest.image,caller?caller->path:guest.path,path,&index)) {"
    change(guest, opened, """    bool found = gl_placed(set,caller?&caller->image:&guest.image,caller?caller->path:guest.path,path,&index);
    extern bool DeckFM27Open(const GuestLinkSet *, const char *, size_t *, bool);
    if (DeckFM27Open(set, path, &index, found)) {""")
    change(guest, '#include "DeckImageList.inc"', """#include "DeckImageList.inc"
const GuestLinkSet *DeckFM27Images(void) { return &carried; }""")
    # Keep the original syscall first. A differently cased name is a
    # compatibility fallback for reads, never a second write target.
    for lookup in ("case_variant(path,found,sizeof found)", "case_variant_at(directory,path,found,sizeof found)"):
        change(guest, "    if (fd<0 && !(flags&O_CREAT) && " + lookup,
               """    const int readOptions = O_CLOEXEC | O_DIRECTORY | O_NOCTTY | O_NOFOLLOW | O_NOFOLLOW_ANY | O_NONBLOCK;
    if (fd<0 && (flags & ~readOptions) == O_RDONLY && """ + lookup)
    change(guest, """    bool creates=mode && (strchr(mode,'w') || strchr(mode,'a'));
    if (!file && !creates && case_variant(""",
           """    if (!file && (!strcmp(mode,"r") || !strcmp(mode,"rb") || !strcmp(mode,"re") ||
                  !strcmp(mode,"rbe") || !strcmp(mode,"reb")) && case_variant(""")
    change(guest, "    if (result && case_variant(path,found,sizeof found) && !(result=access(found,mode)))",
           "    if (result && (mode==F_OK || mode==R_OK) && case_variant(path,found,sizeof found) && !(result=access(found,mode)))")
    # Use the same ENOENT/ENOTDIR retry sites as desktop case folding.
    # No creation, write, permission failure or original success is redirected.
    change(guest, '#include "GuestPaths.h"', '#include "GuestPaths.h"\n'
           'extern bool DeckFM27Read(const char *, char *, size_t);')
    for event, args, result in (("failure", "", "false"), ("success", ", long long size", "true")):
        start = f"static void trace_{event}(const char *call, const char *path{args}) {{"
        change(guest, start, start + "\n    extern void DeckFM27Observed(const char *, bool);"
               f"\n    DeckFM27Observed(path, {result});")
    # The original open wrappers log successes only with full tracing.
    for api in ("open", "openat"):
        miss = f'    if (fd<0) trace_failure("{api}",path);'
        change(guest, miss, """    if (fd>=0 && !trace_guest && !(flags&O_CREAT)) {
        extern void DeckFM27Observed(const char *, bool);
        DeckFM27Observed(path, true);
    }
""" + miss)
    for arg in ("path", "joined"):
        lookup = f"gp_case_insensitive(NULL,{arg},found,size)"
        change(guest, lookup, f"(DeckFM27Read({arg},found,size) || {lookup})")
    # Missing optional private libraries must not be mapped to the system
    # by their last component. Libraries present in the graph still use
    # the normal loader and the verified-file checks above.
    change(guest, '#include "GuestLink.h"', '#include "GuestLink.h"\n#include "DeckOptionalDylib.h"')
    carried = "        if (gl_carried(set,image,image_path,image->dylibs[i])) continue;"
    change(guest, carried, carried + """
        if ([native_profile_identifier isEqualToString:@"steam-macos"] && DeckOptionalDylib(image, i)) {
            handles[i] = ABSENT_LIBRARY;
            continue;
        }""")
    binder = "    const GuestBinder *binder = context;"
    change(guest, binder, binder + """
    if (binder && DeckAbsentDylib(binder->image, binder->host, ABSENT_LIBRARY, ordinal) &&
        [native_profile_identifier isEqualToString:@"steam-macos"]) {
        *value = 0;
        return weak;
    }""")
    # libobjc can export this legacy data symbol at absolute zero. Only
    # accept a null result if the named library's own lookup succeeded.
    lookup = '    if (!pointer && host && !absent) pointer=dlsym(host,name);'
    change(guest, lookup, """    if (!pointer && host && !absent) {
        const char *library = binder->image->dylibs[ordinal-1];
        bool vtable = !weak && !lazy && !strcmp(symbol, "__objc_empty_vtable") &&
            library && !strcmp(library, "/usr/lib/libobjc.A.dylib") &&
            [native_profile_identifier isEqualToString:@"steam-macos"];
        if (vtable) (void)dlerror();
        pointer=dlsym(host,name);
        if (vtable && !pointer && !dlerror()) { *value=0; return true; }
    }""")
    # Avoid sending an allocation made by a guest engine's weak override
    # to the host libc++ allocator. Only affect a generic launch and keep
    # the original lookup when the client has no linked system provider.
    resolve = 'static bool resolve(const char *symbol, int ordinal, bool weak, bool lazy, uint64_t *value, void *context) {'
    change(guest, resolve, '#include "DeckCppOperators.inc"\n#include "DeckSteamStatus.inc"\n#include "DeckMonoImports.inc"\n' + resolve)
    change(guest, '''    if (!pointer && binder && gl_lookup(binder->set,binder->image,binder->path,ordinal,symbol,&own_value,NULL)) {
        *value=own_value; return true;''', '''    const char *provider = NULL;
    if (!pointer && binder && gl_lookup(binder->set,binder->image,binder->path,ordinal,symbol,&own_value,&provider)) {
        if (ordinal == BIND_SPECIAL_DYLIB_WEAK_LOOKUP && [native_profile_identifier isEqualToString:@"steam-macos"]) {
            void *linked = DeckLinkedOperator(binder,ordinal,provider,symbol);
            if (linked) own_value = (uintptr_t)linked;
        }
        if ([native_profile_identifier isEqualToString:@"steam-macos"]) {
            uint64_t bound = DeckMonoDirectImport(binder,symbol,provider,own_value);
            if (own_value && !bound && !weak) return false;
            own_value = bound;
            if (ordinal > 0)
                own_value = DeckNativeService(binder,ordinal,symbol,provider,own_value);
        }
        *value=own_value; return true;''')
    adopt = '        ng_operator_new_adopt(own[0],own[1],own[2],own[3],own[4]);'
    change(guest, adopt,
           '        if (![native_profile_identifier isEqualToString:@"steam-macos"] || DeckSharesMainOperators(&guest.image))\n'
           '    ' + adopt)
    # Unity texture decoders may link both Metal and desktop GL. Resolve
    # the common graphics functions from Apple's mobile graphics framework.
    choice = '        if (!target.length) {'
    dependencies = guest.read_text()
    start = dependencies.index("static void open_dependencies(")
    index = dependencies.index(choice, start)
    old = dependencies[start:index]
    change(guest, old, old + """
        if ([native_profile_identifier isEqualToString:@"steam-macos"] &&
            [original hasPrefix:@"/System/Library/Frameworks/OpenGL.framework/"] &&
            [original.lastPathComponent isEqualToString:@"OpenGL"]) {
            target = @"/System/Library/Frameworks/OpenGLES.framework/OpenGLES";
        }
""")
    end = "    *value=(uintptr_t)pointer; return pointer || weak;"
    change(guest, end, """    if (pointer && named && !absent && !gsv_enabled() &&
        [native_profile_identifier isEqualToString:@"steam-macos"]) {
        extern void *DeckModLogImport(const char *, const char *, void *);
        pointer = DeckModLogImport(binder->path, name, pointer);
    }
""" + end)
    # Keep only the unresolved system interface, never the game's path or
    # the loader's diagnostic stream. Do not change any binding result.
    unresolved = '    if (!pointer && !weak) LOG("[native] unresolved'
    change(guest, unresolved, '''    if (!pointer && !weak && [native_profile_identifier isEqualToString:@"steam-macos"]) {
        extern void DeckMacMissingImport(const char *);
        DeckMacMissingImport(name);
    }
''' + unresolved)
    # Runtime failures can occur before the game's event loop can show
    # an error. Observe only the original API result and the numeric errno.
    start_lookup = "static void *guest_dlsym(void *handle, const char *name) {"
    change(guest, start_lookup, '#include "DeckManaged.inc"\n' + start_lookup)
    change(guest, "        value = placed_symbol(slot,index,name,first);",
           """        value = placed_symbol(slot,index,name,first);
        if ([native_profile_identifier isEqualToString:@"steam-macos"])
            value = DeckManagedEntry(name,value);""")
    start_failure = "        int code=errno; static atomic_uint failures;"
    change(guest, start_failure, start_failure + """
        if ([native_profile_identifier isEqualToString:@"steam-macos"]) {
            extern void DeckMacRuntimeIssue(int32_t, int32_t);
            extern void DeckFM27MapFailure(int);
            DeckFM27MapFailure(code);
            static atomic_bool reported, reserved;
            if ((prot & PROT_EXEC) && (code == EACCES || code == EPERM) &&
                !atomic_exchange(&reported, true)) DeckMacRuntimeIssue(2, code);
            if ((flags & MAP_JIT) && !atomic_exchange(&reserved, true)) DeckMacRuntimeIssue(6, code);
        }""")
    # A TXM-prepared host JIT pool can hold non-zero probe bytes on every
    # page (e.g. prepare_memory_region). Zero-fill unstaged demand-zero
    # data pages for every profile, including built-in ports and carried
    # libraries, not only the generic steam-macos path.
    change(guest, '#include "NativeGuest.h"', '#include "NativeGuest.h"\n#include "DeckZeroFill.h"')
    change(guest, "    size_t signed_pages_skipped=0;", "    size_t signed_pages_skipped=0, cleared=0;")
    change(guest, "        if(!page->bytes) continue;", """        if (!page->bytes) {
            if (!DeckZeroFill(page, &guest.arena, (size_t)(page->address-guest.base), &cleared)) goto done;
            continue;
        }""")
    page = "            GMPage *page=&library->image.memory.pages[j];"
    change(guest, page, page + """
            if (!DeckZeroFill(page, &guest.arena, (size_t)(page->address-base+library_offset[k][i]),
                              &cleared)) goto done;""")
    done = "    if(gsv_enabled() && !gsv_code_alias(guest.arena.executable,guest.arena.writable,guest.arena.size)) {"
    change(guest, done, """    DeckMacRuntimeIssue(3, (int32_t)cleared);
""" + done)
    # The original stage spans linking, TLS, page placement and unwind data.
    # Report only the operation, never a path or guest diagnostic text.
    for anchor, phase in (
        ('if (!dlopen(support.fileSystemRepresentation,RTLD_NOW|RTLD_GLOBAL))', 'support'),
        ('if (!gf_apply(&library->image,library->slide,resolve,&binder,&library_stats,error,sizeof error))', 'library'),
        ('if (!gf_apply(&guest.image,guest.slide,resolve,&binder,&stats,error,sizeof error))', 'executable'),
        ('if (!setup_tls(&guest.image,guest.slide,"the application"))', 'tls'),
        ('size_t signed_pages_skipped=0, cleared=0;', 'pages'),
        ('if (!ng_unwind_add(&guest.image, guest.slide))', 'unwind'),
    ):
        target = 'library->path' if phase == 'library' else 'NULL'
        change(guest, anchor, 'DeckLinkProgress("' + phase + '", ' + target + ');\n    ' + anchor)
    change(guest, '#include "NativeGuest.h"', '#include "NativeGuest.h"\nextern void DeckLinkProgress(const char *, const char *);')
    failure = 'LOG("[native] %s fixups failed: %s'
    change(guest, failure, 'extern void DeckLibraryFailure(const char *, const char *);\n'
           '                DeckLibraryFailure(error, library->path);\n                ' + failure)
    # Record a filtered diagnostic in the preprocessor already installed
    # by NativeGuest. Keep its existing allocation guard and recursion guard.
    allocation = '                    if (![error.name getCString:name maxLength:sizeof name encoding:NSUTF8StringEncoding])'
    change(guest, allocation, """                    extern void DeckMacObserveException(NSException *);
                    DeckMacObserveException(error);
""" + allocation)
    # The app is launched by SpringBoard. Set adapter options without
    # changing the host process arguments.
    translation = source / "translation"
    # A single count lets FM27 distinguish an unused trust store from
    # a failed certificate enumeration. Never log hosts or certificate data.
    keychain = translation / "Security/Keychain.m"
    match = "    if(!matching.count)return errSecItemNotFound;"
    change(keychain, match, """    if (all && getenv("GLADIOS_FM27_RESUME")) {
        static dispatch_once_t once;
        dispatch_once(&once, ^{
            [NSNotificationCenter.defaultCenter postNotificationName:@"DeckFM27NativeRoots"
                                                               object:@(matching.count)];
        });
    }
""" + match)
    # The product samples presentation times only on request. Do not enable
    # the stand-alone frame logger, GPU readback or command-buffer tracing.
    metal = translation / "Metal"
    shutil.copy(LAB / "DeckInput.h", metal)
    shutil.copy(LAB / "Adapters/DeckFrameClock.m", metal)
    change(metal / "Devices.m", "    AKInstallMetalPresentationDiagnostics(device);", "")
    kit = translation / "AppKit"
    # Notify synchronously before runModal dispatches presentation to
    # another thread. The notification carries no title or message.
    entry = "- (NSInteger)runModal {"
    change(kit / "Alerts.m", entry, entry + """
    if ([self.messageText isEqualToString:@"Application Error"])
        [NSNotificationCenter.defaultCenter postNotificationName:@"DeckGuestApplicationError" object:nil];""")
    # Keep alerts, desktop bounds and guest windows in the scene that
    # owns this launch, including when an external display is connected.
    shutil.copy(LAB / "Adapters/DeckLaunchScene.h", kit)
    for path in (kit / "AppKit.m", kit / "Alerts.m"):
        change(path, '#import "AppKit.h"', '#import "AppKit.h"\n#import "DeckLaunchScene.h"')
        text = path.read_text()
        if text.count("UIApplication.sharedApplication.connectedScenes") != 2:
            raise ValueError("Mac window scene lookup changed")
        path.write_text(text.replace("UIApplication.sharedApplication.connectedScenes", "DeckPlayerScenes()"))
    change(kit / "AppKit.m", "UIWindowScene *scene = notedScene;", "UIWindowScene *scene = DeckPlayerScenes().firstObject;")
    for name in ("DeckFM27Scene.inc", "DeckFM27Switch.h"):
        shutil.copy(LAB / "Adapters" / name, kit)
    change(kit / "AppKit.m", "@implementation NSApplication {",
           '#include "DeckFM27Scene.inc"\n@implementation NSApplication {')
    # Scene notifications belong to the window that launched FM27. Older
    # hosts without a scene keep the original application-wide fallback.
    observers = """        [NSNotificationCenter.defaultCenter addObserver:self selector:@selector(ak_becameActive:) name:UIApplicationDidBecomeActiveNotification object:nil];
        [NSNotificationCenter.defaultCenter addObserver:self selector:@selector(ak_resignedActive:) name:UIApplicationWillResignActiveNotification object:nil];"""
    change(kit / "AppKit.m", observers, "        if (!DeckFM27ObserveScene(self)) {\n" +
           "\n".join("    " + line for line in observers.splitlines()) + "\n        }")
    shutil.copy(LAB / "Adapters/DeckHadesApp.h", kit)
    for path in (kit / "AppKit.m", kit / "Nibs.m"):
        change(path, '#import "AppKit.h"', '#import "AppKit.h"\n#import "DeckHadesApp.h"')
    change(kit / "AppKit.m", "dispatch_once(&once, ^{ NSApp = [self new]; });",
           "dispatch_once(&once, ^{ NSApp = [DeckApplicationClass(self) new]; });")
    change(kit / "Nibs.m", '    else if([type isEqual:@"NSCustomObject"]) {',
           '''    else if ([type isEqual:@"NSClassSwapper"]) {
        value = DeckHadesDelegate([self field:@"NSClassName" at:index],
                                  [self field:@"NSOriginalClassName" at:index]);
        if (!value) self.failed = YES;
    } else if([type isEqual:@"NSCustomObject"]) {''')
    for file, flag in ((guest, "case-insensitive-files"),
                       (translation / "AppKit/AppKit.m", "appkit-event-monitors"),
                       (translation / "Metal/ManagedStorage.m", "metal-managed-storage")):
        change(file, f'[NSProcessInfo.processInfo.arguments containsObject:@"--{flag}"]', "YES")
    change(source / "tools/build_shims.py", '"-O1", "-g", "-fobjc-arc"',
           '"-O2", "-g0", "-DIDECK_RELEASE=1", "-ffile-prefix-map="+ROOT+"=/build", "-fobjc-arc"')
    curl = source / "tools/build_curl.sh"
    change(curl, "-O2 -g -fvisibility=default", "-O2 -g0 -fvisibility=default")
    change(curl, '-j"$(sysctl -n hw.ncpu)"', "-j6")
    change(curl, '[ -f "$ARCHIVE" ] || curl -sL --fail -o "$ARCHIVE" "https://curl.se/download/curl-$CURL_VERSION.tar.xz"',
           '[ -f "$ARCHIVE" ] || exit 1')


def compile_engine(source: Path, dest: Path, simulator: bool, *, steam_usb=False) -> None:
    sdk = "iphonesimulator" if simulator else "iphoneos"
    target = "arm64-apple-ios18.0" + ("-simulator" if simulator else "")
    tools = ["xcrun", "--sdk", sdk]
    sdkroot = subprocess.check_output(tools + ["--show-sdk-path"], text=True).strip()
    base = ["-target", target, "-isysroot", sdkroot]
    runtime = source / "runtime"
    objects = source / "objects"
    objects.mkdir()
    files = sorted(f for f in runtime.iterdir() if f.suffix in (".m", ".S", ".c", ".cpp"))
    files.extend((LAB / "DeckRuntime.m", LAB / "DeckSteamPacks.m", LAB / "DeckMacInspect.m", LAB / "DeckCLRHost.m", LAB / "DeckMonoHost.m"))

    if steam_usb:
        from steam_usb_api import emit
        emit(runtime / "DeckSteamExports.inc")
        files.append(LAB / "DeckSteamUSB.m")
        base.append("-DGLADIOS_MAC_STEAM_USB=1")

    def compile_one(file):
        obj = objects / (file.name + ".o")
        options = {".m": ["-fobjc-arc", "-std=gnu11"], ".c": ["-std=gnu11"], ".cpp": ["-std=gnu++17"]}
        subprocess.run([*tools, "clang", *base, "-O2", "-g0", "-DTOLKARA_INTEGRATED_AUTH=0",
                        "-DDECK_BG3=0", "-DIDECK_RELEASE=1", "-ffile-prefix-map=" + str(source) + "=/build",
                        "-ffile-prefix-map=" + str(ROOT) + "=/ideck", "-I", runtime, "-I", LAB,
                        "-I", source / "translation/Metal", *options.get(file.suffix, []),
                        "-c", file, "-o", obj], check=True)
        return obj

    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        inputs = list(pool.map(compile_one, files))
    widgets = objects / "DeckHadesWidgets.o"
    subprocess.run([*tools, "swiftc", "-target", target, "-sdk", sdkroot, "-O", "-parse-as-library",
                    "-emit-object", LAB / "DeckHadesWidgets.swift", "-o", widgets], check=True)
    subprocess.run([*tools, "clang++", *base, "-dynamiclib", "-install_name", "@rpath/" + ENGINE,
                    "-Wl,-exported_symbol,_DeckMacRun", "-Wl,-exported_symbol,_DeckBindSteamPacks",
                    "-Wl,-exported_symbol,_DeckMacInspect", "-Wl,-exported_symbol,_DeckMacInspectLibraries", "-Wl,-exported_symbol,_DeckMacRunTrial",
                    "-Wl,-exported_symbol,_DeckMacImportIssue", "-Wl,-exported_symbol,_DeckMacRunPlan", "-Wl,-exported_symbol,_DeckMacRunProduct",
                    "-Wl,-dead_strip", "-Wl,-rpath,@loader_path",
                    *inputs, widgets, "-L" + sdkroot + "/usr/lib/swift", "-framework", "SwiftUI",
                    "-lobjc", "-framework", "Foundation", "-framework", "CoreFoundation", "-framework", "CoreGraphics",
                    "-framework", "UIKit", "-framework", "Metal", "-framework", "GameController",
                    "-framework", "Security", "-lz", "-o", dest], check=True)


def build(cache: Path, output: Path, simulator=False, *, steam_usb=False, native_only=False) -> None:
    source = output / "upstream"
    prepare.sources(cache, source, distribution=True)
    configure(source)
    out = output / "product"
    prepare.build_adapters(source, out, simulator)
    frameworks = out / "Frameworks"
    resources = out / "Guest"
    if ({f.name for f in frameworks.iterdir()} != ADAPTERS or
            {f.name for f in resources.iterdir()} != RESOURCES - {"NOTICE.md"} or
            any(f.is_symlink() or not f.is_file() for f in (*frameworks.iterdir(), *resources.iterdir()))):
        raise ValueError("Mac 运行环境的文件清单有变化。")
    compile_engine(source, frameworks / ENGINE, simulator, steam_usb=steam_usb)
    for file in sorted(frameworks.iterdir()):
        subprocess.run(["xcrun", "strip", "-S", "-x", file], check=True)
        if any(marker in file.read_bytes() for marker in (b"DeckLabPress", b"DeckLabClick", b"DeckStartPacks",
                                                          b"DeckLabWindow", b"DeckTakeFrameRequest")):
            raise ValueError(f"Mac 正式版不应包含调试接口 {file.name}")
    shutil.copy(source / "NOTICE.md", resources / "NOTICE.md")
    resources.rename(out / "MacRuntime")
    package_roots(source, out)
    if not simulator and not native_only:
        unpack_clr(cache / CLR_PACKAGE, out)
        mono_build.build(cache, out)
    validate(out)


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--mac-steam-usb", action="store_true")
    parser.add_argument("--native-only", action="store_true",
                        help="Rebuild adapters and engine for an existing package with matching Mono and CLR")
    args = parser.parse_args()
    if args.native_only:
        if args.offline or not args.output or args.mac_steam_usb:
            parser.error("--native-only requires --output and the normal online Steam runtime")
        # prepare.sources fetches and verifies each native input on demand.
    else:
        resolve(args.cache, args.offline)
    if args.output:
        build(args.cache, args.output.resolve(), steam_usb=args.mac_steam_usb, native_only=args.native_only)
