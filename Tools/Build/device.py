#!/usr/bin/env python3
"""Build a neutral iOS device IPA from the current checkout and pinned inputs."""
import argparse
import hashlib
import os
from pathlib import Path
import platform
import re
import runpy
import shutil
import subprocess
import sys
import tempfile
import zipfile

import app_version
import branding
import brand_windows
import engine_cache
import fetch_inputs
import game_files
import kosmickrisp
import media_audio
import media_bridge
import msc_pkg
import rdr2_fex
import rdr2_runtime
import tunnel
import translator
import universal as u
from device_check import Problem
from device_framework import compile_chinese
from gladios_views import link
from locale_resources import compile_locale
from options import compile_options

TOOLS = Path(__file__).resolve().parent
ROOT = TOOLS.parents[1]
CACHE = fetch_inputs.CACHE
PRODUCTS = 'Build/Release-iphoneos'
MAC_BUILD = ROOT / 'Tools/MacLab/product.py'


def run(*args, **kwargs):
    subprocess.run(args, check=True, **kwargs)


def install_pipeline_trial(native):
    """Apply to a freshly restored PE source, before adding any frame timers."""
    pe_c = Path(native) / 'madeira-d3d12/src/pe/madeira_d3d12.c'
    if pe_c.is_file() and 'deck_record_ahead' in pe_c.read_text():
        return
    patch = TOOLS.parent / 'Diagnostics' / 'PSOTrial.patch'
    changes = subprocess.check_output(['git', 'apply', '--numstat', patch], cwd=native, text=True)
    if not re.fullmatch(r'\d+\t\d+\tmadeira-d3d12/src/pe/madeira_d3d12\.c\n', changes):
        raise ValueError('管线实验补丁只能修改 D3D12 的 PE 源码。')
    run('git', 'apply', '--whitespace=error', patch, cwd=native)


def configure():
    if not __debug__ or platform.system() != 'Darwin' or platform.machine() != 'arm64':
        raise ValueError('请在 Apple 芯片 Mac 上使用原生 Python 3.9+，不要启用 -O。')
    if 'DEVELOPER_DIR' not in os.environ:
        for candidate in (Path('/Applications/Xcode27.app/Contents/Developer'),
                          Path('/Applications/Xcode.app/Contents/Developer')):
            if candidate.is_dir():
                os.environ['DEVELOPER_DIR'] = str(candidate)
                break
    sdk = subprocess.check_output(['xcrun', '--sdk', 'iphoneos', '--show-sdk-version'], text=True)
    if sdk.split('.')[0] != '27':
        raise ValueError('请用 DEVELOPER_DIR 指向完整的 Xcode 27。')
    print('iPhoneOS SDK', sdk.strip(), flush=True)


def compile_target(project, target, out):
    print('编译', target, flush=True)
    run('xcodebuild', '-quiet', '-project', project, '-target', target,
        '-configuration', 'Release', '-sdk', 'iphoneos', '-jobs', '6',
        'ARCHS=arm64', 'CODE_SIGNING_ALLOWED=NO', 'CODE_SIGNING_REQUIRED=NO',
        'SKIP_INSTALL=YES', 'OBJROOT=' + str(out / 'obj'), 'SYMROOT=' + str(out / 'Build'),
        'SHARED_PRECOMPS_DIR=' + str(out / 'pch'), 'CLANG_MODULE_CACHE_PATH=' + str(out / 'modules'),
        'SWIFT_MODULE_CACHE_PATH=' + str(out / 'modules'), 'build', cwd=project.parent)
    return out / PRODUCTS


