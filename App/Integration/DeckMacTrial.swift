// SPDX-License-Identifier: GPL-3.0-only
#if !IDECK_PREVIEW
import Foundation
import CryptoKit
import Darwin

/// Generic launch path for Steam Mac games. Installation metadata and the
/// library cache can offer a check. Neither can authorize a program or a library.
enum DeckMacTrial {
    enum Failure: String, LocalizedError {
        case changed, unsupported, architecture, intel64, intel32, script, source, installation, path, undeclared, integrity, dependencies, limit
        case connection, secureConnection, license, session, rateLimit
        var errorDescription: String? {
            switch self {
            case .changed: deckText("Steam 账号、安装或公开版本已变化。请刷新游戏库，检查更新后再试。",
                    "Your Steam account, installation or public build has changed. Refresh your library and check for updates.")
            case .unsupported: deckText("没有唯一可验证的 Mac 启动项。暂不支持第三方启动器、共享安装或需要定制程序的游戏。",
                    "Couldn’t verify a single Mac launch option. Third-party launchers, shared installations and games that need custom executables aren’t supported yet.")
            case .architecture: deckText("未识别到可直接运行的 ARM64 macOS 主程序。", "No compatible ARM64 macOS executable found.")
            case .intel64: DeckMacBundle.Architecture.intel64.reason
            case .intel32: DeckMacBundle.Architecture.intel32.reason
            case .script: DeckMacBundle.Architecture.script.reason
            case .source: deckText("暂时无法从 Steam 取得公开版内容清单。请稍后重试，无需重新下载游戏。",
                    "Steam’s public build manifest is temporarily unavailable. Try again later. There’s no need to download the game again.")
            case .connection: deckText("连接 Steam 超时或网络已中断。恢复联网后，在游戏详情点「尝试运行」重试。无需修复游戏文件。",
                    "Steam timed out or disconnected. Reconnect and tap Try Running on the game page. No file repair is needed.")
            case .secureConnection: deckText("无法与 Steam 建立安全连接。请检查设备日期与时间，或换用可信网络后重试。无需修复游戏文件。",
                    "Couldn’t connect securely to Steam. Check the date and time or switch to a trusted network. No file repair is needed.")
            case .session: deckText("Steam 登录已失效。请重新登录拥有这款游戏的账号，刷新游戏库后再试。",
                    "Your Steam session expired. Sign in again with the account that owns this game and refresh your library.")
            case .license: deckText("Steam 未返回所需内容包的授权信息。请确认当前账号拥有这款游戏并刷新游戏库。",
                    "Steam didn’t return a license for a required content pack. Check that you own the game and refresh your library.")
            case .rateLimit: deckText("Steam 暂时限制了请求次数。请稍后再点「尝试运行」。", "Steam is limiting requests. Wait a moment, then tap Try Running again.")
            case .installation: deckText("未找到完整的 Mac 版程序或安装记录。请确认已安装 Steam 公开版，再检查并修复文件。",
                    "The Mac executable or installation record is incomplete. Check that the public Steam build is installed, then verify and repair files.")
            case .path: deckText("Mac 运行库路径无法安全解析到游戏目录内。请检查安装位置和文件链接。",
                    "A Mac library path can’t be resolved safely inside the game folder. Check the installation path and file links.")
            case .undeclared: deckText("游戏需要的程序或动态库不在当前 Steam 基础内容清单中，暂时无法载入。", "An executable or library the game needs is missing from Steam’s current base manifest.")
            case .integrity: deckText("Mac 版文件的大小或内容与 Steam 清单不符。请在游戏选项中检查并修复文件。",
                    "The Mac files don’t match the size or contents in Steam’s manifest. Verify and repair files in Game Options.")
            case .dependencies: deckText("Mac 程序或依赖库与内置运行环境不兼容。尚未开启游戏所需的 JIT。",
                    "The Mac executable or a required library is incompatible with the built-in runtime. JIT hasn’t been enabled for the game.")
            case .limit: deckText("此游戏所需的连续代码空间超出当前 Mac 运行环境上限。", "The game needs more contiguous code space than this Mac runtime supports.")
            }
        }
    }

    // A transport interruption is different from an ownership or integrity
    // failure. Retry only the same authenticated lookup, never a refusal.
    static func lookupFailure(_ error: Error) -> Failure {
        if let failure = error as? Failure { return failure }
        func transport(_ url: URLError) -> Failure {
            if DeckSteamRecovery.transient(url) { return .connection }
            switch url.code {
            case .secureConnectionFailed, .serverCertificateHasBadDate, .serverCertificateUntrusted,
                 .serverCertificateHasUnknownRoot, .serverCertificateNotYetValid,
                 .clientCertificateRejected, .clientCertificateRequired: return .secureConnection
            default: return .source
            }
        }
        if let url = error as? URLError { return transport(url) }
        guard let steam = error as? SteamError else { return .source }
        switch steam {
        case .connectionTimeout, .disconnected, .noServersAvailable: return .connection
        case .transportFailed(let domain, let code):
            guard domain == NSURLErrorDomain else { return .source }
            return transport(URLError(URLError.Code(rawValue: code)))
        case .invalidCredentials, .authSessionExpired: return .session
        case .logonDenied(let code) where SteamError.signInExpiredCodes.contains(code): return .session
        case .depotKeyNotFound: return .license
        case .rateLimited: return .rateLimit
        default: return .source
        }
    }

