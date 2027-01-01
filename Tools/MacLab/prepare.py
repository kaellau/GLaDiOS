"""Prepare pinned Mac runtime sources for GLaDiOS and the isolated test host."""
from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
from urllib.request import urlopen

from game import ROOT, sha256

LAB = ROOT / "Runtime/MacLab"
TOLKARA = "08bc661295efdde9737f468c445376972d584511"
MAC_ON_IOS = "c2562a333d4de4c08da4ceb4a4f1485bddb84e04"
SOURCES = {
    "Microsoft.NETCore.App.Runtime.ios-arm64.11.0.1.nupkg": (
        "https://api.nuget.org/v3-flatcontainer/microsoft.netcore.app.runtime.ios-arm64/11.0.1/"
        "microsoft.netcore.app.runtime.ios-arm64.11.0.1.nupkg",
        "7e45aa050a74592c046d7deca3c39b9146847d96b101c4f4c649ecec82bfe914",
    ),
    "tolkara.tar.gz": (
        f"https://codeload.github.com/tolkara/tolkara/tar.gz/{TOLKARA}",
        "a739c998161355fd01f8872ebe0ad77b007b7c28a22a3825509123cc9ea2a591",
    ),
    "macref.tar.gz": (
        f"https://codeload.github.com/zorrobyte/macos-on-ios-public/tar.gz/{MAC_ON_IOS}",
        "305330c17d3b99d76dee01be8d386f5835f39b6dfb35499dfa205c3b89d9dd9d",
    ),
    "curl-8.14.1.tar.xz": (
        "https://curl.se/download/curl-8.14.1.tar.xz",
        "f4619a1e2474c4bbfedc88a7c2191209c8334b48fa1f4e53fd584cc12e9120dd",
    ),
}


def fetch(cache: Path, name: str) -> Path:
    url, expected = SOURCES[name]
    cache.mkdir(exist_ok=True, parents=True)
    target = cache / name
    if target.is_file() and sha256(target) == expected:
        return target
    with tempfile.TemporaryDirectory(dir=cache) as temp:
        part = Path(temp) / "download"
        with urlopen(url, timeout=120) as response, part.open("wb") as file:
            shutil.copyfileobj(response, file)
        if sha256(part) != expected:
            raise ValueError(f"{name} 的 SHA-256 不匹配，未执行任何构建脚本。")
        os.replace(part, target)
    return target


def unpack(archive: Path, dest: Path, selected: tuple[str, ...]) -> None:
    with tarfile.open(archive) as tar:
        for entry in tar:
            if entry.isdir():
                continue
            outer, slash, name = entry.name.partition("/")
            if not slash or not name.startswith(selected):
                continue
            if (not outer or not entry.isfile() or Path(name).is_absolute()
                    or ".." in Path(name).parts or not (dest / name).resolve().is_relative_to(dest.resolve())):
                raise ValueError(f"无效依赖路径 {name}")
            output = dest / name
            output.parent.mkdir(exist_ok=True, parents=True)
            with tar.extractfile(entry) as file, output.open("xb") as target:
                shutil.copyfileobj(file, target)


def change(file: Path, before: str, after: str) -> None:
    text = file.read_text()
    if text.count(before) != 1:
        raise ValueError(f"{file.name} 与本轮适配的上游版本不符。")
    file.write_text(text.replace(before, after))