def compile_host(work, archive, engine, toolchain, bison, *, cache=CACHE, rdr2=False, ngx_probe=False, fx_probe=False, reuse_release_assets=False):
    native = work / 'native'
    run('/usr/bin/tar', '-xJf', archive, '-C', work)
    run(sys.executable, '-B', TOOLS / 'restore.py', work / 'bcd-0.1.1023', native,
        '--archive', archive, '--cache', cache, '--offline', env=dict(os.environ, IDECK_BUILD_ROOT=str(work)))
    engine_cache.install(engine, native)
    run('bash', TOOLS / 'virtual.sh', native)
    run('bash', TOOLS / 'media_native.sh', native)
    # Reuse the pinned Wine host tools and generated headers from the audio
    # build for the adapter registry queries in the iOS host.
    run('/usr/bin/tar', '-xJf', toolchain, '-C', work)
    media_audio.build(native, work / fetch_inputs.MINGW_DIR / 'bin', bison, work / 'audio', host_only=reuse_release_assets)
    run('bash', TOOLS / 'kmt_native.sh', native)
    run('bash', TOOLS / 'wine_units.sh', native, 'loader')
    if rdr2:
        # The engine contains the old process.o. A source-only check would
        # miss it. Rebuild and read back the replacement beside loader.o.
        run('bash', TOOLS / 'wine_units.sh', native, 'process')
    if fx_probe or ngx_probe:
        run('git', 'apply', '--whitespace=error', TOOLS.parent / 'Diagnostics' / 'FXProbe.patch', cwd=native)
    if ngx_probe:
        patch = TOOLS.parent / 'Diagnostics' / 'NGXProbe.patch'
        files = subprocess.check_output(['git', 'apply', '--numstat', patch], cwd=native, text=True)
        if [f.split('\t')[-1] for f in files.splitlines()] != ['wine/dlls/ntdll/unix/file.c']:
            raise ValueError('NGX 诊断补丁清单不匹配。')
        run('git', 'apply', '--whitespace=error', patch, cwd=native)
        run('bash', TOOLS / 'wine_units.sh', native, 'file')
    app = native / 'app'
    run(sys.executable, '-B', native / 'tools/stikjit-interface-compat.py',
        app / 'Frameworks/StikJIT.xcframework')
    if not reuse_release_assets:
        run('bash', TOOLS / 'assets.sh', env=dict(os.environ, IDECK_WORK=str(work)))
    if reuse_release_assets and subprocess.check_output(
            ['xcrun', '--sdk', 'iphoneos', '--show-sdk-version'], text=True).startswith('26.'):
        # Scene accessories were introduced in SDK 27. The release still
        # contains the Info.plist configuration for older external displays.
        # Exclude only the new registration bridge in this temporary project.
        output = app / 'Madeira/BCDTVOutput.swift'
        main = app / 'Madeira/MadeiraApp.swift'
        bridge = 'struct BCDTVAccessoryBridge: UIViewControllerRepresentable {'
        use = '.background(BCDTVAccessoryBridge())'
        if output.read_text().count(bridge) != 1 or main.read_text().count(use) != 1:
            raise ValueError('Unexpected iOS 27 scene accessory source')
        output.write_text(output.read_text().replace(bridge, '#if false\n' + bridge) + '\n#endif\n')
        main.write_text(main.read_text().replace(use, ''))
    products = compile_target(app / 'Madeira.xcodeproj', 'Madeira', work)
    return products / 'Madeira.app/Madeira'


def compile_provider(work, info):
    folder = work / 'tunnel'
    folder.mkdir()
    project, name, _ = tunnel.project(folder, u.BASE, '', True,
                                      info['CFBundleShortVersionString'], info['CFBundleVersion'])
    provider = compile_target(project, name, folder) / u.TUNNEL
    if u.read(provider / 'Info.plist')['CFBundleIdentifier'] != u.BASE + u.EXTENSIONS[u.TUNNEL]:
        raise ValueError('Unexpected packet tunnel identifier')
    shutil.copyfile(tunnel.EXT / 'LocalDevVPN-LICENSE.txt', provider / 'LocalDevVPN-LICENSE.txt')
    return provider


def stage_jit_helper(work, app, native=None):
    """Use the matching Swift helper, keeping the template extension identity."""
    name = 'MadeiraJITHelper'
    target = app / 'PlugIns' / (name + '.appex')
    project = (native or work / 'native') / 'app/Madeira.xcodeproj'
    built = compile_target(project, name, work) / target.name
    before, after = (u.read(folder / 'Info.plist') for folder in (target, built))
    for field in ('CFBundleExecutable', 'NSExtension', 'MinimumOSVersion', 'CFBundleVersion',
                  'CFBundleShortVersionString'):
        if before[field] != after[field]:
            raise ValueError('Unexpected JIT helper change: ' + field)
    if after['CFBundleDisplayName'] != branding.HELPERS[name] or after['CFBundleExecutable'] != name:
        raise ValueError('Unexpected JIT helper identity')

    def dependencies(file):
        return {line.strip().split(' (')[0] for line in
                subprocess.check_output(['xcrun', 'otool', '-L', file], text=True).splitlines()[1:]}
    if dependencies(target / name) != dependencies(built / name):
        raise ValueError('JIT helper dependencies changed')
    shutil.copyfile(built / name, target / name)
    u.trim_our_build(target / name, work)