    @MainActor static func lookup<Result>(retry: () async throws -> Void,
                                          request: () async throws -> Result) async throws -> Result {
        for attempt in 0...1 {
            try Task.checkCancellation()
            do {
                let result = try await request()
                try Task.checkCancellation()
                return result
            } catch {
                try Task.checkCancellation()
                if error is CancellationError || (error as? URLError)?.code == .cancelled { throw CancellationError() }
                let failure = lookupFailure(error)
                guard attempt == 0, failure == .connection else { throw failure }
                try await retry()
            }
        }
        throw Failure.source
    }

    /// A failed engine can terminate the host before it can present an
    /// alert. Retain only a numeric build and category per app, never
    /// paths or logs. This hint is not consulted by the launcher.
    struct Startup: Sendable {
        private let directory: URL
        static let current = Startup(directory: URL.cachesDirectory)

        init(directory: URL) { self.directory = directory }

        enum Issue: Int32 {
            case interrupted = 0, coreCLR, codeSpace, unity = 4, coreCodeSpace, interface, steamClient, managedEntry, monoLoading
            case steamInit, desktopGL, applicationMenu

            var returnNote: String {
                switch self {
                case .steamInit:
                    deckText("游戏的 Steam 组件未能初始化，随后启动中断。部分游戏需要桌面 Steam 客户端。",
                             "Steamworks failed to initialize and the game stopped. Some games require the Steam desktop client.")
                case .steamClient:
                    deckText("游戏未检测到桌面 Steam 客户端，随后启动中断。",
                             "The game couldn’t find the Steam desktop client and stopped during startup.")
                case .managedEntry:
                    deckText("无法载入游戏的 .NET 入口。", "Couldn’t load the game’s .NET entry point.")
                default: note
                }
            }

            var note: String {
                switch self {
                case .interrupted: deckText("上次在显示游戏窗口前启动中断。可能存在兼容性问题，仍可再次尝试。",
                        "The last launch stopped before a game window appeared. There may be a compatibility issue. You can try again.")
                case .coreCLR: deckText("上次启动时游戏自带的 .NET 运行时初始化失败。当前版本可能不兼容，仍可再次尝试。",
                        "The game’s .NET runtime failed to start last time. This build may be incompatible. You can try again.")
                case .codeSpace: deckText("上次启动时系统拒绝了游戏引擎的额外可执行内存请求。修复游戏文件无法解决此问题，仍可再次尝试。",
                        "The system denied the game engine’s request for more executable memory last time. Repairing files won’t help. You can try again.")
                case .coreCodeSpace: deckText("上次启动时本机 JIT 已开启，但系统拒绝了额外的 JIT 内存请求，随后游戏自带的 .NET 运行时初始化失败。无需修复文件。",
                        "JIT was enabled last time, but the system denied a request for more JIT memory and the game’s .NET runtime failed to start. No file repair is needed.")
                case .steamInit: deckText("上次启动时，游戏自带的 Steamworks 初始化失败，随后启动中断。应用内登录可下载游戏，部分游戏还需要桌面 Steam 客户端。重新下载通常无效。",
                        "Steamworks failed to initialize and the game stopped. Signing in here enables downloads. Some games also require the Steam desktop client. Downloading again is unlikely to help.")
                case .applicationMenu: deckText("无法载入这款 Mac 游戏的启动界面。当前版本可能还不兼容。",
                        "The Mac game’s startup interface couldn’t load. This version may need compatibility updates.")
                case .desktopGL: deckText("上次启动中断前，游戏请求了暂不支持的桌面 OpenGL 图形环境。若游戏提供 Metal 渲染模式，可尝试切换。无需修复文件。",
                        "The game requested an unsupported desktop OpenGL context before it stopped. Try Metal mode if the game offers it. No file repair is needed.")
                case .steamClient: deckText("上次启动时，游戏未检测到桌面 Steam 客户端。应用内登录可下载游戏，依赖桌面客户端的功能仍可能不可用。无需修复文件。",
                        "The game couldn’t find the Steam desktop client. You can download games here, but features that require the desktop client may be unavailable. No file repair is needed.")
                case .managedEntry: deckText("上次启动时 .NET 运行环境已就绪，但未能加载游戏的托管入口。无需重新下载游戏。",
                        "The .NET runtime was ready last time, but the game’s managed entry point failed to load. There’s no need to download it again.")
                case .interface: deckText("上次启动时游戏需要的 macOS 接口或动态库暂不兼容。无需重新下载游戏。",
                        "A required macOS interface or library was incompatible last time. There’s no need to download the game again.")
                case .monoLoading: deckText("上次启动时，Unity 已初始化 Mono 脚本环境，但游戏在显示首个窗口前中断。当前版本可能不兼容，可再次尝试。",
                        "Unity initialized Mono, but the game stopped before opening its first window. This build may be incompatible. You can try again.")
                case .unity: deckText("这款 Unity 游戏上次在显示首个窗口前中断。当前版本可能不兼容，仍可再次尝试。",
                        "This Unity game stopped before opening its first window last time. This build may be incompatible. You can try again.")
                }
            }
        }

        // A denied reservation can be optional. Record it as a user-visible
        // issue only if the managed runtime also fails to initialize.
        struct Monitor {
            private var refused = false
            private(set) var persistent: Issue?
            private(set) var menuFailed = false