def adapt_display(translation: Path) -> None:
    """Expose one monitor to both APIs and leave the entire scene to the game."""
    support = translation / "AKSupport/AKSupport.m"
    anchor = "static double screenWidth, screenHeight;"
    change(support, anchor, anchor + """
__attribute__((constructor)) static void deckMonitor(void) {
    const char *mode = getenv("IDECK_MAC_DISPLAY");
    int w, h;
    char extra;
    if (mode && sscanf(mode, "%dx%d%c", &w, &h, &extra) == 2 &&
        w >= 640 && w <= 4096 && h >= 360 && h <= w) AKScreenSetGameSize(w, h);
}""")
    kit = translation / "AppKit"
    shutil.copy(LAB / "DeckInput.h", kit)
    shutil.copy(LAB / "DeckLaunchEvent.h", kit)
    # Both standalone hosts use the viewport's touch and quit checks.
    for name in ("DeckViews.h", "DeckViews.m"):
        shutil.copy(LAB / "Adapters" / name, kit)
    # NSTag is a signed value on the control itself, independent of NSvFlags.
    flags = '    long long flags = [nib number:@"NSvFlags" at:index].longLongValue;'
    change(kit / "Storyboards.m", flags, flags + """
    if ([view isKindOfClass:NSControl.class]) {
        NSNumber *tag = [nib number:@"NSTag" at:index];
        if (tag) ((NSControl *)view).tag = tag.integerValue;
    }""")
    shutil.copy(LAB / "Adapters/DeckFM27Scroll.h", kit)
    main = kit / "AppKit.m"
    change(main, "@implementation AKHostView {", '#include "DeckFM27Scroll.h"\n@implementation AKHostView {')
    change(main, '#import "AppKit.h"', '#import "AppKit.h"\n#import "DeckViews.h"')
    change(main, '#import "TouchControls.h"', '#import "TouchControls.h"\n#import "DeckInput.h"')
    change(main, 'UIPointerInteractionDelegate, AKTouchControlsDelegate>',
           'UIPointerInteractionDelegate, AKTouchControlsDelegate, DeckInputTarget>')
    change(main, "        if (AKTouchControls.enabled) [self installTouchControls];",
           "        // GLaDiOS places controls on the parent, outside the guest transform.")
    change(main, "    AKTouchControls *_touchControls;", """    AKTouchControls *_touchControls;
    BOOL _deckControllerActive;
    __weak UITouch *_deckFinger;
    NSTimer *_deckPressTimer;
    CADisplayLink *_fmCoast;
    DeckFM27Scroll _fmScroll;
    CGPoint _fmStart;
    BOOL _fmTouch;
    CGPoint _deckPressAt;""")
    press = "    [self postMouse:r ? NSEventTypeRightMouseDown : NSEventTypeLeftMouseDown at:_last button:r];"
    change(main, press, "    if (!r && [self deckSchedulePress:t.anyObject]) return;\n" + press)
    # Unity may close the window from the key-down callback itself. UIKit
    # then resigns key status synchronously, after Unity has dropped its
    # input state. Do not re-enter that window with a synthetic key-up.
    closing = '    [self ak_notify:@"NSWindowWillCloseNotification" selector:@selector(windowWillClose:)];'
    change(main, closing, '''    if (_uiWindow) [NSNotificationCenter.defaultCenter
        postNotificationName:@"GLaDiOSMacWindowWillClose" object:_uiWindow];
''' + closing)
    start = "- (BOOL)handleTrackpadTouches:(NSSet<UITouch *> *)touches event:(UIEvent *)event {"
    change(main, start, start + "\n    if ([self deckConsumesContact:touches]) return YES;")
    code = main.read_text()
    a = code.index("- (void)installTouchControls {")
    b = code.index("- (UIView *)hitTest:", a)
    change(main, code[a:b], (LAB / "Adapters/DeckViewport.inc").read_text() + "\n")
    # AppKit's run starts before the launch callbacks. Keep input queued
    # until they return, and respect stop: sent by a delegate or observer.
    change(main, "    [self finishLaunching];\n    _running = YES; _inRun = YES;", '''    _running = YES;
    @try { [self finishLaunching]; }
    @catch (id error) { _running = NO; @throw; }
    _inRun = YES;''')
    # The host must still wait for initialization to return before it can
    # call the guest's termination delegate from the waiting screen.
    anchor = "- (void)stop:(id)sender { _running = NO; }"
    change(main, anchor, anchor + '''
__attribute__((visibility("hidden"))) BOOL DeckApplicationLoopReady(void) {
    return NSApp && NSApp->_inRun && NSApp->_running;
}''')
    # Consume the originating view's callback before entering guest code.
    # A second terminate: while waiting for a reply must not claim it too.
    change(main, "    _terminating=YES;", """    _terminating=YES;
    SEL key = sel_registerName("gladios_macQuitDeclined");
    dispatch_block_t refused = sender ? nil : objc_getAssociatedObject(self, key);
    if (refused) objc_setAssociatedObject(self, key, nil, OBJC_ASSOCIATION_ASSIGN);""")
    change(main, "    if(reply!=1) { _terminating=NO;return; }", """    if(reply!=1) {
        _terminating=NO;
        if (refused) refused();
        return;
    }""")
    a = code.index("    if (AKTouchControls.enabled) {")
    b = code.index("    @synchronized (AKHostView.class)", a)
    change(main, code[a:b], """    double w, h;
    if (AKScreenGameSize(&w, &h)) bounds.size = CGSizeMake(w, h);
""")
    anchor = "    container.host = _host;\n    [container addSubview:_host];\n    self.view = container;"
    change(main, anchor, anchor + """
    [_host layoutTouchControlsIn:container];
    Class<DeckSessionBridge> bridge = (Class)NSClassFromString(@"DeckMacSession");
    [bridge attachTo:self input:_host];""")
    # This adapter serves both iPhone and iPad. Avoid advertising an iPad
    # on phones, including in the game's video settings.
    change(kit / "Screens.m", 'return @"iPad display";', 'return @"GLaDiOS";')


