#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Build the Mac runtime with a native iPhone Duo launcher (iOS 27 SDK)."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import platform
import runpy
import subprocess
import shutil
import struct
import sys
import tempfile
import zipfile

import app_version
import device
import engine_cache
import fetch_inputs
import rdr2_runtime
import universal as u

TAG = "fm27mac"
TEMPLATE = "GLaDiOS-1023-gladios06.ipa"
SHA256 = "273555b38b99516b9ef45d1e04f44eb26fb0d8a436826b824dbe6fef15b5c343"


def release(ipa, cache):
    if ipa is None:
        cache.mkdir(parents=True, exist_ok=True)
        ipa = cache / TEMPLATE
        if not ipa.exists():
            fetch_inputs._fetch(ipa, SHA256, url=fetch_inputs.RELEASES_BASE + "v0.5.0/" + TEMPLATE)
    info, _, _ = u.inspect_universal(ipa, SHA256)
    with zipfile.ZipFile(ipa) as z:
        app_version.check_package(z, u.EXTENSIONS, u.KIT, u.TUNNEL)
    if info["IDeckBuild"] != "gladios06" or info["GLaDiOSRDR2Runtime"] != rdr2_runtime.provenance(rdr2_runtime.locked()):
        raise ValueError("Release and source runtime revisions differ")
    return ipa, info


def check_duo_host(binary):
    # Info.plist describes the template. iOS uses the main executable's
    # actual linked SDK to decide whether to give Duo a compatibility window.
    if struct.unpack_from("<II", binary) != (0xfeedfacf, 0x0100000c):
        raise ValueError("Expected an arm64 host")
    position = 32
    for _ in range(struct.unpack_from("<I", binary, 16)[0]):
        kind, size = struct.unpack_from("<II", binary, position)
        if size < 8 or position + size > len(binary):
            raise ValueError("Invalid Mach-O command")
        if kind == 0x32 and size >= 24:  # LC_BUILD_VERSION
            platform_id, _, sdk = struct.unpack_from("<III", binary, position + 8)
            if platform_id == 2 and (sdk >> 16) >= 27:
                print("Verified Duo launcher SDK", sdk >> 16, (sdk >> 8) & 255)
                return
        position += size
    raise ValueError("Duo needs an iOS 27 or newer launcher")


def compile_host(work, cache):
    stock, _, engine, tools, bison = fetch_inputs.resolve(cache)
    pair = rdr2_runtime.locked()
    rdr2_runtime.resolve(cache, False, pair)
    return device.compile_host(work, stock, engine, tools, bison, cache=cache,
                               rdr2=bool(pair), reuse_release_assets=True)


def check_fm27_graph(source):
    # The stock host requests all Unity plug-ins. Exercise the inspector
    # with both a supplemental and a transitively required reporter.
    root = source / "fixture/fm.app/Contents"
    reporter = root / "PlugIns/BacktraceMacUnity.bundle/Contents/MacOS/BacktraceMacUnity"
    reporter.parent.mkdir(parents=True)
    (root / "MacOS").mkdir()
    (root / "Frameworks").mkdir()
    clang = ["xcrun", "--sdk", "macosx", "clang", "-arch", "arm64"]
    (source / "fixture.c").write_text("int main(void) { return 0; }")
    demo = root / "MacOS/Football Manager 27 Demo"
    device.run(*clang, "fixture.c", "-o", demo, cwd=source)
    for name in ("Football Manager 27", "Other"):
        shutil.copyfile(demo, demo.with_name(name))
    (source / "report.c").write_text("int report(void) { return 1; }")
    (source / "required.c").write_text("extern int report(void); int call(void) { return report(); }")
    device.run(*clang, "-dynamiclib", "report.c", "-install_name",
               "@loader_path/BacktraceMacUnity.bundle/Contents/MacOS/BacktraceMacUnity",
               "-o", reporter, cwd=source)
    shutil.copyfile(reporter, root / "Frameworks/GameAssembly.dylib")
    device.run(*clang, "-dynamiclib", "required.c", reporter, "-o", root / "PlugIns/Required.dylib", cwd=source)
    device.run("./seal", "fm-size", cwd=source, timeout=30)
    print("Verified FM27 JIT size for optional and required reporter graphs")