            mutating func failure(kind: Int32, code: Int32) -> Issue? {
                // An AppKit entry can be retried. Wait for the actual return
                // before deciding whether a failed connection interrupted it.
                if kind == 12 && (code == 0 || code == 1) { menuFailed = code == 1 }
                if kind == 9 && code < 0 {
                    persistent = .managedEntry
                    return persistent
                }
                if kind == 6 && (code == EPERM || code == EACCES) { refused = true }
                if kind == 1 && code < 0 { return refused ? .coreCodeSpace : .coreCLR }
                if kind == 2 && (code == EPERM || code == EACCES) { return .codeSpace }
                return nil
            }
        }

        fileprivate func file(_ id: UInt32) -> URL {
            directory.appendingPathComponent("gladios-mac-starting.\(id)")
        }

        func begin(_ id: UInt32, build: UInt32, issue: Issue = .interrupted) {
            guard id != 0, build != 0 else { return }
            try? Data("\(build) \(issue.rawValue)".utf8).write(to: file(id), options: .atomic)
        }

        func lastIssue(_ id: Int, build: UInt32) -> Issue? {
            guard let app = UInt32(exactly: id), app > 0, build > 0 else { return nil }
            let path = file(app)
            guard let values = try? path.resourceValues(forKeys: [.isRegularFileKey, .isSymbolicLinkKey, .fileSizeKey]),
                  values.isRegularFile == true, values.isSymbolicLink != true, (values.fileSize ?? 14) <= 13,
                  let data = try? Data(contentsOf: path), let text = String(data: data, encoding: .utf8)
            else { return nil }
            let parts = text.split(separator: " ", omittingEmptySubsequences: false)
            guard parts.count == 2, parts[0] == String(build), let kind = Int32(parts[1]) else { return nil }
            return Issue(rawValue: kind)
        }

        func finish(_ id: UInt32) {
            _ = unlink(file(id).path)
        }
    }

    struct Record: Equatable, Sendable {
        let appID: UInt32
        let buildID: UInt32
        let folder: String
        let depots: [UInt32: UInt64]

        init?(_ state: SteamValue, appID: UInt32, folder: String, macDepots: [Int] = []) {
            guard appID > 0,
                  state["appid"]?.string == String(appID),
                  let build = state["buildid"]?.string.flatMap(UInt32.init), build > 0,
                  // A damaged known build must not fall back to a different verifier.
                  !DeckMacPorts.builds(appID).contains(where: { $0.buildID == build }),
                  state["installdir"]?.string == folder, !folder.isEmpty,
                  ![".", ".."].contains(folder), !folder.contains(where: { "/\\:\0".contains($0) }),
                  state["StateFlags"]?.string == "4",
                  state["iDeckPlatform"]?.string == "macos" ||
                    (state["iDeckPlatform"] == nil && DeckMacInstall.isMac(state, macDepots: macDepots)),
                  state["CheckGuid"]?.fields.isEmpty != false, state[DeckMacPacks.field] == nil,
                  state["SharedDepots"]?.fields.isEmpty != false,
                  let entries = state["InstalledDepots"]?.fields, (1...256).contains(entries.count) else { return nil }
            for key in ["MountedConfig", "UserConfig"] {
                if let beta = state[key]?["BetaKey"] {
                    guard let value = beta.string, value.isEmpty || value.lowercased() == "public" else { return nil }
                }
            }
            var depots = [UInt32: UInt64]()
            for (key, item) in entries {
                guard let id = UInt32(key), id > 0, key == String(id),
                      let gid = item["manifest"]?.string.flatMap(UInt64.init), gid > 0,
                      depots.updateValue(gid, forKey: id) == nil else { return nil }
            }
            self.appID = appID
            self.buildID = build
            self.folder = folder
            self.depots = depots
        }

        func source(_ info: SteamAppInfo, licenses: Set<UInt32>? = nil) throws -> Source {
            guard info.appID == appID, info.branchBuildID == buildID,
                  SteamInstallFiles.safeFolderName(info.installDir.isEmpty ? "app_\(appID)" : info.installDir) == folder
            else { throw Failure.changed }
            guard let entry = info.deckTrialEntry, let channel = info.deckMacChannel,
                  channel.branch == SteamAppInfo.publicBranch else { throw Failure.unsupported }
            let absent = channel.macBase.subtracting(depots.keys)
            if !absent.isEmpty {
                guard let licenses, !licenses.isEmpty, licenses.isDisjoint(with: absent),
                      !channel.macBase.intersection(depots.keys).isDisjoint(with: licenses)
                else { throw Failure.changed }
            }
            var base = [UInt32: UInt64]()
            // Language and optional DLC depots cannot supply executable code.
            for depot in info.deckMacProduct.installDepots(os: "macos") where depot.language.isEmpty {
                if absent.contains(depot.depotID) { continue }
                guard let gid = depot.publicManifestID, channel.manifests[depot.depotID] == gid,
                      depots[depot.depotID] == gid,
                      base.updateValue(gid, forKey: depot.depotID) == nil else { throw Failure.changed }
            }
            guard (1...16).contains(base.count) else { throw Failure.unsupported }
            return Source(entry: entry, depots: base)
        }
    }

    struct Source: Sendable {
        let entry: DeckMacGame.Entry
        let depots: [UInt32: UInt64]