def adapt(runtime: Path, *, distribution=False) -> None:
    # Unity's native input plugin is an MH_BUNDLE. Treat it as a guest
    # library (no entry point), never as a standalone executable.
    change(runtime / "GuestImage.c", "|| mh.filetype != file_type)",
           "|| (mh.filetype != file_type && !(file_type == MH_DYLIB && mh.filetype == MH_BUNDLE)))")
    # Preserve LC_LOAD_WEAK_DYLIB per ordinal for both the read-only
    # preflight and the guest loader. Symbol-level weakness is independent.
    change(runtime / "GuestImage.h", "    char *dylibs[GI_MAX_DYLIBS];",
           "    bool dylib_weak[GI_MAX_DYLIBS];\n    char *dylibs[GI_MAX_DYLIBS];")
    change(runtime / "GuestImage.c", "            image->dylibs[image->dylib_count++] = name;",
           """            image->dylib_weak[image->dylib_count] = lc.cmd == LC_LOAD_WEAK_DYLIB;
            image->dylibs[image->dylib_count++] = name;""")
    # A number of Mac Unity players end their ARM64 slice with a short,
    # read-only __LINKEDIT. The iOS guest mapper needs whole 16 KiB pages.
    # Keep the original file bounds, protections and overlap checks.
    change(runtime / "GuestImage.c",
           "            if (!within(s.fileoff, s.filesize, slice_size) || s.filesize > s.vmsize ||",
           """            if (!strncmp(s.segname, "__LINKEDIT", sizeof s.segname) &&
                s.initprot == 1 && s.maxprot == 1 && !s.nsects &&
                s.fileoff <= slice_size && s.filesize == slice_size - s.fileoff &&
                s.filesize && s.filesize <= s.vmsize && s.vmsize <= UINT64_MAX - (GM_PAGE_SIZE - 1))
                s.vmsize = (s.vmsize + GM_PAGE_SIZE - 1) & ~(uint64_t)(GM_PAGE_SIZE - 1);
            if (!within(s.fileoff, s.filesize, slice_size) || s.filesize > s.vmsize ||""")
    # Preserve segment ordinals for binding, including an unmapped
    # __DWARF slot. Leave the source file and guest Mach header untouched.
    image = runtime / "GuestImage.c"
    shutil.copy(LAB / "DeckDebugRecords.inc", runtime)
    change(image, "void gi_destroy(GuestImage *image) {",
           '#include "DeckDebugRecords.inc"\nvoid gi_destroy(GuestImage *image) {')
    change(image, "    uint64_t header_address = 0;", """    struct segment_command_64 debugData = {0};
    uint64_t header_address = 0;""")
    anchor = '            if (image->segment_count == GI_MAX_SEGMENTS) BAD("too many segments");'
    change(image, anchor, anchor + """
            if (file_type == MH_EXECUTE && !s.vmsize && s.filesize && !strncmp(s.segname, "__DWARF", 16)) {
                if (debugData.filesize ||
                    !DeckDebugRecords(f, slice, slice_size, cursor, commands_end, &s)) BAD("invalid debug records");
                debugData = s;
                s.fileoff = s.filesize = s.nsects = s.maxprot = 0;
            }""")
    change(image, '    if (image->export_size) {', """    if (!DeckSeparateDebugData(image, &debugData)) BAD("overlapping debug records");
    if (image->export_size) {""")
    # macOS dyld accepts a pointer-aligned classic stream whose final action
    # uses the last byte. Keep segment, arithmetic, type and count checks.
    change(runtime / "GuestFixups.c",
           "            notify(o, address, value, NULL);\n        }\n    }\n    return false; // Missing DONE.",
           """            notify(o, address, value, NULL);
            if (!count && c->p == c->end && image->rebase_size % 8 == 0) return true;
        }
    }
    return false; // No complete terminal action.""")
    link = runtime / "GuestLink.c"
    marker = "bool gl_resolve(const GuestLinkSet *set,"
    change(link, marker, (LAB / "DeckFM27Link.inc").read_text() + "\n" + marker)
    # A Unity native plug-in can use @rpath for another direct plug-in
    # without declaring LC_RPATH. Only match an already selected sibling,
    # after exhausting normal search paths. The installer verifies both.
    fallback = """        return false;
    }
    if (!expand(set, from_path, name, candidate, sizeof candidate)) return false;"""
    change(runtime / "GuestLink.c", fallback, """        if (from && from_path && !from->rpath_count && !strncmp(name + 7, "lib", 3) &&
            !strchr(name + 7, '/') && strlen(name + 7) > 9 && !strcmp(name + strlen(name) - 6, ".dylib")) {
            const char *directory = strstr(from_path, "/Contents/PlugIns/");
            if (directory && !strchr(directory + strlen("/Contents/PlugIns/"), '/') && library_of(set, from)) {
                size_t length = (size_t)(directory + strlen("/Contents/PlugIns/") - from_path);
                for (size_t i = 0; i < set->count; ++i) {
                    const char *sibling = set->libraries[i].path;
                    if (!strncmp(sibling, from_path, length) && !strcmp(sibling + length, name + 7) &&
                        strcmp(sibling, from_path)) return accept(set, sibling, out, size);
                }
            }
        }
        if (deckFM27Resolve(set, from, from_path, name + 7, out, size)) return true;
""" + fallback)
    # The same packing occurs in UnityPlayer and its native plug-ins. An
    # ordinary bind may land exactly on the boundary without trailing
    # padding. Lazy records still need their explicit DONE separator.
    change(runtime / "GuestFixups.c", "            notify(o, address, value, symbol);",
           """            notify(o, address, value, symbol);
            if (!lazy && op == BIND_OPCODE_DO_BIND && !imm && !count && c->p == c->end &&
                (weak_stream ? image->weak_bind_size : image->bind_size) % 8 == 0) return true;""")
    guest = runtime / "NativeGuest.m"
    # Read hooks are shared. Each target links its own backing store.
    change(guest, '#include "NativeGuest.h"',
           '#include "NativeGuest.h"\n#if DECK_BG3 || IDECK_RELEASE\n#include "DeckPacks.h"\n#endif')
    entry = "static void *guest_mmap(void *address, size_t size, int prot, int flags, int fd, off_t offset) {"
    change(guest, entry, entry + "\n#if DECK_BG3 || IDECK_RELEASE\n"
           "    if (!DeckPackMap(fd, offset, size, prot, flags)) return MAP_FAILED;\n#endif")
    entry = '    if (!file) trace_failure("fopen",path);'
    change(guest, entry, "#if DECK_BG3 || IDECK_RELEASE\n    DeckPackStream(file);\n#endif\n" + entry)
    entry = "    void *notification=user_notification_hook(name);"
    change(guest, entry, "#if DECK_BG3 || IDECK_RELEASE\n    void *archive = DeckPackImport(name);\n"
           "    if (archive) return archive;\n#endif\n" + entry)
    point = "static void *hook(const char *name) {"
    change(guest, point, '#include "DeckReservations.inc"\n#include "DeckBindings.inc"\n' + point)
    change(guest, 'HOOK("mmap",guest_mmap);',
           '''if (!strcmp(name,"mmap") && [native_profile_identifier isEqualToString:@"cyberpunk-2077"]
        && !gsv_enabled() && !gv_enabled(&vm_budget)) return (void *)&DeckGuestMap;
    HOOK("mmap",guest_mmap);''')
    change(guest, "if (!pointer && ng_may_stub(",
           """if (!pointer && !absent) pointer = DeckDesktopFallback(name);
    if (!pointer && DeckOptionalDesktopSymbol(name) && ng_may_stub(""")
    source = (runtime.parent / "shim/overrides/libSystem_Reservations.m").read_text()
    start = source.index("static BOOL ShimReservationCaller")
    stop = source.index("static BOOL ShimBoundedReservations", start)
    (runtime / "SpanCaller.inc").write_text(source[start:stop])
    translation = runtime.parent / "translation"
    adapt_display(translation)
    # The game uses a GameView without installing it as the initial first
    # responder. Its normal responder chain already leads on to the window.
    appkit = translation / "AppKit/AppKit.m"
    change(appkit, "return _firstResponder ?: self;", "return _firstResponder ?: _contentView ?: self;")
    change(appkit, "+ (NSPoint)mouseLocation { return mouseScreenLocation; }",
           """+ (NSPoint)mouseLocation { return mouseScreenLocation; }
+ (NSEventModifierFlags)modifierFlags { return NSApp.currentEvent.modifierFlags; }""")
    change(appkit, "e=AKEventMonitorRun(e,e.type);",
           """if ([NSProcessInfo.processInfo.arguments containsObject:@"--window-input-diagnostics"] &&
        (e.type==NSEventTypeKeyDown || e.type==NSEventTypeKeyUp))
        AKLog(@"dispatch keyboard event to window=%@ responder=%@ view=%@",
            NSStringFromClass(e.window.class), NSStringFromClass(e.window.firstResponder.class),
            NSStringFromClass(e.window.contentView.class));
    e=AKEventMonitorRun(e,e.type);""")
    # UIKit sizes the actual guest view. Match AppKit's move notification
    # only when a frame request has changed the observable window origin.
    change(appkit, "    (void)display; (void)animate;\n    _contentRect=frame;",
           "    (void)display; (void)animate;\n    CGPoint before = self.frame.origin;\n    _contentRect=frame;")
    change(appkit, "    else _contentView.frame=(NSRect){CGPointZero,frame.size};",
           """    else _contentView.frame=(NSRect){CGPointZero,frame.size};
    if (!CGPointEqualToPoint(before, self.frame.origin))
        [self ak_notify:@"NSWindowDidMoveNotification" selector:@selector(windowDidMove:)];""")
    shutil.copy(LAB / "Adapters/DeckWindow.m", translation / "AppKit")
    if distribution:
        return
    shutil.copy(LAB / "Adapters/DeckCapture.inc", translation / "Metal")
    presentation = translation / "Metal/Presentation.m"
    entry = "static id<CAMetalDrawable> observedNextDrawable"
    change(presentation, entry, '#include "DeckCapture.inc"\n' + entry)
    change(presentation,
           "if(captureFrames && (count==60 || count==600 || count==1800)) { "
           "objc_setAssociatedObject(drawable,&captureMarker,@(count),",
           "uint64_t request=captureFrames ? DeckTakeFrameRequest() : 0;\n"
           "        if(request) { objc_setAssociatedObject(drawable,&captureMarker,@(request),")