def build(work, ipa, info, cache, *, keep_host, compatibility=False):
    tag = "fm27duo" if keep_host else TAG
    # The two builds use separate trees and caches. Start the host early so
    # an SDK incompatibility surfaces while the adapters are compiling.
    with ThreadPoolExecutor(max_workers=1) as pool:
        runtime = pool.submit(device.run, sys.executable, "-B", device.MAC_BUILD,
                              "--cache", cache.parent / "MacLab/archives",
                              "--output", work / "mac", "--native-only")
        if not keep_host:
            host = compile_host(work, cache)
        runtime.result()

    # Test the same loader sources on the build Mac, without running guest code.
    lab = device.ROOT / "Runtime/MacLab"
    source = work / "mac/upstream"
    device.run("xcrun", "--sdk", "macosx", "clang", "-fobjc-arc", "-framework", "Foundation",
               "-Iruntime", "-I" + str(lab), "runtime/GuestMemory.c", "runtime/GuestImage.c",
               "runtime/GuestLink.c", lab / "DeckMacInspect.m", device.ROOT / "Tests/MacLab/ImageSeal.m",
               "-o", "seal", cwd=source)
    device.run("xcrun", "--sdk", "macosx", "clang", "-Iruntime", "-I" + str(lab),
               "runtime/GuestPaths.c", device.ROOT / "Tests/MacLab/FM27Data.c",
               "-o", "fm-data", cwd=source)
    device.run("./fm-data", cwd=source, timeout=30)
    device.run("xcrun", "--sdk", "macosx", "clang", "-fobjc-arc", "-framework", "Foundation",
               "-I" + str(lab), device.ROOT / "Tests/MacLab/FM27Files.m",
               "-o", "fm-files-test", cwd=source)
    device.run("./fm-files-test", cwd=source, timeout=30)
    device.run("xcrun", "--sdk", "macosx", "clang", "-Iruntime", "-I" + str(lab),
               device.ROOT / "Tests/MacLab/FM27Match.c", "-o", "fm-match", cwd=source)
    device.run("./fm-match", cwd=source, timeout=30)
    # Use the generated product adapter with a fake Metal device. No GPU
    # or game assets are needed on the Intel packaging runner.
    device.run("xcrun", "--sdk", "macosx", "clang", "-fobjc-arc", "-I.", "-Itranslation/AKSupport",
               "-framework", "Foundation", "-framework", "Metal", "translation/Metal/ManagedStorage.m",
               device.ROOT / "Tests/MacLab/HeapSizing.m", "-o", "heap-sizing", cwd=source)
    for order in ([], ["placement-first"]):
        device.run("./heap-sizing", "--metal-managed-storage", *order, cwd=source, timeout=30)
    check_fm27_graph(source)
    for mode in ("valid", "changed", "reporter", "reporter-changed"):
        device.run("./seal", mode, cwd=source, timeout=30)
    print("Verified FM27 crash reporter preload and image integrity checks")

    stage = work / "input"
    device.run("ditto", "-x", "-k", ipa, stage)
    app, kit = stage / "Payload/Madeira.app", stage / u.KIT
    provider = kit / "Optional" / u.TUNNEL
    u.check_requests(app, provider)
    # This launcher uses the v0.5.0 asset catalog and the unchanged Mono and
    # CLR payload. Only the native ARM64 Mac adapters and engine are replaced.
    if not keep_host:
        device.replace_host(work, host, app)
    product = work / "mac/product"
    layout = runpy.run_path(str(device.MAC_BUILD.with_name("package_files.py")))
    roots = Path(layout["ROOTS"])
    security = source / "translation/Security"
    device.run("xcrun", "--sdk", "macosx", "clang", "-fobjc-arc", "-framework", "Foundation",
               "-framework", "Security", "-I" + str(security), security / "Keychain.m",
               source / "tests/test_system_roots.m", "-o", "system-roots", cwd=source)
    device.run("./system-roots", product / roots, cwd=source, timeout=60)
    # Replace only the files on the Mac runtime allowlist in this temporary copy.
    for item in layout["validate"](product):
        target = app / item
        # The original template lacks this one data resource. Keep the
        # existing layout check for all code and other resource files.
        if item == roots and not target.exists() and not target.is_symlink():
            with target.open("xb") as handle:
                handle.write((product / roots).read_bytes())
            continue
        if not target.is_file() or target.is_symlink() or target.parent.is_symlink():
            raise ValueError(f"Unexpected Mac runtime layout: {item}")
        shutil.copy(product / item, target)

    info["IDeckBuild"] = tag
    info["ChineseEdition"] = info["ChineseEdition"].replace("1023-local-gladios06 ", f"1023-local-{tag} ")
    u.save(app / "Info.plist", info)
    revision = app / "ChineseEdition.txt"
    revision.write_text(revision.read_text().replace("Local revision gladios06 /", f"Local revision {tag} /"))
    if not keep_host:
        device.compile_chinese(app, work, tag)
    with zipfile.ZipFile(ipa) as template:
        u.finish(stage, app, provider, kit, work, [str(device.ROOT)], template=template)
    result = work / f"GLaDiOS-1023-{tag}.ipa"
    u.archive_stage(stage, app, provider, kit, result, fast=True)
    checksum = u.digest(result)
    final, _, _ = u.inspect_universal(result, checksum)
    if final["IDeckBuild"] != tag:
        raise ValueError("Unexpected build ID")
    with zipfile.ZipFile(result) as z:
        resource = "Payload/Madeira.app/" + roots.name
        if z.namelist().count(resource) != 1 or z.read(resource) != (product / roots).read_bytes():
            raise ValueError("Missing or altered Mac compatibility root candidates")
        print("Verified FM27 TLS resource in signed app bundle")
        binary = z.read("Payload/Madeira.app/Madeira")
        if not keep_host:
            for marker in (b"Player.RecordDisconnectedPlaytime#1", b"[fm27-steam]", b"[fm27-cloud]", b"Sync FM27 local careers",
                           b"spotlight.fm27.cloud"):
                if marker not in binary:
                    raise ValueError("Missing FM27 Steam client integration")
        if compatibility:
            print("Compatibility launcher: iOS 26 SDK, Duo may use a reduced window")
        else:
            check_duo_host(binary)
        app_version.check_package(z, u.EXTENSIONS, u.KIT, u.TUNNEL)
    return result, checksum


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ipa", type=Path, help="Local copy of the official v0.5.0 IPA")
    sdk = parser.add_mutually_exclusive_group()
    sdk.add_argument("--compat26", action="store_true", help="Compile both launcher and runtime with SDK 26")
    sdk.add_argument("--xcode26", action="store_true", help="Rebuild the runtime only, keeping the pinned iOS 27 host")
    args = parser.parse_args()
    dest = device.ROOT / "outputs" / TAG
    if dest.exists() or dest.is_symlink():
        raise FileExistsError(dest)
    if engine_cache.runtime_key(device.ROOT) != engine_cache.RUNTIME_KEY:
        raise ValueError("Source does not match the pinned engine")
    if args.xcode26 or args.compat26:
        if not __debug__ or platform.system() != "Darwin" or platform.machine() not in {"arm64", "x86_64"}:
            raise ValueError("Requires Python on macOS with assertions enabled")
        sdk = subprocess.check_output(["xcrun", "--sdk", "iphoneos", "--show-sdk-version"], text=True)
        if not sdk.startswith("26."):
            raise ValueError("--xcode26 requires an iPhoneOS 26 SDK")
        print("Compiling launcher" if args.compat26 else "Using original iOS 27 launcher", "runtime SDK", sdk.strip())
    else:
        device.configure()
    ipa, info = release(args.ipa, device.CACHE)
    with tempfile.TemporaryDirectory(prefix="gladios-fm27-") as tmp:
        result, checksum = build(Path(tmp).resolve(), ipa, info, device.CACHE, keep_host=args.xcode26, compatibility=args.compat26)
        dest.mkdir(parents=True)
        target = dest / result.name
        shutil.copyfile(result, target)
        if u.digest(target) != checksum:
            raise ValueError("Output checksum mismatch")
        (dest / "SHA256SUMS").write_text(f"{checksum}  {result.name}\n")
        print("Ready for local signing:", target)


if __name__ == "__main__":
    os.umask(0o077)
    main()
