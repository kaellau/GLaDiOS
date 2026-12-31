#!/usr/bin/env python3
"""Materialize a complete source project. Never edit the upstream checkout or a previous result."""
import argparse, hashlib, json, os, shutil, subprocess, sys, tempfile
from pathlib import Path

tools = Path(__file__).resolve().parent
project = tools.parents[1]
rt = project / 'Runtime'

# The iv cache covers the original patch series. Only these extra translation
# units are rebuilt by device.py, the host libraries and the Windows modules.
MEDIA_SOURCES = {
    'app/Madeira/IOSDisplayShim.h', 'app/Madeira/WineProcessBridge.m',
    'build/ntdll-unix/audio_null_ios.c', 'dxmt/src/winemetal/unix/winemetal_unix.c',
    'dxmt/src/d3d11/d3d11_swapchain.cpp', 'dxmt/src/dxgi/dxgi_output.cpp',
    'dxmt/src/dxmt/dxmt_presenter.cpp', 'dxmt/src/dxmt/dxmt_presenter.hpp',
    'madeira-d3d12/src/pe/madeira_d3d12.c',
    'wine/dlls/mmdevapi/client.c', 'wine/dlls/mmdevapi/devenum.c',
}

def require(ok, reason):
    if not ok:
        raise SystemExit(reason)