def sources(cache: Path, out: Path, *, distribution=False) -> None:
    # Use a fresh private build directory. Never run an old, edited tool in-place.
    out.mkdir(parents=True, exist_ok=False)
    unpack(fetch(cache, "tolkara.tar.gz"), out, (
        "LICENSE", "NOTICE.md", "runtime/", "translation/", "tools/build_curl.sh",
        "tools/build_shims.py", "tools/shim_stubs.py", "tools/classify.py",
        "tools/lldb_arena_publish.py", "tests/test_fixups.c",
        "tools/package_public_roots.py", "tests/test_system_roots.m",
    ))
    unpack(fetch(cache, "macref.tar.gz"), out, ("shim/overrides/libSystem_Reservations.m",))
    curl = fetch(cache, "curl-8.14.1.tar.xz")
    (out / "build/curl").mkdir(parents=True)
    shutil.copy(curl, out / "build/curl")
    adapt(out / "runtime", distribution=distribution)


def bg3_metal(metal: Path) -> None:
    storage = metal / "ManagedStorage.m"
    code = storage.read_text()
    start = code.index("static void modifiedRange(")
    stop = code.index("static void replace(", start)
    change(storage, code[start:stop], (LAB / "Adapters/DeckSharedBuffer.inc").read_text() + "\n")
    # Install the descriptor and texture-view adapters before Metal validates
    # the desktop format. Reuse the existing per-class method table.
    shutil.copy(LAB / "Adapters/DeckDepth.inc", metal)
    anchor = "static MTLTextureDescriptor *storedDescriptor(MTLTextureDescriptor *descriptor) {"
    change(metal / "BCTextures.m", anchor, '#include "DeckDepth.inc"\n' + anchor)
    change(storage, "#import <Metal/Metal.h>", """#import <Metal/Metal.h>
extern void DeckInstallDepthFormats(void);
extern void DeckTrackDepthTexture(id<MTLTexture> texture);""")
    change(storage, "        replace(device,@selector(newHeapWithDescriptor:),",
           "        DeckInstallDepthFormats();\n        replace(device,@selector(newHeapWithDescriptor:),")
    # Backport the sizing and placement fixes from GeekerwanLab/GLaDiOS #318.
    shutil.copy(LAB / "Adapters/DeckHeapStorage.inc", metal)
    sizing = "void AKInstallManagedStorage(Class device) {"
    change(storage, sizing, '#include "DeckHeapStorage.inc"\n' + sizing)
    change(storage, "        DeckInstallDepthFormats();",
           "        DeckInstallDepthFormats();\n        DeckInstallHeapSizing(device);")
    # Sizing and allocation must use identical storage modes for both kinds of heap.
    shutil.copy(LAB / "Adapters/DeckHeapResources.inc", metal)
    change(storage, "deviceHeap, deviceTexture, heapTexture;", "deviceHeap, deviceTexture;")
    change(storage, "deviceBuffer, heapBuffer;", "deviceBuffer;")
    change(storage, code[code.index("static id createHeapBuffer("):code.index("static id createDeviceHeap(")],
           '#include "DeckHeapResources.inc"\n')
    create_heap = code.index("static id createDeviceHeap(")
    change(storage, code[code.index("    static dispatch_once_t once;", create_heap):code.index("    return heap;", create_heap)],
           "    if (heap) deckTrackHeapResources(object_getClass(heap));\n")
    create = "deviceTexture(device,selector,sharedTexture(descriptor));"
    change(storage, "    return " + create, "    id texture = " + create +
           "\n    DeckTrackDepthTexture(texture);\n    return texture;")
    shutil.copy(LAB / "Adapters/DeckReadback.inc", metal)
    encoder = "static void hookBlitEncoderClass(Class cls) {"
    change(metal / "BCTextures.m", encoder, '#include "DeckReadback.inc"\n' + encoder +
           '\n    deckTrackReadback(cls);')
    change(metal / "Devices.m", "        AKInstallBCTextureFallback(device);",
           """        extern void DeckInstallReadback(id<MTLDevice>);
        DeckInstallReadback(device);
        AKInstallBCTextureFallback(device);""")
    # The desktop renderer uses the file API. Reuse the pinned validator for
    # a private file mapping, retaining its existing cap for ordinary NSData.
    container = metal / "LibraryContainer.m"
    change(container, "case 2: case 3: case 5:", "case 2: case 3: case 4: case 5:")
    change(container, "NSData *AKLocalMetalLibraryData(NSData *original) {",
           "static NSData *deckLibraryData(NSData *original, uint8_t *mapping) {")
    change(container, "length>64*1024*1024", "length>(mapping ? 320 : 64)*1024*1024")
    change(container, "NSMutableData *derived=[original mutableCopy];uint8_t *header=derived.mutableBytes;",
           """NSMutableData *derived=mapping ? nil : [original mutableCopy];
    uint8_t *header=mapping ?: derived.mutableBytes;""")
    change(container, "    return [derived copy];", """    return mapping ? original : [derived copy];
}
NSData *AKLocalMetalLibraryData(NSData *original) {
    return deckLibraryData(original, NULL);
}
BOOL DeckPrepareLibrary(void *base, size_t length) {
    NSData *mapping = [NSData dataWithBytesNoCopy:base length:length freeWhenDone:NO];
    return deckLibraryData(mapping, base) != nil;""")
    shutil.copy(LAB / "Adapters/DeckMetalFile.inc", metal)
    devices = metal / "Devices.m"
    anchor = "static void addDesktopProperties(id<MTLDevice> device) {"
    change(devices, anchor, '#include "DeckMetalFile.inc"\n' + anchor)
    change(devices, "        AKInstallManagedStorage(cls);",
           "        DeckInstallCompilationHint(cls);\n        DeckInstallLibraryFiles(cls);\n        AKInstallManagedStorage(cls);")