        /// Unity's desktop player can open these during scene loading,
        /// long after startup. Match a direct library or the single matching
        /// binary in a plug-in bundle. Do not walk Resources or load arbitrary
        /// helpers from a nested folder. The caller only supplies base depot
        /// paths that have already passed DeckMacFiles validation.
        // Football Manager 27 for Mac (Steam depots 4530373 and 4530413)
        // uses a differently named bundle entry and private SDKs opened by
        // the simulation plug-in. Keep these lookups inside its own bundle.
        static let simulation = "PlugIns/game_plugin.bundle/Contents/MacOS/game_plugin"
        static let fmLibraries: Set<String> = {
            let base = "PlugIns/game_plugin.bundle/Contents/Frameworks/"
            var paths: Set<String> = [
                "PlugIns/GadsmeMacPlugin.bundle/Contents/MacOS/GadsmePlugin",
                base + "libsteam_api.dylib", base + "libEOSSDK-Mac-Shipping.dylib"
            ]
            for name in ["PlayFabPartyMac", "PlayFabMultiplayerFramework_macOS"] {
                paths.insert(base + name + ".framework/Versions/A/" + name)
            }
            return paths
        }()

        static func unityModule(_ path: String) -> Bool {
            guard path.hasPrefix("PlugIns/") else { return false }
            let parts = path.split(separator: "/", omittingEmptySubsequences: false)
            guard parts.count == 2 || parts.count == 5,
                  !parts[1].isEmpty, !parts[1].hasPrefix(".") else { return false }
            if parts.count == 2 {
                return parts[1].hasSuffix(".bundle") ||
                    (parts[1].hasPrefix("lib") && parts[1].hasSuffix(".dylib") && parts[1].count > 9)
            }
            guard parts[1].hasSuffix(".bundle"), parts[2] == "Contents", parts[3] == "MacOS" else { return false }
            let name = String(parts[1].dropLast(".bundle".count))
            return !name.isEmpty && (parts[4] == name || parts[4] == "lib" + name + ".dylib")
        }

        /// Supplemental entry points are chosen by engine layout, never by
        /// game ID. Every selected image and its dependencies still go through
        /// the same Mac loader and Steam digest checks as a linked library.
        static func runtimeFiles(in files: some Sequence<String>, prefix: String) -> [String] {
            let paths = Set(files.compactMap { $0.hasPrefix(prefix) ? String($0.dropFirst(prefix.count)) : nil })
            var names = Set<String>()
            if paths.contains("Frameworks/UnityPlayer.dylib") {
                names.formUnion(["Frameworks/libmonobdwgc-2.0.dylib", "Frameworks/libmono-native.dylib",
                                 "Frameworks/libMonoPosixHelper.dylib", "Frameworks/GameAssembly.dylib"])
                names.formUnion(paths.filter(unityModule))
                if prefix == "fm.app/Contents/", paths.contains(simulation),
                   paths.contains("Frameworks/GameAssembly.dylib") {
                    names.formUnion(fmLibraries)
                }
            }
            if paths.contains(where: { $0.hasSuffix("_macos_arm64/libhostpolicy.dylib") }) {
                let host = "_macos_arm64/libhostfxr.dylib"
                let folders = paths.filter { $0.hasPrefix("Resources/data_") && $0.hasSuffix(host) &&
                    $0.split(separator: "/").count == 3 }
                if folders.count == 1, let entry = folders.first {
                    let folder = String(entry.dropLast("libhostfxr.dylib".count))
                    for library in ["hostfxr", "hostpolicy", "coreclr", "clrjit", "clrgc", "System.Native",
                                    "System.Globalization.Native", "System.IO.Compression.Native",
                                    "System.Net.Security.Native", "steam_api"] {
                        names.insert(folder + "lib" + library + ".dylib")
                    }
                    // Godot export templates place their native extensions
                    // in separate frameworks, opened only after entry.
                    for path in paths where path.hasPrefix("Frameworks/") {
                        let components = path.split(separator: "/", omittingEmptySubsequences: false)
                        guard components.count == 3, components[2].hasSuffix(".macos.template_release"),
                              components[1] == components[2] + ".framework" else { continue }
                        names.insert(path)
                    }
                }
            }
            return names.intersection(paths).sorted().map { prefix + $0 }
        }

        // Mobile CoreCLR can host a self-contained Godot .NET export. The
        // candidate is a complete flat export from the same Steam depots.
        // Ignore other engines, native AOT, unrelated sidecars and tools.
        static func managedFiles(in files: some Sequence<String>, libraries: [String], prefix: String) -> [String] {
            let runtime = libraries.filter {
                $0.hasPrefix(prefix + "Resources/data_") && $0.hasSuffix("_macos_arm64/libcoreclr.dylib")
            }
            guard runtime.count == 1, let path = runtime.first else { return [] }
            let base = String(path.dropLast("libcoreclr.dylib".count))
            guard !prefix.isEmpty, base.dropFirst(prefix.count).split(separator: "/").count == 2 else { return [] }
            let names = files.compactMap { path -> String? in
                guard path.hasPrefix(base) else { return nil }
                let name = String(path.dropFirst(base.count))
                guard !name.isEmpty, !name.hasPrefix("."), !name.contains("/"), !name.contains(":"),
                      name.hasSuffix(".dll") || name.hasSuffix(".runtimeconfig.json") || name.hasSuffix(".deps.json")
                else { return nil }
                return name
            }
            let configs = names.filter { $0.hasSuffix(".runtimeconfig.json") }
            guard configs.count == 1, let config = configs.first else { return [] }
            let main = String(config.dropLast(".runtimeconfig.json".count))
            guard !main.isEmpty, names.contains(main + ".dll"), names.contains(main + ".deps.json"),
                  names.contains("System.Private.CoreLib.dll"), names.contains("GodotSharp.dll"),
                  names.count <= 384, Set(names.map { $0.lowercased() }).count == names.count else { return [] }
            return names.sorted().map { base + $0 }
        }