def hash_file(path):
    if not path.exists(): return None
    digest = hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda: f.read(64 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()

def run(*args, env=None):
    subprocess.run([sys.executable, '-B', *args], check=True, env=env)

def verify(native, entries, stage):
    for key, expected in entries.items():
        target = native / key
        require(target.resolve().is_relative_to(native) and not target.is_symlink(), 'Unsupported path ' + key)
        require(hash_file(target) == expected[stage], stage + ' mismatch in ' + key)

def apply_media(native, env):
    folder = rt / 'Media'
    entries = json.loads((folder / 'changes.json').read_bytes())
    patch = folder / 'Changes.patch'
    affected = subprocess.check_output(['git','apply','--numstat','-z',patch],cwd=native,env=env)
    paths = [line.split(b'\t',2)[-1].decode() for line in affected.split(b'\0') if line]
    require(set(entries) == MEDIA_SOURCES and sorted(paths) == sorted(entries),
            'Media overlay must only touch sources rebuilt by the device pipeline')
    verify(native,entries,'before')
    subprocess.run(['git','apply','--whitespace=nowarn',patch],check=True,cwd=native,env=env)
    verify(native,entries,'after')
    media = native / 'iDeckMedia'
    media.mkdir()
    for src in folder.glob('*.h'):
        shutil.copyfile(src,media/src.name)

def apply_recordings(native, env):
    # bridge.sh builds this PE from source on every device build. Apply after
    # the verified media overlay, before either recorder layout is selected.
    patch = rt / 'Graphics/Recordings.patch'
    target = b'madeira-d3d12/src/pe/madeira_d3d12.c'
    stat = subprocess.check_output(['git','apply','--numstat','-z',patch], cwd=native, env=env)
    require(stat.split(b'\t', 2)[-1] == target + b'\0', 'Unexpected command recorder target')
    subprocess.run(['git','apply','--whitespace=error',patch], check=True, cwd=native, env=env)

def apply_graphics_opts(native, env):
    # Unified graphics optimization stack applied after XeSS/Depth.patch and
    # before compact 96 B command-record lowering:
    #   1. OptArchive.patch       (Metal 4 chunked archive + bounded LRU g_libshare)
    #   2. OptD3D12CPU.patch      (ResetWait, residency, fence-chain, RT compress, PSO trials)
    #   3. OptMetal4.patch        (Metal 4 execution/sync backend on iOS/macOS 26+)
    #   4. OptD3D12Deep.patch     (D3D12 deep memory/TBDR/CPU hot-path opts)
    #   5. OptD3D12Wave9.patch    (Wave 9 D3D12 memoryless fixes, M4-4 rp_carry, PFV-1B lazy)
    #   6. OptD3D12Wave10.patch   (Wave 10 D3D12/Metal 4 hardening + F1-1/F2-3/F3-1/F4-1/F4-2)
    #   7. OptD3D12Wave11.patch   (Wave 11 RT-1 exec_dispatch SetPSO fix)
    #   8. OptMetal4UnixDeep.patch (MadeiraCtl op 60/61/62 + MetalFX/split-lock hooks)
    #   9. OptMetal4UnixWave10.patch (Wave 10 FrameGen/pressure/scn hardening)
    #  10. OptMetal4UnixWave12.patch (Wave 12 FrameGen fg_flow_tgsm TGSM acceleration)
    #  11. OptDXMT.patch          (DXMT GPU timestamps, RingBump, TBDR, archive hooks)
    #  12. OptDXMTWave9.patch     (Wave 9 X32_Stencil8 fix, clear TG, DynamicBuffer trimAll)
    #  13. OptDXMTWave10.patch    (Wave 10 DXMT iterator/debug-layer/fusion hardening)
    #  14. OptPresenterWave8.patch (Wave 8 presenter optimizations)
    winemetal = native / 'dxmt/src/winemetal/unix'
    pe = native / 'madeira-d3d12/src/pe'
    for dst_dir, name in (
        (winemetal, 'DeckPipelineArchive.h'),
        (winemetal, 'DeckMetal4Backend.h'),
        (pe, 'DeckResetWait.h'),
        (pe, 'DeckM4Lifetime.h'),
    ):
        header = rt / 'Graphics' / name
        target = dst_dir / name
        require(not target.exists() and not target.is_symlink(), 'Conflicting graphics opt header ' + name)
        shutil.copyfile(header, target)

    def apply_checked(name, check_paths):
        patch = rt / 'Graphics' / name
        affected = subprocess.check_output(['git', 'apply', '--numstat', '-z', patch], cwd=native, env=env)
        paths = [line.split(b'\t', 2)[-1].decode() for line in affected.split(b'\0') if line]
        require(paths and check_paths(paths), 'Unexpected graphics opt target in ' + name)
        subprocess.run(['git', 'apply', '--whitespace=error', patch], check=True, cwd=native, env=env)

    apply_checked('OptArchive.patch',
                  lambda ps: set(ps) == {'dxmt/src/winemetal/unix/winemetal_unix.c',
                                         'madeira-d3d12/src/pe/madeira_d3d12.c'})
    apply_checked('OptD3D12CPU.patch',
                  lambda ps: set(ps) == {'madeira-d3d12/src/pe/madeira_d3d12.c'})
    apply_checked('OptMetal4.patch',
                  lambda ps: set(ps) == {'dxmt/src/winemetal/unix/winemetal_unix.c',
                                         'madeira-d3d12/src/pe/madeira_d3d12.c'})
    apply_checked('OptD3D12Deep.patch',
                  lambda ps: set(ps) == {'madeira-d3d12/src/pe/madeira_d3d12.c'})
    apply_checked('OptD3D12Wave9.patch',
                  lambda ps: set(ps) == {'madeira-d3d12/src/pe/madeira_d3d12.c'})
    apply_checked('OptD3D12Wave10.patch',
                  lambda ps: set(ps) == {'madeira-d3d12/src/pe/madeira_d3d12.c'})
    apply_checked('OptD3D12Wave11.patch',
                  lambda ps: set(ps) == {'madeira-d3d12/src/pe/madeira_d3d12.c'})
    apply_checked('OptMetal4UnixDeep.patch',
                  lambda ps: set(ps) == {'dxmt/src/winemetal/unix/winemetal_unix.c'})
    apply_checked('OptMetal4UnixWave10.patch',
                  lambda ps: set(ps) == {'dxmt/src/winemetal/unix/winemetal_unix.c'})
    apply_checked('OptMetal4UnixWave12.patch',
                  lambda ps: set(ps) == {'dxmt/src/winemetal/unix/winemetal_unix.c'})
    apply_checked('OptDXMT.patch',
                  lambda ps: all(p.startswith(('dxmt/src/d3d11/', 'dxmt/src/dxmt/'))
                                 and p != 'dxmt/src/dxmt/dxmt_presenter.cpp' for p in ps))
    apply_checked('OptDXMTWave9.patch',
                  lambda ps: all(p.startswith(('dxmt/src/dxmt/', 'dxmt/src/d3d11/'))
                                 and p != 'dxmt/src/dxmt/dxmt_presenter.cpp' for p in ps))
    apply_checked('OptDXMTWave10.patch',
                  lambda ps: set(ps) == {
                      'dxmt/src/d3d11/d3d11_context_def.cpp',
                      'dxmt/src/dxmt/dxmt_context.cpp',
                      'dxmt/src/dxmt/dxmt_texture.hpp',
                      'dxmt/src/dxmt/dxmt_texture.cpp',
                      'dxmt/src/dxmt/dxmt_command.cpp',
                  })
    apply_checked('OptPresenterWave8.patch',
                  lambda ps: ps == ['dxmt/src/dxmt/dxmt_presenter.cpp'])

def apply_wave8_runtime(native, env):
    # Non-graphics Wave 8 runtime optimizations applied after verify('after'),
    # apply_media, brand_copy, and graphics opts (keeps engine.lock.json intact).
    def apply_checked(patch, check_paths):
        affected = subprocess.check_output(['git', 'apply', '--numstat', '-z', patch], cwd=native, env=env)
        paths = [line.split(b'\t', 2)[-1].decode() for line in affected.split(b'\0') if line]
        require(paths and check_paths(paths), 'Unexpected Wave 8 patch target in ' + str(patch))
        subprocess.run(['git', 'apply', '--whitespace=error', patch], check=True, cwd=native, env=env)

    app_allowed = {
        'app/Madeira/MemoryPool.m',
        'app/Madeira/BCDPostFXEngine.m',
        'app/Madeira/LogPattern.swift',
        'app/Madeira/LogTail.swift',
        'app/Madeira/LogStore.swift',
        'app/Madeira/BCDHUDCore.swift',
        'app/Madeira/BCDHUDView.swift',
        'app/Madeira/ConfigCatalog.generated.swift',
        'app/Madeira/Winios/Winios.m',
        'app/Madeira/WineProcessBridge.m',
    }
    apply_checked(rt / 'Launch/Wave8Virtual.patch',
                  lambda ps: ps == ['build/ntdll-unix/virtual_ios.c'])
    apply_checked(rt / 'Media/Wave8Audio.patch',
                  lambda ps: ps == ['build/ntdll-unix/audio_null_ios.c'])
    apply_checked(rt / 'Launch/Wave8App.patch',
                  lambda ps: set(ps) <= app_allowed)

def apply_wave9_runtime(native, env):
    # Wave 9 app-side cleanup applied after apply_wave8_runtime (keeps engine.lock.json intact).
    patch = rt / 'Launch/Wave9App.patch'
    affected = subprocess.check_output(['git', 'apply', '--numstat', '-z', patch], cwd=native, env=env)
    paths = [line.split(b'\t', 2)[-1].decode() for line in affected.split(b'\0') if line]
    require(paths and set(paths) == {'app/Madeira/BCDHUDLive.swift'},
            'Unexpected Wave 9 patch target in ' + str(patch))
    subprocess.run(['git', 'apply', '--whitespace=error', patch], check=True, cwd=native, env=env)

def apply_wave10_runtime(native, env):
    # Wave 10 Virtual/Audio/App hardening applied after apply_wave9_runtime (keeps engine.lock.json intact).
    def apply_checked(patch, check_paths):
        affected = subprocess.check_output(['git', 'apply', '--numstat', '-z', patch], cwd=native, env=env)
        paths = [line.split(b'\t', 2)[-1].decode() for line in affected.split(b'\0') if line]
        require(paths and check_paths(paths), 'Unexpected Wave 10 patch target in ' + str(patch))
        subprocess.run(['git', 'apply', '--whitespace=error', patch], check=True, cwd=native, env=env)

    app_allowed = {
        'app/Madeira/BCDHUDCore.swift',
        'app/Madeira/BCDPostFXEngine.m',
        'app/Madeira/LogStore.swift',
        'app/Madeira/LogTail.swift',
        'app/Madeira/MemoryPool.m',
        'app/Madeira/WineProcessBridge.m',
        'app/Madeira/Winios/Winios.m',
    }
    apply_checked(rt / 'Launch/Wave10Virtual.patch',
                  lambda ps: ps == ['build/ntdll-unix/virtual_ios.c'])
    apply_checked(rt / 'Media/Wave10Audio.patch',
                  lambda ps: ps == ['build/ntdll-unix/audio_null_ios.c'])
    apply_checked(rt / 'Launch/Wave10App.patch',
                  lambda ps: set(ps) == app_allowed)

def apply_wine_host(native, env):
    # virtual.sh replaces both objects in the restored archive. These patches
    # need Wave 8's alias bounds and the per-thread StoreRetry fields.
    signal = 'build/ntdll-unix/signal_arm64_ios.c'
    fixtures = ['tests/host/check-' + name + '.py' for name in
                ('alias-release', 'anon-adjacent', 'lean-diag', 'pool-low-images', 'self-write')]
    for name, expected in (
        ('JITAliasSlots.patch', ['build/ntdll-unix/virtual_ios.c']),
        ('FaultState.patch', [signal]),
        ('WineReturnTrace.patch', ['app/Madeira/BCDSettingsLive.swift', signal]),
        ('WineHostChecks.patch', fixtures),
    ):
        patch = rt / 'Launch' / name
        stats = subprocess.check_output(['git', 'apply', '--numstat', '-z', patch], cwd=native, env=env)
        paths = [row.split(b'\t', 2)[-1].decode() for row in stats.split(b'\0') if row]
        require(sorted(paths) == expected, 'Unexpected Wine host patch target in ' + name)
        subprocess.run(['git', 'apply', '--whitespace=error', patch], check=True, cwd=native, env=env)


def apply_wave13_stabilize(native, env):
    # Wave 13 (PR #10) commercial-game stabilization: opt-in Metal 4 / m4-rp-carry
    # defaults, f6-compute-open=1 restoration, two-phase M4->M3 sync, f6_npend
    # cleanup, async MTL4CommitFeedback circuit breaker, native M4 timestamps,
    # per-reason switch telemetry, and FX_TEMPORAL mask/subrect equivalence.
    def apply_checked(patch, check_paths):
        affected = subprocess.check_output(['git', 'apply', '--numstat', '-z', patch], cwd=native, env=env)
        paths = [line.split(b'\t', 2)[-1].decode() for line in affected.split(b'\0') if line]
        require(paths and check_paths(paths), 'Unexpected Wave 13 patch target in ' + str(patch))
        subprocess.run(['git', 'apply', '--whitespace=error', patch], check=True, cwd=native, env=env)

    apply_checked(rt / 'Graphics/OptD3D12Wave13.patch',
                  lambda ps: set(ps) == {'madeira-d3d12/src/pe/madeira_d3d12.c'})
    apply_checked(rt / 'Graphics/OptMetal4UnixWave13.patch',
                  lambda ps: set(ps) == {'dxmt/src/winemetal/unix/winemetal_unix.c'})
    apply_checked(rt / 'Launch/Wave13App.patch',
                  lambda ps: set(ps) == {
                      'app/Madeira/BCDSettingsAll.swift',
                      'app/Madeira/BCDSettingsLive.swift',
                      'app/Madeira/BCDSettingsSections.swift',
                      'app/Madeira/ConfigCatalog.generated.swift',
                  })

def apply_cleanroom_overrides(native, env):
    # Replace the three un-excepted GPL-3.0 upstream portions with GeekerwanLab's
    # clean-room GPL-3.0-or-later + Madeira Converter Exception implementations.
    clean = rt / 'Launch/CleanRoom'
    for rel, name in (
        ('app/Madeira/BCDEpic/EpicCloudSaves.swift', 'EpicCloudSaves.swift'),
        ('app/Madeira/BCDGOG/BCDGOGContentV1.swift', 'BCDGOGContentV1.swift'),
    ):
        dst = native / rel
        require(dst.is_file() and not dst.is_symlink(), 'Unexpected clean-room override target ' + rel)
        shutil.copyfile(clean / name, dst)
    patch = clean / 'BCDSettingsSections.cleanroom.patch'
    affected = subprocess.check_output(['git', 'apply', '--numstat', '-z', patch], cwd=native, env=env)
    paths = [line.split(b'\t', 2)[-1].decode() for line in affected.split(b'\0') if line]
    require(paths == ['app/Madeira/BCDSettingsSections.swift'], 'Unexpected clean-room patch target')
    subprocess.run(['git', 'apply', '--whitespace=error', patch], check=True, cwd=native, env=env)


def install_stack_watch(app):
    # Keep the independent main-thread stall report and the existing timer.
    source = app / 'Winios/Winios.m'
    header = source.with_name('DeckStackWatch.h')
    text = source.read_text()
    include = '#include "Winios.h"'
    old = 'dispatch_source_set_event_handler(stack_timer, ^{ ios_dump_all_thread_stacks(); });'
    new = '''dispatch_source_set_event_handler(stack_timer, ^{
            if (ideck_needs_thread_dump(wfz_bg_now, madeira_get_diag_enabled(), bcd_frame_now_ticks()))
                ios_dump_all_thread_stacks();
        });'''
    require(not header.exists() and text.count(include) == text.count(old) == 1,
            'Unexpected compositor stack timer')
    shutil.copyfile(rt / 'Launch' / header.name, header)
    source.write_text(text.replace(include, include + '\n#include "DeckStackWatch.h"').replace(old, new))

def install_nfs_window(app):
    # App-side compositor only. Keep the prebuilt Wine libraries intact.
    source = app / 'Winios/Winios.m'
    header = source.with_name('DeckNFSWindow.h')
    require(not source.is_symlink() and not header.exists() and not header.is_symlink(),
            'Unexpected NFS window inputs')
    text = source.read_text()
    for before, after in (
        ('extern int winios_drv_foreground_if_owner(HWND hwnd);',
         'extern int winios_drv_foreground_if_owner(HWND hwnd);\n#include "DeckNFSWindow.h"'),
        ('void winios_session_reset(void) {', 'void winios_session_reset(void) {\n    deck_nfs_reset();'),
        ('void winios_pDestroyWindow(HWND hwnd) {',
         'void winios_pDestroyWindow(HWND hwnd) {\n    deck_nfs_destroy(hwnd);'),
        ('    winios_census_note_frame(hwnd, x, y, w, h, visible);',
         '    winios_census_note_frame(hwnd, x, y, w, h, visible);\n'
         '    deck_nfs_frame(hwnd, x, y, w, h, visible);'),
        ('    return [super nextDrawable];',
         '    id<CAMetalDrawable> frame = [super nextDrawable];\n'
         '    if (frame && __atomic_load_n(&_windowHidden, __ATOMIC_RELAXED))\n'
         '        deck_nfs_drawable(self.madeiraHwnd);\n'
         '    return frame;'),
        ('BOOL winios_pProcessEvents(DWORD mask) {',
         'BOOL winios_pProcessEvents(DWORD mask) {\n    deck_nfs_poll();'),
    ):
        require(text.count(before) == 1, 'Unexpected NFS window hook ' + before)
        text = text.replace(before, after)
    shutil.copyfile(rt / 'Launch' / header.name, header)
    source.write_text(text)

def restore_ea_pool_test(native):
    # Extend the upstream fixture's exact list of gated Wine hooks for
    # the paired browser's address report, V8 reservation and Oilpan free.
    test = native / 'tests/host/check-ea-cef.py'
    text = test.read_text()
    marker = "    'if (ea && ios_ea_slot_busy( slot, off )) continue;',\n"
    before = "    'int ea = ios_ea_cef_app();',\n    'if (ea == 1 && ios_ea_route("
    info = ("    'static int ios_ea_v8_owner(void);',\n"
            "    'if (!wow64 && ios_sc_layout_mode == 2 && !ios_user_va_cap_bytes() && ios_ea_v8_owner())',\n")
    gate = ("    'limit_low, limit_high, align, attributes, 1 ) && ios_ea_v8_owner();',\n"
            "    'if (base == addr && ios_ea_release_cage( base, &ea_status ))',\n")
    count = 'exactly six lines that name the EA code'
    require(text.count(marker) == text.count(before) == text.count(count) == 1, 'Unexpected EA CEF hook list')
    text = text.replace(before, info + before).replace(marker, marker + gate)
    test.write_text(text.replace(count, count.replace('six', 'ten')))

def restore_pad_output_test(native):
    # project.py writes an XML plist, so the OpenStep comments checked by the
    # upstream fixture disappear. Check the actual app target and source phase.
    test = native / 'tests/host/check-pad-output.py'
    text = test.read_text()
    old = """need(proj.count('PadOutput.m in Sources') == 2, 'PadOutput.m must be a build file and in the Sources phase')
need('path = PadOutput.m;' in proj and 'path = PadOutput.h;' in proj, 'PadOutput file references missing')"""
    require(text.count(old) == 1, 'Unexpected pad output project check')
    test.write_text(text.replace(old, """import plistlib
objects = plistlib.loads(proj.encode())['objects']
target, = [v for v in objects.values() if v['isa'] == 'PBXNativeTarget' and v['name'] == 'Madeira']
phase, = [objects[k] for k in target['buildPhases'] if objects[k]['isa'] == 'PBXSourcesBuildPhase']
refs = {k: v.get('path') for k, v in objects.items() if v['isa'] == 'PBXFileReference'}
sources = [refs[objects[k]['fileRef']] for k in phase['files']]
need(sources.count('PadOutput.m') == 1, 'PadOutput.m must be compiled once in the app target')
need('PadOutput.h' in refs.values(), 'PadOutput.h file reference missing')"""))

def restore_touch_input_test(native):
    # Like PadOutput, these files lose their OpenStep project comments.
    # Keep the original licence and behaviour checks and verify the real
    # target, including all three shared touch profile files.
    test = native / 'tests/host/check-bcd-turbo.py'
    text = test.read_text()
    old = """for name in PLAIN + VIEWS + LIVE:
    check(project.count(f"/* {name} in Sources */") == 2 and project.count(f"path = {name};") == 1, f"{name} is built by the Xcode project")"""
    require(text.count(old) == 1, 'Unexpected turbo input project check')
    test.write_text(text.replace(old, """# GLaDiOS stores its app target in an XML plist.
import plistlib
objects = plistlib.loads(project.encode())['objects']
target, = [v for v in objects.values() if v['isa'] == 'PBXNativeTarget' and v['name'] == 'Madeira']
phase, = [objects[k] for k in target['buildPhases'] if objects[k]['isa'] == 'PBXSourcesBuildPhase']
refs = {k: v.get('path') for k, v in objects.items() if v['isa'] == 'PBXFileReference'}
sources = [refs[objects[k]['fileRef']] for k in phase['files']]
shared = ['Core/DeckPointer.swift', 'App/Integration/DeckPointerInput.swift', 'App/Views/DeckPointerSettings.swift']
for name in PLAIN + VIEWS + LIVE + ['BCDInputActions.swift'] + shared:
    check(list(refs.values()).count(name) == 1 and sources.count(name) == 1, f'{name} is compiled once in the app target')"""))

def restore_hot_page_test(native):
    # The bundled host fixture extracts the tracker but omits the page mask
    # used by this version of IsHotSMCPage. Include its non-iOS implementation.
    test = native / 'tests/host/check-fex-hot-smc-pages.py'
    text = test.read_text()
    marker = 'namespace FEX::Windows {\nclass InvalidationTracker {'
    require(text.count(marker) == 1, 'Unexpected FEX tracker harness')
    tracker = (native / 'FEX/Source/Windows/Common/InvalidationTracker.cpp').read_text()
    signature = 'static uint64_t SMCGranuleMask() {'
    start = tracker.index('#else\n' + signature) + len('#else\n')
    helper = tracker[start:tracker.index('\n}', start) + 2]
    test.write_text(text.replace(marker, 'namespace FEX::Windows {\n' + helper + '\nclass InvalidationTracker {'))

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('stock', type=Path, help='Unmodified BCD 0.1.1023 source')
    parser.add_argument('output',type=Path,help='New directory outside stock and this project')
    parser.add_argument('--compact-recorder', action='store_true', help='Enable 96 byte CPU-side command records (now default)')
    parser.add_argument('--legacy-recorder', action='store_true', help='Fallback to legacy 160 byte CPU-side command records')
    parser.add_argument('--archive',type=Path,help='Also check the original BCD source archive')
    import rdr2_runtime
    parser.add_argument('--cache', type=Path, default=rdr2_runtime.fetch_inputs.CACHE)
    parser.add_argument('--offline', action='store_true', help='仅从缓存读取依赖。 Use only cached releases.')
    opts = parser.parse_args()
    stock = opts.stock.resolve(strict=True)
    output = opts.output.resolve()
    require(sys.flags.optimize == 0, 'Use Python without -O')
    require(not opts.output.is_symlink() and not output.exists() and output.parent.is_dir(), 'Choose a new destination')
    require(not output.is_relative_to(stock) and not output.is_relative_to(project), 'Use a separate destination')
    runtime = rdr2_runtime.resolve(opts.cache, opts.offline, rdr2_runtime.locked())
    changes = json.loads((rt/'changes.json').read_bytes())
    with tempfile.TemporaryDirectory(prefix='gladios-build-',dir=output.parent) as tmp:
        tmp = Path(tmp).resolve()
        native = tmp / 'native'
        args = ['--archive',opts.archive] if opts.archive else []
        run(rt/'Base/apply_source.py',stock,'--copy-to',native,*args)
        verify(native,changes,'before')
        env = dict(os.environ,GIT_CEILING_DIRECTORIES=str(tmp))
        for name in ('Steam','Launch','Graphics'):
            subprocess.run(['git','apply','--whitespace=nowarn',rt/name/'Changes.patch'],check=True,cwd=native,
                env=env)
        verify(native,changes,'after')
        apply_media(native,env)
        apply_recordings(native,env)
        # The device build replaces signal_arm64.o from this source after
        # installing the pinned archive. Never modify a cached input in place.
        subprocess.run(['git','apply','--whitespace=error',rt/'Launch'/'StoreRetry.patch',
                        rt/'Launch'/'PrivateRelease.patch',rt/'Launch'/'PrivateReleaseHost.patch',
                        rt/'Launch'/'FXLinks.patch',rt/'Launch'/'GPUTimestamps.patch',
                        rt/'Launch'/'KMTPath.patch',rt/'Launch'/'StartMenuBrand.patch'],
                       check=True,cwd=native,env=env)
        import kosmickrisp
        kosmickrisp.install_series(native)
        restore_ea_pool_test(native)
        restore_pad_output_test(native)
        restore_touch_input_test(native)
        restore_hot_page_test(native)
        app = native/'app/Madeira'
        adapted = tmp/'ui'
        adapted.mkdir()
        run(tools/'integrate.py','--base',app,'--to',adapted)
        for src in adapted.rglob('*.swift'):
            target = app/src.relative_to(adapted)
            require(target.is_file() and not target.is_symlink(),'Unexpected Swift file')
            shutil.copyfile(src,target)
        import gamepad
        gamepad.install_native(app)
        shutil.copyfile(rt / 'MacLab/DeckInput.h', app / 'DeckInput.h')
        with (app / 'Madeira-Bridging-Header.h').open('a') as header:
            header.write('\n#import "DeckInput.h"\n')
        import steam_runtime
        steam_runtime.install(app, rt / 'Launch')
        import game_files
        game_files.install_native(app)
        install_stack_watch(app)
        install_nfs_window(app)
        import stores
        stores.finish_staging(app)
        import branding
        branding.prepare_targets(app.parent)
        import brand_copy
        brand_copy.apply(app)
        import brand_windows
        brand_windows.prepare(native)
        pe = native/'madeira-d3d12/src/pe'
        fx = rt/'Graphics/MetalFX'
        for src in fx.glob('*.h'):
            require(not (pe/src.name).exists(), 'Conflicting header')
            shutil.copyfile(src,pe/src.name)
        # This component is built from source for the current checkout, like
        # the other Wine overlay units. The locked NGX binary is unchanged.
        bindings = pe / 'fx_xess_bindings.h'
        require(not bindings.exists() and not bindings.is_symlink(), 'Conflicting XeSS bindings header')
        shutil.copyfile(rt / 'XeSS/fx_xess_bindings.h', bindings)
        for series in ('Runtime.patch', 'Depth.patch'):
            subprocess.run(['git','apply','--whitespace=error',rt/'XeSS'/series],
                           check=True,cwd=native,env=env)
        apply_graphics_opts(native, env)
        subprocess.run(['git','apply','--whitespace=error',rt/'XeSS'/'Bindings.patch'],
                       check=True,cwd=native,env=env)
        apply_wave8_runtime(native, env)
        apply_wave9_runtime(native, env)
        apply_wave10_runtime(native, env)
        apply_wave13_stabilize(native, env)
        apply_wine_host(native, env)
        apply_cleanroom_overrides(native, env)
        from options import install_fex_defaults
        install_fex_defaults(app)
        if not opts.legacy_recorder:
            target = tmp/'recorder'
            run(tools/'commands.py','--source',pe,'--out',target)
            for name in ('madeira_d3d12.c','DeckCommands.h','fx_encode.h','fx_record.h'):
                shutil.copyfile(target/name,pe/name)
        shutil.copytree(fx,native/'iDeckBridge')
        run(tools/'project.py', env=dict(os.environ, IDECK_STOCK=str(stock), IDECK_NATIVE=str(native),
                                         _IDECK_FINAL_NATIVE=str(output)))
        # project.py normalizes brand references in the restored Swift sources.
        rdr2_runtime.install(native, env, runtime)
        # The reviewed BCD adapter also touches SteamOwnedLibrary. Apply the
        # launcher extension to the verified result, never to its preimage.
        import fm27_steam
        fm27_steam.install(app)
        subprocess.run(['bash',tools/'assets.sh','--catalog-only',app/'Assets.xcassets'],check=True)
        shutil.copytree(project/'Assets/AppIcon.icon',native/'app/AppIcon.icon')
        require(not output.exists() and not output.is_symlink(),'Destination appeared')
        native.rename(output)
    print('Verified',len(changes),'base and',len(MEDIA_SOURCES),'media overlay inputs and results. Source project:',output)

if __name__ == '__main__':
    main()