def configure_bg3(source: Path) -> None:
    """Add desktop application startup and the BG3 renderer adapters."""
    # Some 64-bit data pointers in this game's classic rebase stream have
    # 4-byte alignment (44-byte records). Binds and chained fixups are separate.
    fixups = source / "runtime/GuestFixups.c"
    anchor = "static bool rebases(GuestImage *image,"
    change(fixups, anchor, """static bool data_rebase_target(GuestImage *image, size_t index, uint64_t offset, uint64_t *address) {
    if (!(offset & 7)) return target(image, index, offset, address);
    if ((offset & 3) || index >= image->segment_count) return false;
    const GISegment *s = &image->segments[index];
    if (s->prot != (GM_READ | GM_WRITE) || strcmp(s->name, "__DATA")) return false;
    if (offset > s->size || 8 > s->size - offset || offset > s->file_size || 8 > s->file_size - offset ||
        s->address > UINT64_MAX - offset - 7) return false;
    // gm_read and gm_populate copy bytes, including across guest pages.
    *address = s->address + offset;
    return true;
}
""" + anchor)
    change(fixups, "type != REBASE_TYPE_POINTER || !target(",
           "type != REBASE_TYPE_POINTER || !data_rebase_target(")
    # This build runs over 210,000 initializers. Keep the per-call validation
    # and progress counters but avoid writing 14 MB of addresses on each run.
    anchor = '                LOG("[native] initializer %llu preferred='
    change(source / "runtime/NativeGuest.m", anchor,
           "                if (trace_guest || i < 4 || !(i % 4096) || i + 1 == guest.image.initializer_count)\n    " + anchor)
    kit = source / "translation/AppKit"
    shutil.copy(LAB / "Adapters/DeckDesktopImports.inc", kit)
    shutil.copy(LAB / "Adapters/DeckTextInput.inc", kit)
    bg3_metal(kit.parent / "Metal")
    hardware = kit.parent / "CoreAudio/Hardware.m"
    shutil.copy(LAB / "Adapters/DeckAudioRoute.inc", hardware.parent)
    legacy = "OSStatus AudioDeviceGetPropertyInfo(AudioDeviceID device,"
    change(hardware, legacy, "static OSStatus DeckRouteStreams(AudioDeviceID,Boolean,UInt32 *,Boolean *,void *,bool);\n" + legacy)
    for name, tail in (("Info", "size,writable,NULL,true"), ("", "size,NULL,data,false")):
        text = hardware.read_text()
        at = text.index("OSStatus AudioDeviceGetProperty" + name + "(AudioDeviceID device,")
        header = text[at:text.index("@autoreleasepool {", at) + len("@autoreleasepool {")]
        change(hardware, header, header + """
        if (AKSessionAudioOnly() && property=='slay' && device && device==routeDevice())
            return DeckRouteStreams(device,input,""" + tail + ");")
    with hardware.open("a") as stream:
        stream.write('\n#include "DeckAudioRoute.inc"\n')
    audio = kit.parent / "AudioToolbox/Output.m"
    shutil.copy(LAB / "Adapters/DeckAudioFrames.inc", audio.parent)
    change(audio, '#import "SessionAudio.h"', '#import "SessionAudio.h"\n#include "DeckAudioFrames.inc"')
    for call, args in (("Set", "DeckRequestFrames"), ("Get", "DeckReadFrames")):
        code = audio.read_text()
        pos = code.index(f"OSStatus AudioUnit{call}Property(AudioUnit unit,")
        signature = code[pos:code.index("{", pos) + 1]
        change(audio, signature, signature + f"""
    if (AKSessionAudioOnly() && property=='fsiz' && scope==kAudioUnitScope_Global &&
        element==0 && remoteOutput(unit)) return {args}(data, size);""")
    io = kit.parent / "IOKit"
    shutil.copy(LAB / "Adapters/DeckPower.inc", io)
    change(io / "Registry.m", "static BOOL tracing, macIdentity;",
           '#include "DeckPower.inc"\nstatic BOOL tracing, macIdentity;')
    tasks = kit.parent / "AKSupport/Tasks.m"
    anchor = "    objc_setAssociatedObject(task, &refusedKey,"
    change(tasks, anchor, """    // No child can close a refused task's output pipes. Release their
    // write ends so a synchronous readDataToEndOfFile observes EOF.
    // Never close a file handle supplied directly by the application.
    for (NSString *key in @[@"standardOutput", @"standardError"]) {
        @try {
            id stream = [task valueForKey:key];
            if ([stream isKindOfClass:NSPipe.class]) [[stream fileHandleForWriting] closeAndReturnError:NULL];
        } @catch (NSException *error) { (void)error; }
    }
""" + anchor)
    # A macOS WKWebView is an NSView. Binding the iOS UIView class as a
    # superclass would give the guest an incompatible object layout.
    anchor = "    if (!pointer && host && !absent) pointer=dlsym(host,name);"
    change(source / "runtime/NativeGuest.m", anchor, """    if (!strcmp(name, "OBJC_CLASS_$_WKWebView")) name = "OBJC_CLASS_$_DeckMacWebView";
    if (!strcmp(name, "OBJC_METACLASS_$_WKWebView")) name = "OBJC_METACLASS_$_DeckMacWebView";
""" + anchor)
    shutil.copy(LAB / "Adapters/DeckBitmap.inc", kit)
    change(kit / "ldflags", "-framework UIKit", "-framework UIKit -framework WebKit -framework ImageIO")
    change(kit / "Storyboards.m", "    [self viewWillAppear];\n    [self viewDidAppear];",
           "    [self viewWillAppear];\n    [self viewWillLayout];\n    [self viewDidLayout];\n    [self viewDidAppear];")
    main = kit / "AppKit.m"
    shutil.copy(LAB / "Adapters/DeckWindowVisibility.inc", kit)
    change(main, "#pragma mark - NSWindow\n", '#pragma mark - NSWindow\n#include "DeckWindowVisibility.inc"\n')
    change(main, "- (NSUInteger)occlusionState { return self.isVisible && "
           "_uiWindow.windowScene.activationState!=UISceneActivationStateBackground ? 2 : 0; }",
           "- (NSUInteger)occlusionState { return DeckVisibility(self); }")
    change(main, "- (NSWindow *)mainWindow { for(NSWindow *window in _windows.reverseObjectEnumerator) "
           "if(window.visible) return window; return nil; }",
           "- (NSWindow *)mainWindow { return DeckMainWindow(); }")
    anchor = "NSApp=self; _queue = [NSMutableArray new]; _windows = [NSMutableArray new];"
    change(main, anchor, anchor + "\n        DeckObserveVisibility(self);")
    # Hiding a window can synchronously notify observers. Invalidate every
    # window from this process before anyone can query its retired code.
    change(main, """    for (NSWindow *window in windows.copy) {
        if (window->_processSlot!=slot) continue;
        window->_processExited=YES;""", """    NSArray *snapshot = windows.copy;
    for (NSWindow *window in snapshot)
        if (window->_processSlot == slot) window->_processExited = YES;
    for (NSWindow *window in snapshot) {
        if (window->_processSlot!=slot) continue;""")
    for event in ("[_uiWindow makeKeyAndVisible];", "_uiWindow.hidden=NO;", "_uiWindow.hidden = YES;",
                  "window->_uiWindow.hidden=YES;"):
        change(main, event, event + " DeckPublishVisibility();")
    change(main, "l.frame = _frame; l.delegate", "l.frame = DeckLayerFrame(self); l.delegate")
    change(main, "    _layer.frame = f;", """    _layer.frame = DeckLayerFrame(self);
    if (!CGSizeEqualToSize(oldSize, f.size)) {
        for (NSView *child in _subviews) child.layer.frame = DeckLayerFrame(child);
        [self setNeedsLayout:YES];
    }""")
    change(main, "    if(next) [_layer insertSublayer:v.layer", """    v.layer.frame = DeckLayerFrame(v);
    if(next) [_layer insertSublayer:v.layer""")
    code = main.read_text()
    start = code.index("- (NSPoint)ak_originInWindow {")
    end = code.index("\n@end", start)
    change(main, code[start:end], """- (NSPoint)ak_originInWindow { return DeckWindowOrigin(self); }
- (NSPoint)convertPoint:(NSPoint)p fromView:(NSView *)v { return DeckConvertPoint(p, v, self); }
- (NSPoint)convertPoint:(NSPoint)p toView:(NSView *)v { return DeckConvertPoint(p, self, v); }""")
    change(main, "    if (_processExited) return;\n    switch (e.type) {",
           "    if (_processExited || DeckHandlePointer(self, e)) return;\n    switch (e.type) {")
    change(main, "    if (!_touchControls.trackpadEnabled) return NO;",
           "    if (!_touchControls.trackpadEnabled || DeckModalTouch(self.nsWindow)) return NO;")
    controls = kit / "Controls.m"
    change(controls, "@implementation NSButton {", """#import "Images.h"
@implementation NSButton {
    NSImage *_icon, *_pressedIcon;
    NSInteger _position;
    BOOL _borderless;
""")
    change(controls, "- (void)setImage:(id)image { (void)image; }", (LAB / "Adapters/DeckButtons.inc").read_text())
    change(controls, "_checkbox ? [UIButtonConfiguration plainButtonConfiguration]",
           "(_checkbox || _borderless) ? [UIButtonConfiguration plainButtonConfiguration]")
    change(controls, "        button.contentHorizontalAlignment = UIControlContentHorizontalAlignmentLeading;\n    }\n    button.configuration",
           "        button.contentHorizontalAlignment = UIControlContentHorizontalAlignmentLeading;\n"
           "    } else [self deck_applyImage:configuration to:button];\n    button.configuration")
    change(main, "    if(!v) return;\n    for(NSView *ancestor=self;",
           """    if(![v isKindOfClass:NSView.class]) {
        if (v) AKLog(@"Incompatible view class %@", NSStringFromClass(v.class));
        return;
    }
    for(NSView *ancestor=self;""")
    change(main, """    // No nib loading: a guest relying on MainMenu.nib for its delegate is not supported yet.
    [[NSApplication sharedApplication] run];
    return 0;""", """    extern int DeckApplicationMain(void);
    return DeckApplicationMain();""")
    shutil.copy(LAB / "Adapters/DeckICNS.inc", kit)
    flags = kit / "ldflags"
    extra = " -lz" + ("" if "-framework ImageIO" in flags.read_text() else " -framework ImageIO")
    change(flags, "-framework QuartzCore", "-framework QuartzCore" + extra)
    nib = kit / "Nibs.m"
    change(nib, "    BOOL directory=NO;", """    if (![NSFileManager.defaultManager fileExistsAtPath:path]) {
        path = [[path.stringByDeletingLastPathComponent stringByAppendingPathComponent:@"Base.lproj"]
            stringByAppendingPathComponent:path.lastPathComponent];
    }
    BOOL directory=NO;""")
    change(nib, 'if([type isEqual:@"NSString"]) value=',
           'if([type isEqual:@"NSString"] || [type isEqual:@"NSLocalizableString"]) value=')
    change(main, '#import "AppKit.h"', '#import "AppKit.h"\nextern void DeckObserveInput(NSEvent *event);')
    anchor = '- (void)postEvent:(NSEvent *)e atStart:(BOOL)atStart {'
    change(main, anchor, anchor + '\n    DeckObserveInput(e);')
    change(main, '        _active=NO; [self ak_notify:', '        DeckObserveInput(nil);\n        _active=NO; [self ak_notify:')
    shutil.copy(LAB / "Adapters/DeckCursors.inc", kit)
    for name in ("DeckCocoa.m", "DeckMacDisplay.m", "DeckMacWebView.m", "DeckPasteboardItem.inc",
                 "DeckDesktopEvents.m", "DeckDesktopGL.m", "DeckDisplayLink.m", "DeckDesktopOptions.m", "DeckDesktopAccessibility.m"):
        shutil.copy(LAB / "Adapters" / name, kit)


def build_adapters(source: Path, out: Path, simulator: bool) -> None:
    platform = "iossim" if simulator else "ios"
    curl = source / "tools/build_curl.sh"
    change(curl, "for platform in ios iossim; do", f"for platform in {platform}; do")
    subprocess.run(["/bin/bash", str(curl)], cwd=source, check=True)
    resources = out / "Guest"
    frameworks = out / "Frameworks"
    resources.mkdir(parents=True)
    frameworks.mkdir()
    env = dict(os.environ, TOLKARA_EXPERIMENTAL_ADAPTERS="GameController:MetalFX:libcurl.4")
    subprocess.run([sys.executable, "-B", str(source / "tools/build_shims.py"), platform, "generic",
                    str(frameworks), str(resources / "absent.json")], env=env, cwd=source, check=True)
    shutil.copy(LAB / "ThirdParty.txt", resources)