        static func unityAssemblies(in files: some Sequence<String>, libraries: [String], prefix: String) -> [String] {
            guard !prefix.isEmpty, libraries.contains(prefix + "Frameworks/UnityPlayer.dylib"),
                  libraries.contains(prefix + "Frameworks/libmonobdwgc-2.0.dylib"),
                  !libraries.contains(prefix + "Frameworks/GameAssembly.dylib") else { return [] }
            let base = prefix + "Resources/Data/Managed/"
            let paths = files.filter { path in
                guard path.hasPrefix(base) else { return false }
                let name = path.dropFirst(base.count)
                return !name.hasPrefix(".") && name.lowercased().hasSuffix(".dll") &&
                    !name.contains("/") && !name.contains(":")
            }
            guard paths.contains(base + "mscorlib.dll"), paths.contains(base + "UnityEngine.CoreModule.dll"),
                  paths.count <= 512, Set(paths.map { $0.lowercased() }).count == paths.count else { return [] }
            return paths.sorted()
        }

        static func supportsManaged(_ json: Data) -> Bool {
            guard json.count <= 256 << 10,
                  let config = try? JSONSerialization.jsonObject(with: json) as? [String: Any],
                  let options = config["runtimeOptions"] as? [String: Any],
                  let tfm = options["tfm"] as? String, ["net8.0", "net9.0", "net10.0", "net11.0"].contains(tfm),
                  let frameworks = options["includedFrameworks"] as? [[String: Any]], frameworks.count == 1,
                  let framework = frameworks.first, framework["name"] as? String == "Microsoft.NETCore.App",
                  let version = framework["version"] as? String else { return false }
            return version.hasPrefix(String(tfm.dropFirst(3)) + ".")
        }

        // Recognize the desktop player's startup menu as data. Never
        // instantiate a class or invoke a selector named by the archive.
        static func isPlayerMenu(_ data: Data) -> Bool {
            guard data.count <= 1 << 20, data.starts(with: "bplist00".utf8),
                  let archive = try? PropertyListSerialization.propertyList(from: data, format: nil) as? [String: Any],
                  archive["$archiver"] as? String == "NSKeyedArchiver",
                  let top = archive["$top"] as? [String: Any], top["IB.objectdata"] != nil,
                  let items = archive["$objects"] as? [Any], items.count <= 4096 else { return false }
            let strings = Set(items.compactMap { $0 as? String })
            let classes = Set(items.compactMap { ($0 as? [String: Any])?["$classname"] as? String })
            return strings.isSuperset(of: ["PlayerApplication", "PlayerAppDelegate", "delegate",
                                            "m_FullscreenMenuItem", "m_HideMenuItem", "m_QuitMenuItem"]) &&
                classes.isSuperset(of: ["NSIBObjectData", "NSCustomObject", "NSNibOutletConnector", "NSMenuItem"])
        }