def replace_host(work, host, app):
    def exports(path):
        return set(u.call('nm', '-gjU', path).splitlines())

    target = app / 'Madeira'
    existing = exports(target)
    if not existing or exports(host) != existing:
        raise ValueError('Host exports differ from the iv runtime')
    data = host.read_bytes()
    required = (b'IDeckEngineStartup', b'ideck.collections.v1', b'Includes work from BCD by thebcd69',
                b'[steam-zh]', b'[steam-net]', b'ContentServerDirectory.GetServersForSteamPipe#1',
                b'[fx-path] NGX service parameters supplied',
                b'[fx-metal]', b'ea968d228a68b060', b'[iDeck] Spatial Mixer unavailable',
                b'HDR10MetadataWithDisplayInfo:contentInfo:opticalOutputScale:',
                b'DeckMacRun', b'DeckMacSession')
    banned = (b'DeckFixtures', b'DeckOpenID', b'deck.preview.', b'DeckFXCustom',
              b'BCD_LOCAL_TITLE_TEST', b'BCDProbeSearch', b'PadFocusProof19')
    if not all(token in data for token in required) or any(token in data for token in banned):
        raise ValueError('Expected a daily GLaDiOS host compatible with the iv graphics runtime')
    copy = work / 'LocalTest'
    shutil.copyfile(host, copy)
    link(copy)
    copy.replace(target)
    u.trim_our_build(target, work)
    if exports(target) != existing:
        raise ValueError('Host exports changed during packaging')


def compile_media(work, app, tag):
    print('编译 DXGI、D3D11 和 D3D12', flush=True)
    tools = work / fetch_inputs.MINGW_DIR / 'bin'
    graphics = work / 'graphics'
    run('bash', TOOLS / 'bridge.sh', work / 'native', work / 'bcd-0.1.1023', app, tools, graphics,
        env=dict(os.environ, IDECK_BUILD=tag))
    # Source-only Wine PE builtin. Only the XeSS SR session selects it.
    xess = app / 'BCDMetalFX/libxess.dll'
    if xess.exists() or xess.is_symlink():
        raise ValueError('Unexpected pre-existing XeSS library')
    run(tools / 'x86_64-w64-mingw32-clang', '-std=c11', '-Wall', '-Wextra', '-Werror',
        '-O2', '-shared', '-s', '-Wl,--no-insert-timestamp', '-I', work / 'native/iDeckBridge',
        '-o', xess, ROOT / 'Runtime/XeSS/xess.c')
    run(work / 'native/wine/build-native/tools/winebuild/winebuild', '--builtin', xess)
    exports = media_bridge.names(tools / 'llvm-readobj', xess)
    if not {'xessGetVersion','xessD3D12CreateContext','xessD3D12Init',
            'xessD3D12Execute','xessDestroyContext'} <= exports:
        raise ValueError('Missing XeSS SR interface')
    imports = media_bridge.names(tools / 'llvm-readobj', xess, 'imports')
    if any(not re.fullmatch(r'(?:kernel32|ucrtbase|api-ms-win-crt-[a-z0-9-]+)\.dll', dll.lower()) for dll in imports):
        raise ValueError('Unexpected XeSS SR dependency')
    audio = work / 'audio'
    modules = media_bridge.stage_graphics(graphics, app)
    modules['BCDMetalFX/libxess.dll'] = media_bridge.digest(xess)
    modules.update(media_audio.stage(work / 'native', tools, audio, app))
    helper = 'arm64ec-windows/GLaDiOSToolHost.exe'
    run(tools / 'x86_64-w64-mingw32-clang', '-O2', '-Wall', '-Wextra', '-Werror',
        '-nostdlib', '-ffreestanding', '-Wl,--entry,tool_start', '-Wl,--subsystem,windows',
        '-Wl,--no-insert-timestamp', '-Wl,--strip-all', ROOT / 'Runtime/Files/ToolHost.c',
        '-lkernel32', '-luser32', '-o', app / helper)
    modules[helper] = u.digest(app / helper)
    return modules


