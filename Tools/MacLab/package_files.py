"""Exact list of Mac compatibility files copied to the device application."""
from pathlib import Path
import hashlib
import shutil
import zipfile

ENGINE = "libGLaDiOSMac.dylib"
# Keychain.m looks in the host bundle root, independently of curl's PEM.
ROOTS = "CompatibilityRootCertificates.plist"
ADAPTERS = {"ak" + name + ".dylib" for name in (
    "AppKit", "AudioToolbox", "AudioUnit", "Carbon", "CoreAudio", "CoreGraphics", "CoreServices",
    "GameController", "IOKit", "Metal", "MetalKit", "Security", "libcurl.4",
)} | {"libAKSupport.dylib"}
RESOURCES = {"absent.json", "opt-in.json", "ThirdParty.txt", "NOTICE.md"}


# Microsoft's iOS runtime contains precompiled framework code and an
# interpreter for IL. Include its license and third-party notices. Never
# source managed files from a desktop SDK or an installed game.
CLR_PACKAGE = "Microsoft.NETCore.App.Runtime.ios-arm64.11.0.1.nupkg"
CLR_NATIVE = {"libcoreclr.dylib", "libclrjit.dylib", "Microsoft.NETCore.App.r2r.dylib",
              "libSystem.Native.dylib", "libSystem.IO.Compression.Native.dylib",
              "libSystem.Net.Security.Native.dylib", "libSystem.Globalization.Native.dylib",
              "libSystem.Security.Cryptography.Native.Apple.dylib"}
CLR_DIGEST = "f6b42876fde37e556c1ab55b36bd9268beaf34ac62f623f8e3bb569e989520a7"


MONO_NATIVE = "libGLaDiOSMono.dylib"
MONO_RESOURCES = {"NOTICE.txt", "Mono-LICENSE.txt", "GC-Copyright.txt", "Corlib-Notices.txt", "mscorlib.dll"}


def unpack_clr(archive: Path, product: Path):
    path = product / "ManagedRuntime"
    path.mkdir()
    native = "runtimes/ios-arm64/native/"
    managed = "runtimes/ios-arm64/lib/net11.0/"
    with zipfile.ZipFile(archive) as package:
        for entry in package.infolist():
            src = entry.filename
            name = Path(src).name
            if name in CLR_NATIVE and src == (managed if name.endswith(".r2r.dylib") else native) + name:
                dest = product / "Frameworks" / name
            elif src in {"LICENSE.TXT", "THIRD-PARTY-NOTICES.TXT"} or (
                    name.endswith(".dll") and src == managed + name):
                dest = path / name
            else:
                continue
            if dest.is_symlink():
                raise ValueError("Unexpected managed runtime link")
            with package.open(entry) as src_stream, dest.open("xb") as dst:
                shutil.copyfileobj(src_stream, dst)
            if name in CLR_NATIVE:
                dest.chmod(0o700)


def validate_clr(product: Path) -> set[str]:
    base = product / "ManagedRuntime"
    if base.is_symlink() or not base.is_dir():
        raise ValueError("无效的 iOS .NET 运行环境。")
    files = {f.name for f in base.iterdir()}
    names = {"Frameworks/" + n for n in CLR_NATIVE} | {"ManagedRuntime/" + n for n in files}
    if len(names) != 191:
        raise ValueError("iOS .NET 组件缺失或数量不匹配。")
    digest = hashlib.sha256()
    for name in sorted(names):
        file = product / name
        if file.parent.is_symlink() or file.is_symlink() or not file.is_file():
            raise ValueError("iOS .NET 文件无效。")
        sha = hashlib.sha256()
        with file.open("rb") as data:
            for buf in iter(lambda: data.read(1 << 20), b""):
                sha.update(buf)
        digest.update((name + ":" + sha.hexdigest() + "\n").encode())
    if digest.hexdigest() != CLR_DIGEST:
        raise ValueError("iOS .NET 组件或归属说明与已核验的发行包不一致。")
    return files


def validate(product: Path) -> list[Path]:
    folders = {"Frameworks": ADAPTERS | {ENGINE}, "MacRuntime": RESOURCES}
    if product.is_symlink() or not product.is_dir():
        raise ValueError("Mac 运行环境目录错误。")
    if (product / "ManagedRuntime").exists() or (product / "ManagedRuntime").is_symlink():
        folders["ManagedRuntime"] = validate_clr(product)
        folders["Frameworks"] |= CLR_NATIVE
        folders["Frameworks"].add(MONO_NATIVE)
        folders["MonoRuntime"] = MONO_RESOURCES
    expected = [Path(directory, name) for directory, names in folders.items() for name in sorted(names)]
    expected.append(Path(ROOTS))
    if {f.name for f in product.iterdir()} != folders.keys() | {ROOTS}:
        raise ValueError("Mac 运行环境目录错误。")
    for directory, names in folders.items():
        base = product / directory
        if base.is_symlink() or not base.is_dir() or {f.name for f in base.iterdir()} != names:
            raise ValueError(f"Mac 运行环境文件清单不匹配 {directory}")
    for item in expected:
        file = product / item
        if file.is_symlink() or not file.is_file() or not file.stat().st_size:
            raise ValueError(f"Mac 运行环境文件无效 {item}")
    return expected


def stage(product: Path, app: Path) -> list[Path]:
    files = validate(product)
    libraries = app / "Frameworks"
    if app.is_symlink() or libraries.is_symlink() or not libraries.is_dir():
        raise ValueError("Mac 运行环境目标目录无效。")
    resources = sorted({app / item.parent for item in files if item.parent not in (Path("Frameworks"), Path("."))})
    for target in resources + [app / item for item in files]:
        if target.exists() or target.is_symlink():
            raise ValueError(f"Mac 运行库文件冲突 {target.name}")
    for directory in resources:
        directory.mkdir()
    for item in files:
        shutil.copy(product / item, app / item)
    return files