        /// Only the data-only native inspector enumerates the transitive images.
        /// Never interpret framework names from the UI or a local JSON sidecar.
        func verify(manifests: [DepotManifest], in directory: URL,
                    inspect: (URL, [String]) throws -> Images) throws -> Verified {
            let root = directory.resolvingSymlinksInPath()
            guard manifests.count == depots.count, Set(manifests.map(\.depotID)).count == depots.count,
                  manifests.allSatisfy({ depots[$0.depotID] == $0.manifestGID && !$0.files.isEmpty }) else {
                throw Failure.source
            }
            let files = try DeckMacFiles(manifests, in: root)
            try files.verifyLinks(in: root)
            let main: URL, prefix: String, program: String
            switch entry {
            case let .application(bundle):
                guard let name = files.application(bundle, in: root),
                      let file = DeckMacBundle.executable(in: root, bundle: name) else { throw Failure.installation }
                main = file
                prefix = name + "/Contents/"
                program = prefix + "MacOS/" + file.lastPathComponent
            case let .standalone(executable):
                guard DeckMacGame.Entry(executable) == entry else { throw Failure.unsupported }
                let matches = manifests.flatMap { manifest in
                    manifest.files.filter { !$0.isDirectory && $0.linkTarget == nil &&
                        !$0.filename.contains("/") && $0.filename.caseInsensitiveCompare(executable) == .orderedSame }
                }
                guard matches.count == 1, let file = matches.first else { throw Failure.undeclared }
                prefix = ""
                program = file.filename
                main = root.appendingPathComponent(program)
            }
            // GuestLink supplies realpath() names. Foundation can spell the
            // same container /var/... while the loader uses /private/var/....
            // Compare in the loader's namespace, then use only manifest keys
            // to open files. Never strip a prefix or follow an unlisted link.
            guard let resolved = realpath(root.path, nil) else { throw Failure.path }
            defer { free(resolved) }
            guard let physical = String(validatingUTF8: resolved) else { throw Failure.path }
            let loaderRoot = physical + "/"
            var index = [String: DepotManifest.FileEntry]()
            for manifest in manifests {
                for file in manifest.files where (prefix.isEmpty || file.filename.hasPrefix(prefix)) && !file.isDirectory && file.linkTarget == nil {
                    guard file.flags & DepotManifest.customExecutableFlag == 0 else { throw Failure.unsupported }
                    guard index.updateValue(file, forKey: file.filename) == nil else { throw Failure.source }
                }
            }
            func check(_ relative: String) throws -> String {
                guard let file = index[relative] else { throw Failure.undeclared }
                return try DeckMacTrial.verify(file, in: root)
            }
            var hashes = [String: String]()
            if !prefix.isEmpty {
                let plist = prefix + "Info.plist"
                hashes[loaderRoot + plist] = try check(plist)
            }
            let executableDigest = try check(program)
            switch DeckMacBundle.architecture(of: main) {
            case .apple: break
            case .intel64: throw Failure.intel64
            case .intel32: throw Failure.intel32
            case .script: throw Failure.script
            case .unknown: throw Failure.architecture
            }
            try Task.checkCancellation()
            // Managed players open their runtime by path after entry. Only
            // plan modules explicitly present in this game's Steam base depots.
            let candidates = prefix.isEmpty ? [] : Self.runtimeFiles(in: index.keys, prefix: prefix)
            guard candidates.count <= 128 else { throw Failure.dependencies }
            let extras = try candidates.filter { path in
                try Task.checkCancellation()
                let relative = String(path.dropFirst(prefix.count))
                guard Self.unityModule(relative) || Self.fmLibraries.contains(relative) else { return true }
                let file = root.appendingPathComponent(path)
                guard DeckMacBundle.isRegularFile(file, under: root) else { throw Failure.installation }
                return DeckMacBundle.isArmMacLibrary(file)
            }
            guard extras.count <= 64 else { throw Failure.dependencies }
            let requested = extras.map { loaderRoot + $0 }
            let graph = try inspect(main, requested)
            guard Set(requested).isSubset(of: graph.libraries) else { throw Failure.dependencies }
            guard DeckMacCodeSpace(imageBytes: graph.imageBytes) != nil else { throw Failure.limit }
            guard graph.libraries.count <= 64 else { throw Failure.dependencies }
            let executable = loaderRoot + program
            hashes[executable] = executableDigest
            for file in graph.libraries {
                guard file.hasPrefix(loaderRoot + prefix), hashes[file] == nil,
                      file.utf8.count < PATH_MAX else { throw Failure.path }
                let relative = String(file.dropFirst(loaderRoot.count))
                hashes[file] = try check(relative)
            }
            // Some engines link UnityPlayer directly. extras contains only
            // explicitly requested plug-ins, so classify using the complete
            // graph, after checking every library against the Steam manifest.
            let linked = graph.libraries.map { String($0.dropFirst(loaderRoot.count)) }
            let managed = Self.managedFiles(in: index.keys, libraries: linked, prefix: prefix)
            var assemblies = [String: String]()
            if let config = managed.first(where: { $0.hasSuffix(".runtimeconfig.json") }),
               let file = index[config], file.size <= 256 << 10 {
                var json = Data()
                let digest = try DeckMacTrial.verify(file, in: root) { json.append($0) }
                if Self.supportsManaged(json) {
                    assemblies[loaderRoot + config] = digest
                    var remaining: UInt64 = 384 << 20
                    for name in managed where name != config {
                        try Task.checkCancellation()
                        guard let file = index[name], file.size <= remaining else { throw Failure.dependencies }
                        remaining -= file.size
                        assemblies[loaderRoot + name] = try check(name)
                    }
                }
            }
            if assemblies.isEmpty,
               let framework = Bundle.main.privateFrameworksURL?.appendingPathComponent("libGLaDiOSMono.dylib"),
               FileManager.default.fileExists(atPath: framework.path) {
                let scripts = Self.unityAssemblies(in: index.keys, libraries: linked, prefix: prefix)
                var remaining: UInt64 = 384 << 20
                for name in scripts {
                    try Task.checkCancellation()
                    guard let file = index[name], file.size <= remaining else { throw Failure.dependencies }
                    remaining -= file.size
                    assemblies[loaderRoot + name] = try check(name)
                }
            }
            var usesPlayerMenu = false
            if !prefix.isEmpty && hashes[loaderRoot + prefix + "Frameworks/UnityPlayer.dylib"] != nil {
                // A compiled nib can be a single file or a directory.
                for locale in ["", "Base.lproj/"] {
                    let menu = prefix + "Resources/" + locale + "MainMenu.nib"
                    guard let file = index[menu] ?? index[menu + "/keyedobjects.nib"], file.size <= 1 << 20 else { continue }
                    var data = Data()
                    _ = try DeckMacTrial.verify(file, in: root) { data.append($0) }
                    usesPlayerMenu = Self.isPlayerMenu(data)
                    break
                }
            }
            return Verified(executable: executable, hashes: hashes, imageBytes: graph.imageBytes,
                            supplemental: requested, usesPlayerMenu: usesPlayerMenu, managed: assemblies)
        }
    }

    struct Images: Sendable {
        let imageBytes: Int
        let libraries: [String]
    }

    /// Ephemeral, scoped to a single launch. The runtime rechecks each opened
    /// file before its bytes can be used after the JIT helper returns.
    struct Verified: Sendable {
        let executable: String
        let hashes: [String: String]
        let imageBytes: Int
        let supplemental: [String]
        let usesPlayerMenu: Bool
        let managed: [String: String]
    }