EA_FONT = 'NotoSansCJKsc-Regular.otf'
EA_FONT_SHA = '2c76254f6fc379fddfce0a7e84fb5385bb135d3e399294f6eeb6680d0365b74b'
EA_FONT_LICENSE_SHA = 'a01a391b3cc44676298e459fca4a0afdac011d2219fecbe7bb8f6a0f7ece23e4'
FONT_URL = ('https://raw.githubusercontent.com/notofonts/noto-cjk/Sans2.004/'
            'Sans/OTF/SimplifiedChinese/' + EA_FONT)


def resolve_font(cache, offline, override=None):
    font = (override or (cache / EA_FONT)).absolute()
    if not override and not font.exists() and not font.is_symlink():
        if offline:
            raise ValueError(f'离线构建缺少 {EA_FONT}。请先运行 --fetch-only。')
        font.parent.mkdir(parents=True, exist_ok=True)
        fetch_inputs._fetch(font, EA_FONT_SHA, False, url=FONT_URL)
    fetch_inputs._verify(font, EA_FONT_SHA)
    return font


def stage_ea_font(app, font):
    # Unmodified Noto Sans CJK SC v2.004 and the same Adobe OFL notice as
    # the Japanese subset from this release. Wine sees only the active link.
    license_file = app / 'fonts-ja' / 'LICENSE-NotoSansJP-OFL-1.1.txt'
    fetch_inputs._verify(font, EA_FONT_SHA)
    fetch_inputs._verify(license_file, EA_FONT_LICENSE_SHA)
    directory = app / 'fonts-ea'
    directory.mkdir()
    shutil.copyfile(font, directory / EA_FONT)
    fetch_inputs._verify(directory / EA_FONT, EA_FONT_SHA)
    shutil.copyfile(license_file, directory / 'OFL.txt')
    fetch_inputs._verify(directory / 'OFL.txt', EA_FONT_LICENSE_SHA)
    (directory / 'NOTICE.txt').write_text(
        'Noto Sans CJK SC Regular, Version 2.004. Copyright 2014-2021 Adobe.\n'
        'https://github.com/notofonts/noto-cjk/blob/Sans2.004/Sans/OTF/SimplifiedChinese/'
        + EA_FONT + '\nSIL Open Font License 1.1, see OFL.txt.\n')


def stage_mac_runtime(work, app):
    stage = runpy.run_path(str(MAC_BUILD.with_name('package_files.py')))['stage']
    return stage(work / 'mac/product', app)


