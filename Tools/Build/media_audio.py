"""Build Wine's MMDevAPI for the current audio driver in a private work tree."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import os
import runpy
import shutil
import subprocess
import sys

import fetch_inputs
from media_bridge import digest

ARCHES = ('arm64ec', 'aarch64', 'i386')
MODULES = ('mmdevapi.dll', 'mmdevapi-spatial.dll')


def imports(tool, path):
    result = subprocess.check_output([tool, '--coff-imports', path], text=True)
    dll = ''
    symbols = set()
    for line in result.splitlines():
        key, _, value = line.strip().partition(': ')
        if key == 'Name':
            dll = value.lower()
        elif key == 'Symbol':
            symbols.add((dll, value.split(' (')[0]))
    return symbols


def build(native, tools, bison, out, *, host_only=False):
    """Compile the six Windows audio modules, keeping all build tools local."""
    out.mkdir()
    wine = native / 'wine'
    prefix = out / 'tools'
    env = dict(os.environ, MINGW=str(tools), LC_ALL='C')
    env['PATH'] = os.pathsep.join((str(prefix / 'bin'), str(tools), env['PATH']))

    def run(cwd, *args):
        # configure and make produce thousands of lines for the Wine headers.
        # Keep the diagnostic tail on failure, including the affected target.
        result = subprocess.run(args, cwd=cwd, env=env, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT)
        if result.returncode:
            print(result.stdout[-5000:].decode(errors='replace'), file=sys.stderr)
            result.check_returncode()

    print('编译 Bison 和 Wine 构建工具', flush=True)
    run(out, '/usr/bin/tar', '-xJf', bison)
    source = out / fetch_inputs.BISON_DIR
    run(source, './configure', '--prefix=' + str(prefix), '--disable-nls')
    run(source, 'make', '-j8')
    run(source, 'make', 'install')
    host = wine / 'build-native'
    host.mkdir()
    options = ('--disable-tests', '--without-freetype', '--without-x', '--without-gnutls')
    # Wine otherwise tries to run a 32-bit compiler probe on Intel Macs.
    host_flags = ('--enable-win64',) if os.uname().machine == 'x86_64' else ()
    run(host, '../configure', *options, *host_flags)
    run(host, 'make', '-j8', 'tools/all', 'tools/widl/all', 'tools/winebuild/all',
        'tools/winegcc/all', 'tools/wrc/all', 'tools/wmc/all')

    if host_only:
        return  # The verified release already contains the Windows audio DLLs.

    def compile_pair(arch):
        print('编译 MMDevAPI', arch, flush=True)
        work = wine / ('build-' + arch)
        work.mkdir()
        run(work, '../configure', '--enable-archs=' + arch, *options, '--with-wine-tools=' + str(host))
        folder = arch + '-windows'
        target = Path('dlls/mmdevapi') / folder / 'mmdevapi.dll'
        run(work, 'make', '-j4', target)
        ship = out / folder
        ship.mkdir()
        # Retain the upstream compiler, linker, padding and lifetime fix for
        # the optional sibling selected by MADEIRA_AUDIO_SPATIAL_LIFETIME.
        flags = () if arch == 'i386' else ('--keep-symbols',)
        run(work, sys.executable, '-B', native / 'tools/wine-fresh-pe.py', 'finish',
            work / target, ship / 'mmdevapi.dll', tools / 'llvm-strip', *flags)
        run(work, sys.executable, '-B', native / 'tools/build-spatial-audio.py',
            '--arch', arch, '--build', work, '--ship', ship)

    with ThreadPoolExecutor(max_workers=3) as workers:
        list(workers.map(compile_pair, ARCHES))


def stage(native, tools, folder, app):
    """Compare architectures, exports and imports before changing any module."""
    signature = runpy.run_path(str(native / 'tools/build-spatial-audio.py'))['signature']
    readobj = tools / 'llvm-readobj'
    manifest = {}
    for arch in ARCHES:
        for name in MODULES:
            key = f'{arch}-windows/{name}'
            src, dst = folder / key, app / key
            if (not src.is_file() or src.is_symlink() or not dst.is_file() or dst.is_symlink()
                    or not dst.resolve().is_relative_to(app.resolve())
                    or src.read_bytes()[64:81] != b'Wine builtin DLL\0'
                    or signature(src, readobj) != signature(dst, readobj)
                    or imports(readobj, src) != imports(readobj, dst)):
                raise ValueError('Unexpected MMDevAPI interface: ' + key)
            manifest[key] = digest(src)
    for key in manifest:
        shutil.copy2(folder / key, app / key)
    return manifest