    private static func verify(_ file: DepotManifest.FileEntry, in root: URL,
                               capture: ((Data) -> Void)? = nil) throws -> String {
        let url = root.appendingPathComponent(file.filename)
        guard file.size > 0, file.size <= 2 << 30, !file.chunks.isEmpty else { throw Failure.source }
        guard DeckMacBundle.isRegularFile(url, under: root) else { throw Failure.installation }
        let fd = open(url.path, O_RDONLY | O_NOFOLLOW | O_CLOEXEC)
        guard fd >= 0 else { throw Failure.installation }
        let handle = FileHandle(fileDescriptor: fd, closeOnDealloc: true)
        defer { try? handle.close() }
        var s = stat()
        guard fstat(fd, &s) == 0, s.st_mode & S_IFMT == S_IFREG, s.st_nlink == 1 else { throw Failure.path }
        guard s.st_size == file.size else { throw Failure.integrity }
        var offset: UInt64 = 0
        var digest = SHA256()
        for chunk in file.chunks.sorted(by: { $0.offset < $1.offset }) {
            try Task.checkCancellation()
            let count = Int(chunk.uncompressedSize)
            guard chunk.offset == offset, count > 0, count <= 16 << 20, chunk.sha.count == 20,
                  UInt64(count) <= file.size - offset else { throw Failure.source }
            try autoreleasepool {
                guard let block = try handle.read(upToCount: count), block.count == count,
                      Data(Insecure.SHA1.hash(data: block)) == chunk.sha else { throw Failure.integrity }
                digest.update(data: block)
                capture?(block)
            }
            offset += UInt64(count)
        }
        guard offset == file.size else { throw Failure.source }
        return digest.finalize().map { String(format: "%02x", $0) }.joined()
    }
}

/// A client may request a desktop service on its own startup thread and
/// exit before the main run loop has processed any events. Serialize these
/// numeric hints with first visibility. A failed service alone is only
/// advisory once a window opens. Some games continue in single player.
@objc(DeckMacLaunchObservation)
final class DeckMacLaunchObservation: NSObject, @unchecked Sendable {
    private typealias Startup = DeckMacTrial.Startup
    private struct Attempt {
        let record: Startup
        let id: UInt32
        let build: UInt32
    }
    static let shared = DeckMacLaunchObservation()
    private let lock = NSLock()
    private var attempt: Attempt?
    private var openedAt: TimeInterval?
    private var visible: Bool { openedAt != nil }
    private var onChange: (@MainActor @Sendable () -> Void)?
    private var steamResult: Int32?
    private var missingClient = false
    private var initialStage: Startup.Issue = .interrupted
    private var beforeClientFailure: Startup.Issue?
    private var generation: UInt64 = 0
    private var refreshPending = false
    // Control 21225456 opens a black window and can exit before the
    // first menu. Do not infer play from this build's window lifetime.
    private var needsInput: Bool { attempt?.id == 870780 && attempt?.build == 21225456 }
    private var firstPress = false
    private var marked = false
    private var menuTest = false

    // A Unity splash screen is a window too. Count real guest interaction
    // straight away, with a fallback for cutscenes and hardware controllers
    // that send neither mouse nor keyboard events.
    static let recentDelay: TimeInterval = 15
    func claimRecent(blocked: Bool, at time: TimeInterval = ProcessInfo.processInfo.systemUptime) -> Bool {
        lock.lock()
        defer { lock.unlock() }
        guard let openedAt, !blocked, !missingClient, !marked, !menuTest,
              firstPress || (!needsInput && (steamResult ?? 0) == 0 && time - openedAt >= Self.recentDelay)
        else { return false }
        marked = true
        return true
    }

    var clientPrompt: Bool {
        lock.lock()
        defer { lock.unlock() }
        return visible && missingClient
    }

    var checkingMenu: Bool {
        lock.lock()
        defer { lock.unlock() }
        return visible && menuTest
    }

    var manualHelp: String? {
        lock.lock()
        defer { lock.unlock() }
        if visible && menuTest {
            return deckText("本次仅通过 USB 测试启动。请停在主菜单，不要开始游戏或读取存档。可直接点按键以外的空白区域。辅助程序不会转发云存档、写入成就或签发游戏会话票据。",
                "This USB test only checks startup. Stay at the main menu. Don’t start a game or load a save. You can tap outside the buttons. The helper won’t forward cloud saves, write achievements or issue game session tickets.")
        }
        guard visible, let result = steamResult, result != 0 else { return nil }
        let reason = result == 2 ? deckText("游戏未找到桌面 Steam 客户端。", "The game couldn’t find the Steam desktop client.") : deckText("游戏的 Steam 组件初始化失败。", "The game’s Steam component failed to initialize.")
        return DeckLanguage.sentences(reason, deckText("应用内登录可下载游戏，无法提供桌面客户端的全部服务。能进入游戏时可继续单机游玩。若一直停在加载画面，可能需要桌面 Steam 客户端，反复修复文件通常无效。",
                "Signing in here enables downloads. Some desktop services are unavailable. You can keep playing offline if the game starts. If it stays on the loading screen, it may need the desktop Steam client. Repeated repairs are unlikely to help."))
    }

    func start(_ record: DeckMacTrial.Startup, id: UInt32, build: UInt32,
               onChange: (@MainActor @Sendable () -> Void)? = nil) {
        lock.lock()
        defer { lock.unlock() }
        openedAt = nil
        generation &+= 1
        self.onChange = onChange
        let stage = record.lastIssue(Int(id), build: build)
        initialStage = stage == .unity ? .unity : .interrupted
        refreshPending = false
        missingClient = false
        beforeClientFailure = nil
        firstPress = false
        menuTest = false
        marked = false
        steamResult = nil
        attempt = Attempt(record: record, id: id, build: build)
    }

    func opened(keepingIssue: Bool = false, at time: TimeInterval = ProcessInfo.processInfo.systemUptime) {
        lock.lock()
        defer { lock.unlock() }
        guard let a = attempt, !visible else { return }
        openedAt = time
        guard !keepingIssue, let last = a.record.lastIssue(Int(a.id), build: a.build) else { return }
        switch last {
        case .interrupted, .unity, .monoLoading, .steamInit, .steamClient, .desktopGL, .codeSpace:
            if !missingClient { a.record.finish(a.id) }
        default: break // Independent engine failures survive a splash window.
        }
    }

