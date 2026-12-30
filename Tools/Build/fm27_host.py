#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Rebuild the iOS host and Mac runtime, reusing v0.5.0's Windows payload."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import platform
import runpy
import subprocess
import shutil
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


def build(work, ipa, info, cache):
    stock, _, engine, tools, bison = fetch_inputs.resolve(cache)
    pair = rdr2_runtime.locked()
    rdr2_runtime.resolve(cache, False, pair)
    # The two builds use separate trees and caches. Start the host early so
    # an SDK incompatibility surfaces while the adapters are compiling.
    with ThreadPoolExecutor(max_workers=1) as pool:
        runtime = pool.submit(device.run, sys.executable, "-B", device.MAC_BUILD,
                              "--cache", cache.parent / "MacLab/archives",
                              "--output", work / "mac", "--native-only")
        host = device.compile_host(work, stock, engine, tools, bison, cache=cache,
                                   rdr2=bool(pair), reuse_release_assets=True)
        runtime.result()

    stage = work / "input"
    device.run("ditto", "-x", "-k", ipa, stage)
    app, kit = stage / "Payload/Madeira.app", stage / u.KIT
    provider = kit / "Optional" / u.TUNNEL
    u.check_requests(app, provider)
    # This launcher uses the v0.5.0 asset catalog and the unchanged Mono and
    # CLR payload. Only the native ARM64 Mac adapters and engine are replaced.
    device.replace_host(work, host, app)
    product = work / "mac/product"
    validate = runpy.run_path(str(device.MAC_BUILD.with_name("package_files.py")))["validate"]
    # Replace only the files on the Mac runtime allowlist in this temporary copy.
    for item in validate(product):
        target = app / item
        if not target.is_file() or target.is_symlink() or target.parent.is_symlink():
            raise ValueError(f"Unexpected Mac runtime layout: {item}")
        shutil.copy(product / item, target)

    info["IDeckBuild"] = TAG
    info["ChineseEdition"] = info["ChineseEdition"].replace("1023-local-gladios06 ", f"1023-local-{TAG} ")
    u.save(app / "Info.plist", info)
    revision = app / "ChineseEdition.txt"
    revision.write_text(revision.read_text().replace("Local revision gladios06 /", f"Local revision {TAG} /"))
    device.compile_chinese(app, work, TAG)
    with zipfile.ZipFile(ipa) as template:
        u.finish(stage, app, provider, kit, work, [str(device.ROOT)], template=template)
    result = work / f"GLaDiOS-1023-{TAG}.ipa"
    u.archive_stage(stage, app, provider, kit, result, fast=True)
    checksum = u.digest(result)
    final, _, _ = u.inspect_universal(result, checksum)
    if final["IDeckBuild"] != TAG:
        raise ValueError("Unexpected build ID")
    with zipfile.ZipFile(result) as z:
        app_version.check_package(z, u.EXTENSIONS, u.KIT, u.TUNNEL)
    return result, checksum


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ipa", type=Path, help="Local copy of the official v0.5.0 IPA")
    parser.add_argument("--xcode26", action="store_true", help="Test with the older iOS 26 toolchain")
    args = parser.parse_args()
    dest = device.ROOT / "outputs" / TAG
    if dest.exists() or dest.is_symlink():
        raise FileExistsError(dest)
    if engine_cache.runtime_key(device.ROOT) != engine_cache.RUNTIME_KEY:
        raise ValueError("Source does not match the pinned engine")
    if args.xcode26:
        if not __debug__ or platform.system() != "Darwin" or platform.machine() not in {"arm64", "x86_64"}:
            raise ValueError("Requires Python on macOS with assertions enabled")
        sdk = subprocess.check_output(["xcrun", "--sdk", "iphoneos", "--show-sdk-version"], text=True)
        if not sdk.startswith("26."):
            raise ValueError("--xcode26 requires an iPhoneOS 26 SDK")
        print("Experimental iOS 26 build", sdk.strip())
    else:
        device.configure()
    ipa, info = release(args.ipa, device.CACHE)
    with tempfile.TemporaryDirectory(prefix="gladios-fm27-") as tmp:
        result, checksum = build(Path(tmp).resolve(), ipa, info, device.CACHE)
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