def assemble(work, host, resource, tag, output, kk_cache, windows=False, ea_font=None,
             msc_source=None, omit_msc=False, source_fex=None, runtime=None, secondary=None):
    info, _, _ = u.inspect_universal(resource, fetch_inputs.IPA_SHA256)
    if info['IDeckBuild'] != 'iv' or info['CFBundleVersion'] != '1023':
        raise ValueError('Expected the pinned iv resource package')
    stage = work / 'input'
    run('ditto', '-x', '-k', resource, stage)
    app = stage / 'Payload/Madeira.app'
    # The pinned iv template contains the previous generation's kit.
    kit = stage / u.LEGACY_KIT
    provider = kit / 'Optional' / u.TUNNEL
    for bundle in (app, provider):
        run('codesign', '--verify', '--strict', '--deep', bundle)
    # Retain the verified resources, memory host and extension identities.
    shutil.rmtree(kit)
    kit = stage / u.KIT
    provider = kit / 'Optional' / u.TUNNEL
    provider.parent.mkdir(parents=True)
    app_version.stamp(info)
    compile_provider(work, info).rename(provider)
    u.trim_our_build(provider / tunnel.NAME, work)
    replace_host(work, host, app)
    stage_jit_helper(work, app)
    mac_files = stage_mac_runtime(work, app)
    if ea_font is None:
        raise ValueError("缺少 Windows 中文字体，无法生成完整运行环境。")
    stage_ea_font(app, ea_font)
    msc_dylib = app / 'd3d12/libmetalirconverter.dylib'
    if omit_msc:
        if msc_dylib.exists() or msc_dylib.is_symlink():
            msc_dylib.unlink()
    elif msc_source is not None or not msc_dylib.is_file():
        resolved_msc = msc_pkg.resolve_source(msc_source)
        if resolved_msc is None:
            raise ValueError(
                '缺少 Apple Metal Shader Converter（libmetalirconverter.dylib）。'
                '请从 Apple Developer 下载 Metal Shader Converter .pkg 后传入 --msc-pkg <路径>'
                '（或设置 MADEIRA_MSC_PACKAGE / 放于 ~/Downloads），或使用 --omit-msc 构建不含 D3D12 DXIL 转换器的包。'
            )
        msc_pkg.stage_dylib(resolved_msc, msc_dylib)
    # The template supplies the rest of the runtime. Use the engine snapshot's
    # matched release DLLs for both D3D12 names and the NGX helper.
    graphics = work / 'native/iDeckRuntime'
    for target in ('d3d12.dll', 'madeira_d3d12.dll'):
        shutil.copyfile(graphics / 'madeira_d3d12.dll', app / 'arm64ec-windows' / target)
    shutil.copyfile(graphics / 'nvngx.dll', app / 'BCDMetalFX/nvngx.dll')
    # Compare the new graphics modules against the locked ABI before replacing them.
    modules = compile_media(work, app, tag)
    if runtime:
        info['GLaDiOSRDR2Runtime'] = rdr2_runtime.provenance(runtime)
    if secondary is not None:
        modules.update(rdr2_fex.stage(work, app, kk_cache, secondary))
        info['GLaDiOSRDR2FEXProfile'] = secondary.profile
        info['GLaDiOSRDR2FEXSeries'] = secondary.series_sha256
    if source_fex is not None:
        modules.update(translator.stage(work, app, kk_cache, source_fex))
        info['GLaDiOSFEXProfile'] = source_fex.profile
        info['GLaDiOSFEXSeries'] = source_fex.series_sha256
    modules.update(brand_windows.stage(work / 'native', work / fetch_inputs.MINGW_DIR / 'bin', work, app))
    modules.update({'fonts-ea/' + EA_FONT: EA_FONT_SHA, 'fonts-ea/OFL.txt': EA_FONT_LICENSE_SHA})
    modules.update(kosmickrisp.stage(app, kk_cache, native=work / 'native'))
    branding.stage_icons(app, info, work / 'private/icons')
    for plugin, title in branding.HELPERS.items():
        path = app / 'PlugIns' / (plugin + '.appex') / 'Info.plist'
        u.save(path, {**u.read(path), 'CFBundleDisplayName': title, 'CFBundleName': title,
                      app_version.SHORT: info[app_version.SHORT]})
    info['IDeckBuild'] = tag
    game_files.documents(info)
    info['ChineseEdition'] = info['ChineseEdition'].replace('1023-local-iv ', f'1023-local-{tag} ')
    u.save(app / 'Info.plist', info)
    revision = app / 'ChineseEdition.txt'
    revision.write_text(revision.read_text().replace('Local revision iv /', f'Local revision {tag} /'))
    compile_options(app, work / 'native/app/Madeira/ConfigCatalog.generated.swift')
    # Refresh baseline .strings before applying current translations. No fixture code.
    compile_locale(app, preview=True)
    compile_chinese(app, work, tag)
    u.finish(stage, app, provider, kit, work, [str(ROOT)])
    modules.update({str(file): u.digest(app / file) for file in mac_files})
    if not omit_msc:
        modules['d3d12/libmetalirconverter.dylib'] = u.digest(msc_dylib)
    dest = output / f'GLaDiOS-1023-{tag}.ipa'
    u.archive_stage(stage, app, provider, kit, dest, kit_zip=windows)
    with zipfile.ZipFile(dest) as ipa:
        app_version.check_package(ipa, u.EXTENSIONS, u.KIT, u.TUNNEL)
        rdr2_fex.check_package(ipa, secondary is not None)
        if runtime:
            rdr2_runtime.check_package(ipa)
        for module, digest in modules.items():
            if hashlib.sha256(ipa.read('Payload/Madeira.app/' + module)).hexdigest() != digest:
                raise ValueError('Unexpected runtime module in IPA: ' + module)
    data, _, _ = u.inspect_universal(dest, u.digest(dest))
    if runtime:
        rdr2_runtime.require(data.get('GLaDiOSRDR2Runtime') == rdr2_runtime.provenance(runtime), 'runtime')
    for prefix, selected in (('GLaDiOSFEX', source_fex), ('GLaDiOSRDR2FEX', secondary)):
        rdr2_runtime.require(data.get(prefix + 'Profile') == (selected.profile if selected else None)
                             and data.get(prefix + 'Series') == (selected.series_sha256 if selected else None), prefix)
    if data['IDeckBuild'] != tag or data['CFBundleDisplayName'] != 'GLaDiOS':
        raise ValueError('Build identifier mismatch')
    run(sys.executable, '-B', ROOT / 'Tools/Localization/audit.py', '--daily', dest)
    sums = ''.join(f'{u.digest(f)}  {f.name}\n' for f in sorted(output.iterdir()))
    (output / 'SHA256SUMS').write_text(sums)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--build', default='dev', help='ID for the local build (default: dev)')
    parser.add_argument('--cache', type=Path, default=CACHE)
    fex = parser.add_mutually_exclusive_group()
    fex.add_argument('--template-fex', action='store_true',
                     help='Keep the original iv Windows translators instead of the optimized 1023 build.')
    fex.add_argument('--fex-lto', action='store_true',
                     help='Use selective link-time optimization for both targets (default: WoW64 only).')
    fex.add_argument('--fex-wide-lto', action='store_true',
                     help='Test full LTO on 53 ARM64EC and 57 WoW64 translator units.')
    fex.add_argument('--no-fex-lto', action='store_true',
                     help='Keep scheduling and profile feedback but disable link-time optimization for both targets.')
    fex.add_argument('--fex-link-lifetime', type=Path, metavar='CHECKOUT',
                     help='Test releasing block link pages at final teardown with the pinned local kit.')
    fex.add_argument('--standard-fex', type=Path, metavar='CHECKOUT',
                     help='Build the standard candidate using a verified local GLaDiOS-fex review checkout.')
    fex.add_argument('--source-fex', type=Path, metavar='CHECKOUT',
                     help='Build the experimental translators with a verified GLaDiOS-fex review checkout.')
    parser.add_argument('--fex-apple-tune', action='store_true',
                        help='Try Apple M1 scheduling for the Windows translator cores. Requires --standard-fex.')
    translator.add_research_options(parser, fex)
    parser.add_argument('--offline', action='store_true', help='Require all inputs in the cache')
    parser.add_argument('--fetch-only', action='store_true', help='Verify inputs without compiling')
    parser.add_argument('--windows-kit', action='store_true', help='Also produce Windows.zip')
    parser.add_argument('--ea-font', '--cjk-font', type=Path, help='Local copy of Noto Sans CJK SC Regular 2.004')
    parser.add_argument('--msc-pkg', type=Path,
                        help='Local Apple Metal Shader Converter .pkg (or iOS libmetalirconverter.dylib)')
    parser.add_argument('--omit-msc', action='store_true',
                        help='Build an IPA without bundling libmetalirconverter.dylib')
    parser.add_argument('--mac-steam-usb', action='store_true',
                        help='Local MacLab development only. Allow one paired USB Steamworks session per launch.')
    parser.add_argument('--frame-probe', action='store_true',
                        help='Local diagnostic build only. Record D3D12 timings in the Wine prefix.')
    parser.add_argument('--fx-probe', action='store_true',
                        help='Local testing only. Enable the manual NGX and XeSS SR test programs.')
    parser.add_argument('--ngx-probe', action='store_true',
                        help='Local testing only. Trace NGX file reads and enable the manual FXReceipt test.')
    parser.add_argument('--pipeline-trial', action='store_true',
                        help='Local testing only. Enable opt-in per-game PSO experiments.')
    parser.add_argument('--out', type=Path, help='New directory for the verified build')
    args = parser.parse_args()
    if (args.mac_steam_usb or args.frame_probe or args.pipeline_trial or args.ngx_probe or args.fx_probe) and args.windows_kit:
        parser.error('诊断包只用于本机验证，请勿制作分发包。')
    if not re.fullmatch('[a-z][a-z0-9]{1,11}', args.build) or args.build == 'iv':
        parser.error('请选择 2 至 12 位小写字母或数字，以字母开头。iv 保留给资源基线。')
    dest = (args.out or ROOT / 'outputs' / ('GLaDiOS-1023-' + args.build)).absolute()
    if args.fex_apple_tune and args.standard_fex is None:
        parser.error('--fex-apple-tune requires --standard-fex CHECKOUT')
    kit = translator.research_kit(parser, args)
    if args.fex_lto:
        kit = translator.LTOBuild()
    elif args.fex_wide_lto:
        kit = translator.WideLTOBuild()
    elif args.no_fex_lto:
        kit = translator.ProfiledBuild()
    elif args.fex_link_lifetime:
        kit = translator.LinkLifetimeKit(args.fex_link_lifetime)
    elif args.standard_fex:
        kit = translator.SourceKit(args.standard_fex, standard=True, apple_tune=args.fex_apple_tune)
    elif args.source_fex:
        kit = translator.SourceKit(args.source_fex)
    elif kit is None and not args.template_fex:
        kit = translator.DefaultBuild()
    if kit is not None:
        print('Windows FEX', kit.profile, kit.series_sha256, flush=True)
    else:
        print('Windows FEX iv', flush=True)
    if not args.fetch_only:
        if dest.exists() or dest.is_symlink():
            parser.error('输出目录已存在，请指定新的 --out。')
        if engine_cache.runtime_key(ROOT) != engine_cache.RUNTIME_KEY:
            raise ValueError('预编译引擎或 iv 运行资源与当前源码不匹配。请更新对应依赖并重新验证。')
        configure()
    sources, resource, engine, toolchain, bison = fetch_inputs.resolve(args.cache, args.offline)
    pair = rdr2_runtime.locked()
    rdr2_runtime.resolve(args.cache, args.offline, pair)
    # Rolling back only WoW64 LTO keeps the game-specific translator. The
    # explicit dual-LTO trial subclasses ProfiledBuild and stays unpaired.
    paired = pair and type(kit) in (translator.DefaultBuild, translator.ProfiledBuild)
    secondary = rdr2_fex.resolve(args.cache, args.offline) if paired else None
    args.ea_font = resolve_font(args.cache, args.offline, args.ea_font)
    kk_cache = kosmickrisp.resolve(args.cache, args.offline)
    mac_cache = args.cache.parent / 'MacLab/archives' if args.cache == CACHE else args.cache / 'MacRuntime'
    run(sys.executable, '-B', MAC_BUILD, '--cache', mac_cache, *(['--offline'] if args.offline else []))
    print('基础输入、Windows 中文字体、Mac 运行环境和 KosmicKrisp 依赖已校验', args.cache, flush=True)
    if args.fetch_only:
        return
    dest.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    # restore.py requires a workspace outside this checkout, including when
    # the caller accepts the default output under outputs/.
    with tempfile.TemporaryDirectory(prefix='gladios-build-') as tmp:
        work = Path(tmp).resolve()
        run(sys.executable, '-B', MAC_BUILD, '--cache', mac_cache, '--offline', '--output', work / 'mac',
            *(['--mac-steam-usb'] if args.mac_steam_usb else []))
        host = compile_host(work, sources, engine, toolchain, bison, cache=args.cache, rdr2=bool(pair),
                            ngx_probe=args.ngx_probe, fx_probe=args.fx_probe)
        if args.pipeline_trial:
            install_pipeline_trial(work / 'native')
        if args.frame_probe:
            import frame_probe
            frame_probe.install(work / 'native')
        output = work / 'result'
        output.mkdir()
        assemble(work, host, resource, args.build, output, kk_cache, args.windows_kit, args.ea_font,
                 msc_source=args.msc_pkg, omit_msc=args.omit_msc, source_fex=kit,
                 runtime=pair, secondary=secondary)
        dest.mkdir(mode=0o700)
        for path in output.iterdir():
            target = dest / path.name
            with path.open('rb') as src, target.open('xb') as dst:
                shutil.copyfileobj(src, dst, 1024 * 1024)
            if u.digest(path) != u.digest(target):
                raise ValueError('Output copy verification failed for ' + path.name)
    print('已生成通用包，安装前需本机签名', dest)


if __name__ == '__main__':
    os.umask(0o077)
    try:
        main()
    except (ValueError, Problem, OSError, subprocess.CalledProcessError) as e:
        sys.exit(str(e))