    // Main-thread stage updates and worker reports share the same lock.
    // A later Mono progress hint cannot erase a missing-client report.
    func record(_ issue: DeckMacTrial.Startup.Issue) {
        lock.lock()
        defer { lock.unlock() }
        guard let a = attempt else { return }
        if issue == .monoLoading {
            initialStage = issue
            if missingClient || nativeHint != nil { return }
        }
        a.record.begin(a.id, build: a.build, issue: issue)
    }

    // Resolve only this attempt's evidence. A generic nonzero exit does
    // not establish that Steam failed, even if a previous attempt did.
    func issueOnReturn(_ status: Int32, monitor: DeckMacTrial.Startup.Monitor) -> DeckMacTrial.Startup.Issue? {
        lock.lock()
        defer { lock.unlock() }
        guard status == 6, !visible, attempt != nil else { return nil }
        if let persistent = monitor.persistent { return persistent }
        if monitor.menuFailed { return .applicationMenu }
        return missingClient ? .steamClient : nativeHint
    }

    func stop() {
        lock.lock()
        defer { lock.unlock() }
        attempt = nil
        onChange = nil
        missingClient = false
        beforeClientFailure = nil
        openedAt = nil
        steamResult = nil
    }

    @objc(observeDesktopService:result:)
    static func observe(_ service: Int32, result: Int32) {
        shared.note(service, result: result)
    }

    // Called under lock. Coalesce bursts, then read the latest state on
    // the main queue. Never call the UI while holding the observation lock.
    private func requestRefresh() {
        guard visible, onChange != nil, !refreshPending else { return }
        refreshPending = true
        let expected = generation
        DispatchQueue.main.async { [weak self] in
            self?.deliverRefresh(for: expected)
        }
    }

    @MainActor private func deliverRefresh(for expected: UInt64) {
        lock.lock()
        guard generation == expected else { lock.unlock(); return }
        refreshPending = false
        let refresh = onChange
        lock.unlock()
        refresh?()
    }

    // Pre-window hints are provisional. Recompute from the most recent
    // native result when a concurrent managed client check recovers.
    private var nativeHint: Startup.Issue? {
        guard let result = steamResult, result != 0 else { return nil }
        return result == 2 ? .steamClient : .steamInit
    }

    private func clientChanged(_ absent: Bool, during a: Attempt) {
        guard missingClient != absent else { return }
        missingClient = absent
        defer { requestRefresh() }
        let last = a.record.lastIssue(Int(a.id), build: a.build)
        if absent {
            switch last {
            case nil:
                // A marker for a different build is never ours to replace.
                guard !FileManager.default.fileExists(atPath: a.record.file(a.id).path) else { return }
                beforeClientFailure = initialStage
            case .interrupted, .unity, .monoLoading, .desktopGL:
                beforeClientFailure = last
            case .steamInit, .steamClient:
                // An early native failure can already have written the same
                // category. Once visible it may be confirmed exit evidence.
                guard !visible else { return }
                beforeClientFailure = initialStage
            default: return
            }
            if last != .steamClient { a.record.begin(a.id, build: a.build, issue: .steamClient) }
        } else {
            defer { beforeClientFailure = nil }
            guard let previous = beforeClientFailure, last == .steamClient else { return }
            if visible {
                a.record.finish(a.id)
            } else {
                let next = nativeHint ?? previous
                if next != last { a.record.begin(a.id, build: a.build, issue: next) }
            }
        }
    }

    private func note(_ service: Int32, result: Int32) {
        lock.lock()
        defer { lock.unlock() }
        guard let a = attempt else { return }
        if service == 6 {
            if result == 1 && !visible { menuTest = true }
            return
        }
        if service == 5 {
            if result == 0 || result == 1 { clientChanged(result == 0, during: a) }
            return
        }
        if service == 4 {
            guard result == 1, visible, !firstPress else { return }
            firstPress = true
            requestRefresh()
            return
        }
        if service == 1 && (0...3).contains(result) && steamResult != result {
            steamResult = result
            requestRefresh()
        }
        // Never infer failure from a blank window, elapsed time or a missing
        // optional service. Require the guest's own nonzero exit as well.
        if service == 3 {
            guard result != 0, !marked, let openedAt,
                  (0...60).contains(ProcessInfo.processInfo.systemUptime - openedAt),
                  let nativeHint, !FileManager.default.fileExists(atPath: a.record.file(a.id).path) else { return }
            a.record.begin(a.id, build: a.build, issue: nativeHint)
            return
        }
        guard !visible, !missingClient, let last = a.record.lastIssue(Int(a.id), build: a.build) else { return }
        let next: Startup.Issue
        switch (service, result) {
        // ESteamAPIInitResult. NoSteamClient alone identifies an absent client.
        case (1, 0):
            guard last == .steamInit || last == .steamClient else { return }
            next = initialStage
        case (1, 1...3):
            guard let nativeHint else { return }
            next = nativeHint
        case (2, 1): next = .desktopGL
        default: return
        }
        switch last {
        case .interrupted, .unity, .monoLoading, .desktopGL, .steamInit, .steamClient: break
        default: return
        }
        if next != last { a.record.begin(a.id, build: a.build, issue: next) }
    }
}
#endif
