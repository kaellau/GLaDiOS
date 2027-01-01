// SPDX-License-Identifier: GPL-3.0-only
#if !IDECK_PREVIEW && canImport(UIKit)
import Combine
import SwiftUI
import UIKit
import os

/// One guest per GLaDiOS process. The Mac event loop owns its own UIKit
/// windows, so do not create a Windows desktop or run Wine's exit hooks.
@MainActor enum DeckMacPlayer {
    struct Install {
        let match: DeckMacPorts.Match
        let owner: String
        let root: URL
        let entry: LibraryEntry
        let onDemand: Bool

        @MainActor func current() throws -> Bool {
            guard owner == SteamOwnedLibrary.shared.deckMacOwner,
                  let game = SteamGamesModel.shared.games.first(where: { $0.id == Int(match.appID) })
            else { return false }
            let (url, latest, _) = try DeckMacPorts.resolve(game)
            return url == root && latest == match && game.deckMacOnDemand == onDemand
        }

        @MainActor func source() async throws -> DeckMacStream? {
            guard onDemand else { return nil }
            guard match.profile == .baldursGate, try current() else { throw DeckMacStorage.invalid }
            let root = self.root
            let plan = try await SteamOwnedLibrary.shared.deckPackSource()
            return try await Task.detached(priority: .userInitiated) {
                try DeckMacStream(root: root, manifest: plan.manifest) { chunk, seed in
                    try await DepotDownloader.fetchCDNChunk(chunk, plan: plan, path: nil, attempts: 5, seed: seed)
                }
            }.value
        }
    }

    // The accepted library action can wait for a dismiss animation before
    // resolving its current installation. The window belongs to that action,
    // and is offered only inside its synchronous start callback.
    private static var handoff: DeckMacLaunch?
    // Keep controller commands out of the library while the details sheet
    // dismisses. The sheet transition owns this cover until handOver.
    private static weak var dismissalCover: DeckMacLaunch?

    static func coverForDismissal(_ game: BCDGame) -> DeckMacLaunch? {
        guard case .steam(let id)? = BCDLiveID.parse(game.id),
              let appID = UInt32(exactly: id), DeckMacPorts.port(appID) == nil,
              let installed = SteamGamesModel.shared.games.first(where: { $0.id == id }),
              DeckMacPorts.installed(installed, owned: SteamOwnedLibrary.shared.game(id)), !busy, free,
              let scene = UIApplication.shared.bcdAppScenes.first(where: {
                  $0.activationState == .foregroundActive && $0.keyWindow?.rootViewController?.presentedViewController != nil
              }) else { return nil }
        let cover = DeckMacLaunch(game: game, scene: scene, connecting: !installed.deckMacReady, passive: true)
        dismissalCover = cover
        return cover
    }

    static func handOver(_ cover: DeckMacLaunch?, start: () -> Void) {
        guard let cover else { start(); return }
        handoff = cover
        defer {
            handoff = nil
            if dismissalCover === cover { dismissalCover = nil }
            if pending !== cover { cover.finish() }
        }
        start()
    }

    private static var pending: DeckMacLaunch?
    private(set) static var running = false
    static var busy: Bool { pending != nil || running }
    private static var free: Bool {
        !running && LibraryModel.shared.current == nil && !LibraryModel.shared.launching &&
            wine_process_is_running() == 0 && wineserver_is_running() == 0 && !StikJITHelper.poolTaken
    }

    struct Prepared {
        let space: DeckMacCodeSpace
        let packs: DeckMacStream?
        let trial: DeckMacTrial.Verified?
        let cover: DeckMacLaunch
        var fmAccount: UInt64? = nil
    }

    // Also called when the common JIT coordinator returns a setup request
    // instead of invoking the pending Play. The launch window must return
    // focus before the library presents the setup sheet or the error.
    static func jitCanceled() {
        pending?.finish()
        pending = nil
    }

    static func routeCommand(_ name: String) -> Bool {
        // Closing a failure screen clears pending synchronously. The same
        // button must not also activate the newly exposed library selection.
        guard let pending else { return running || dismissalCover?.active == true }
        pending.command(name)
        return true
    }

    private static func failed(_ message: String, on cover: DeckMacLaunch) {
        if cover.showFailure(message, dismiss: { [weak cover] in
            if pending === cover { pending = nil }
        }) {
            pending = cover
        } else {
            if pending === cover { pending = nil }
            cover.finish()
            LibraryModel.shared.error = message
        }
    }

    static func check(_ install: Install, ready: @escaping @MainActor (Prepared) -> Void) {
        let library = LibraryModel.shared
        guard !busy, free, library.startingJIT == nil else {
            if !busy && library.startingJIT == nil { library.restartNotice = LibraryModel.restartMessage }
            return
        }
        guard !DeckJITNetwork.shared.busy else {
            library.error = DeckVPNError.busy.localizedDescription
            return
        }
        guard DeckMacEngine.available else {
            library.error = deckText("未找到内置 Mac 运行环境，请重新安装完整版 GLaDiOS。", "The built-in Mac runtime is missing. Reinstall the full version of GLaDiOS.")
            return
        }
        guard let scene = handoff?.scene ?? UIApplication.shared.bcdAppScenes.first(where: { $0.activationState == .foregroundActive }),
              scene.activationState == .foregroundActive else {
            library.error = deckText("请返回游戏库再启动 Mac 版。", "Return to your library to start the Mac version.")
            return
        }
        let game = BCDLiveSessionArt.game(for: install.entry, dockAppID: Int(install.match.appID))
        let state: DeckMacLaunch
        if let handoff, handoff.adopt(game, in: scene, connecting: install.match.profile == nil) {
            state = handoff
        } else {
            state = DeckMacLaunch(game: game, scene: scene, connecting: install.match.profile == nil)
        }
        pending = state
        library.startingJIT = install.entry.id
        Task {
            let session: Prepared
            do {
                session = try await prepare(install, state: state)
                let foreground = await state.awaitForeground()
                guard !state.canceled else { throw CancellationError() }
                guard foreground, free else {
                    throw SteamFileError.invalid(deckText("请回到前台后重新启动游戏。", "Return to the app and start the game again."))
                }
                guard try install.current() else { throw DeckMacTrial.Failure.changed }
            } catch {
                guard pending === state else { return }
                guard libraryEntryPending(install) else { jitCanceled(); return }
                library.startingJIT = nil
                // Steam may cancel an individual lookup or invalidate an on-demand
                // plan. Only the user canceling this launch should dismiss it silently.
                if state.canceled { jitCanceled(); return }
                if let reason = error as? DeckMacTrial.Failure {
                    LogStore.shared.log("[mac] preparation failed app=\(install.match.appID) reason=\(reason.rawValue)")
                }
                let message: String
                if error is CancellationError || (error as? URLError)?.code == .cancelled {
                    message = deckText("启动准备已中断。请检查网络连接、Steam 登录状态和下载进度后重试。",
                                       "Launch preparation was interrupted. Check your connection, Steam sign-in and downloads, then try again.")
                } else if error is DeckMacTrial.Failure || error is DeckMacEngine.Failure || error is SteamFileError {
                    message = error.localizedDescription
                } else if (error as? POSIXError)?.code == .ENOSPC {
                    message = deckText("可用空间不足。按需下载要为系统预留 4 GiB。请释放空间后重试。", "Not enough space. On-demand downloads require 4 GiB of free space for the system. Free up space and try again.")
                } else if !install.onDemand {
                    message = DeckMacTrial.Failure.source.localizedDescription
                } else {
                    message = deckText("无法准备 Steam 按需下载。请检查网络、游戏授权和安装文件。已校验的资源会保留。", "Couldn’t prepare on-demand Steam downloads. Check your connection, game license and installation. Verified files were kept.")
                }
                failed(message, on: state)
                return
            }
            guard pending === state else { return }
            guard libraryEntryPending(install) else { jitCanceled(); return }
            // The connection may have changed while Steam verified the files.
            // Do not leave this launch marked as waiting if JIT cannot take it.
            guard !DeckJITNetwork.shared.busy else {
                library.startingJIT = nil
                failed(DeckVPNError.busy.localizedDescription, on: state)
                return
            }
            state.advance(.preparing, deckText("请保持应用在前台，系统可能会打开连接工具。", "Keep GLaDiOS in the foreground. The system may open the connection tool."))
            ready(session)
        }
    }

    private static func prepare(_ install: Install, state: DeckMacLaunch) async throws -> Prepared {
        let scene = state.scene
        let task = Task { () throws -> Prepared in
            try Task.checkCancellation()
            let root = install.root, onDemand = install.onDemand
            if install.match.profile != nil {
                state.advance(.checking, deckText("正在核对程序、动态库和资源文件…", "Checking the app, libraries and game files…"))
            }
            if case .trial(let record) = install.match {
                guard scene.activationState == .foregroundActive, try install.current() else { throw DeckMacTrial.Failure.changed }
                state.advance(.connecting, DeckMacLaunch.checkingVersion)
                let (source, manifests) = try await DeckMacTrial.lookup {
                    state.message = deckText("Steam 连接中断，正在重试…", "Steam disconnected. Retrying…")
                    try await Task.sleep(nanoseconds: 1_500_000_000)
                    guard scene.activationState == .foregroundActive, try install.current() else {
                        throw DeckMacTrial.Failure.changed
                    }
                } request: {
                    try await SteamOwnedLibrary.shared.deckTrialSource(record, owner: install.owner)
                }
                let verifiedAccount = SteamOwnedLibrary.shared.fmSession.steamID
                try Task.checkCancellation()
                state.advance(.checking, deckText("正在检查处理器架构和运行库…", "Checking processor architecture and libraries…"))
                let check = Task.detached(priority: .userInitiated) {
                    try source.verify(manifests: manifests, in: root, inspect: DeckMacEngine.inspect)
                }
                let verified = try await withTaskCancellationHandler(operation: { try await check.value },
                                                                       onCancel: { check.cancel() })
                try Task.checkCancellation()
                guard let space = DeckMacCodeSpace(imageBytes: verified.imageBytes) else { throw DeckMacTrial.Failure.limit }
                LogStore.shared.log("[mac] verified app=\(record.appID) build=\(record.buildID) files=\(verified.hashes.count) managed=\(verified.managed.count)")
                if [4530410, 4530370].contains(record.appID), SteamOwnedLibrary.cloudEnabled {
                    let app = Int(record.appID)
                    let library = SteamOwnedLibrary.shared
                    // The launch cover hides Home during the pre-game check.
                    // Observe this sync only, including a startup transfer already in flight.
                    let watch = library.$cloud.map { $0[app]?.phase }.removeDuplicates().sink { phase in
                        let note: String
                        switch phase {
                        case .uploading(let done, let total):
                            note = deckText("正在上传云存档", "Uploading cloud saves") + " \(done)/\(total)"
                        case .downloading(let done, let total):
                            note = deckText("正在下载云存档", "Downloading cloud saves") + " \(done)/\(total)"
                        default:
                            note = deckText("正在检查 FM27 Steam 云存档…", "Checking FM27 Steam Cloud saves…")
                        }
                        state.advance(.checking, note)
                    }
                    defer { watch.cancel() }
                    try await library.fmPrepare(app)
                    try Task.checkCancellation()
                }
                return Prepared(space: space, packs: nil, trial: verified, cover: state, fmAccount: verifiedAccount)
            }
            guard let profile = install.match.profile, let space = DeckMacCodeSpace(imageBytes: profile.imageBytes) else {
                throw SteamFileError.invalid(DeckMacSparse.Message.mismatch())
            }
            let verification = await Task.detached(priority: .userInitiated) {
                profile.verifyDetailed(in: root, onDemand: onDemand)
            }.value
            switch verification {
            case .ok:
                break
            case .invalid:
                throw SteamFileError.invalid(DeckMacSparse.Message.mismatch())
            case .sparse(let sparseFiles):
                LogStore.shared.log("[mac] sparse check app=\(profile.rawValue) files=\(sparseFiles.count) holes=\(sparseFiles.reduce(0) { $0 + $1.holes.count })")
                try Task.checkCancellation()
                guard libraryEntryPending(install) else { throw CancellationError() }
                state.advance(.checking, DeckMacSparse.Message.verifying())
                let manifests: [DepotManifest]
                do {
                    manifests = try await DeckMacTrial.lookup {
                        state.message = DeckMacSparse.Message.retrying()
                        try await Task.sleep(nanoseconds: 1_500_000_000)
                        guard scene.activationState == .foregroundActive, try install.current() else {
                            throw DeckMacTrial.Failure.changed
                        }
                    } request: {
                        try await SteamOwnedLibrary.shared.deckProfileManifests(profile, owner: install.owner)
                    }
                } catch DeckMacTrial.Failure.connection {
                    throw SteamFileError.invalid(DeckMacSparse.Message.connection())
                } catch DeckMacTrial.Failure.rateLimit {
                    throw SteamFileError.invalid(DeckMacSparse.Message.rateLimit())
                }
                try Task.checkCancellation()
                let check = Task.detached(priority: .userInitiated) {
                    try DeckMacSparse.verify(sparseFiles, expectedDepots: profile.depots,
                                             manifests: manifests, in: root)
                }
                let verified = try await withTaskCancellationHandler(operation: { try await check.value },
                                                                     onCancel: { check.cancel() })
                guard verified else {
                    LogStore.shared.log("[mac] sparse rejected app=\(profile.rawValue)")
                    throw SteamFileError.invalid(DeckMacSparse.Message.mismatch())
                }
                LogStore.shared.log("[mac] sparse verified app=\(profile.rawValue)")
            }
            try Task.checkCancellation()
            guard libraryEntryPending(install) else { throw CancellationError() }
            if onDemand { state.message = deckText("正在连接 Steam…", "Connecting to Steam…") }
            let packs = try await install.source()
            try await packs?.prepare { status in
                await MainActor.run {
                    state.resources(checked: status.checked, total: status.total, received: status.received)
                }
            }
            try Task.checkCancellation()
            return Prepared(space: space, packs: packs, trial: nil, cover: state)
        }
        state.allowCancellation { task.cancel() }
        let result = await task.result
        guard !state.canceled else { throw CancellationError() }
        return try result.get()
    }

    private static func libraryEntryPending(_ install: Install) -> Bool {
        LibraryModel.shared.startingJIT == install.entry.id
    }

    static func play(_ install: Install, prepared: Prepared, claimSession: @escaping @MainActor () -> Void) {
        guard pending === prepared.cover else { return }
        if libraryEntryPending(install) { LibraryModel.shared.startingJIT = nil }
        Task {
            let foreground = await prepared.cover.awaitForeground()
            guard pending === prepared.cover else { return }
            guard foreground, free, StikJITHelper.ready, (prepared.packs != nil) == install.onDemand,
                  (prepared.trial == nil) == (install.match.profile != nil), (try? install.current()) == true else {
                DeckJITNetwork.shared.finish(reason: "mac.canceled")
                failed(deckText("启动条件已变化。请确认游戏已安装并已登录 Steam，再点开始游戏。", "Launch conditions changed. Check that the game is installed and you’re signed in to Steam, then tap Play."), on: prepared.cover)
                return
            }
            begin(install, prepared: prepared, claimSession: claimSession)
        }
    }

    private static func begin(_ install: Install, prepared: Prepared, claimSession: () -> Void) {
        let library = LibraryModel.shared
        let progress = prepared.cover
        let scene = progress.scene
        claimSession()
        running = true
        pending = nil
        progress.advance(.launching)
        LibraryController.shared.configure(enabled: true, ownsInput: false)
        GamepadInput.shared.beginMacSession()
        let fm = DeckFM27Steam(install, scene: scene, verifiedAccount: prepared.fmAccount)
        SteamOwnedLibrary.shared.sessionChanged(active: true)
        let id = install.match.appID
        DeckStickPreferences.shared.select("mac." + String(id), pointer: true)
        LogStore.shared.log("[mac] preparing JIT app=\(id) build=\(install.match.buildID)")
        let lock = BCDOrientationLock.shared
        let previousOrientation = lock.choice
        lock.begin(.landscape, playing: true)
        Task {
            defer {
                if pending !== progress { progress.finish() }
                running = false
                lock.end(restoring: previousOrientation)
                LibraryController.shared.configure(enabled: true, ownsInput: true)
                GamepadInput.shared.endMacSession()
                SteamOwnedLibrary.shared.sessionChanged(active: false)
                if fm != nil {
                    Task {
                        await fm?.finish()
                        let account = SteamOwnedLibrary.shared
                        if account.deckMacOwner == install.owner && SteamOwnedLibrary.cloudEnabled {
                            await account.syncCloud(Int(id))
                        }
                    }
                }
            }
            do {
                let space = prepared.space
                let pool = try await Task.detached(priority: .userInitiated) { try allocate(space) }.value
                guard scene.activationState == .foregroundActive, try install.current() else {
                    throw SteamFileError.invalid(deckText("游戏安装或前台状态已变化。", "The installation changed or the app left the foreground."))
                }
                DeckMacSession.deckLaunchScene = scene
                defer { DeckMacSession.deckLaunchScene = nil }
                let engine = try DeckMacEngine.open(packs: prepared.packs)
                let markPlayed = {
                    var played = install.entry
                    played.lastPlayed = Date()
                    library.save(played)
                }
                progress.advance(.loading, DeckMacLaunch.waitingForWindow)
                let panel = scene.screen.nativeBounds.size
                let available = os_proc_available_memory() >> 20
                let compact = install.match.profile == .baldursGate && available > 0 && available < 4096
                let size = DeckMacSession.mode(panel: panel, pixelLimit: compact ? 368_640 : .max)
                let mode = "\(Int(size.width))x\(Int(size.height))"
                LogStore.shared.log("[mac] starting app=\(id) display=\(mode)")
                DeckMacSession.session = DeckMacSessionInfo(id: id, title: progress.title, mode: mode,
                                                            defaults: BCDHUDState.everyGame)
                defer { DeckMacSession.session = nil }
                // Leave the main queue before entering AppKit's nested event
                // loop. GCD cannot drain a second main-queue block from one.
                let status = await engine.launch(id, build: install.match.buildID, root: install.root, pool: pool,
                                                 mode: mode, compact: compact, verified: prepared.trial,
                                                 didOpen: {
                                                    progress.windowPresented()
                                                    fm?.opened()
                                                    if prepared.trial == nil { markPlayed() }
                                                 },
                                                 played: markPlayed, report: { progress.report($0) })
                LogStore.shared.log("[mac] returned status=\(status)")
                if status == 0 && !DeckMacSession.openedWindow {
                    LogStore.shared.log("[mac] exited before first window")
                    failed(deckText("Mac 游戏在显示第一个窗口前退出。当前运行环境可能缺少游戏所需的组件。请完全退出 GLaDiOS 后再试。", "The Mac game quit before opening its first window. A required component may be missing. Close GLaDiOS in the app switcher and try again."), on: progress)
                } else if status == 0 {
                    library.restartNotice = LibraryModel.restartMessage
                } else {
                    if status == 9, let step = engine.missingInterface {
                        LogStore.shared.log("[mac] FM27 link stage=\(step)")
                        failed(deckText("FM27 启动在载入阶段中断（\(step)）。请记录此提示并完全退出 GLaDiOS。无需重新下载游戏。",
                                        "FM27 stopped during Mac runtime setup (\(step)). Save this message and close GLaDiOS in the app switcher. No new download is needed."), on: progress)
                    } else if status == 8 || status == 11, let name = engine.missingInterface {
                        LogStore.shared.log("[mac] missing system interface \(name)")
                        failed(DeckMacLaunch.missingInterface(name), on: progress)
                    } else {
                        failed(DeckLanguage.sentences(engine.returnIssue?.returnNote ?? failure(status),
                            deckText("请完全退出 GLaDiOS 后再启动其他游戏。",
                                     "Close GLaDiOS in the app switcher before starting another game.")), on: progress)
                    }
                }
            } catch {
                failed(DeckLanguage.sentences(error.localizedDescription,
                    deckText("请完全退出 GLaDiOS 后重试。", "Close GLaDiOS in the app switcher and try again.")), on: progress)
            }
        }
    }

    private static func failure(_ status: Int32) -> String {
        switch status {
        case 2: deckText("JIT 内存或助手释放状态异常。", "A problem occurred with JIT memory or helper cleanup.")
        case 3: deckText("游戏目录不可用。请检查安装文件和外置存储的连接。", "Game folder unavailable. Check the installation and external drive connection.")
        case 4: deckText("内置 Mac 运行环境没有完整载入。", "The built-in Mac runtime didn’t finish loading.")
        case 5: deckText("无法加载 Mac 程序或其依赖库。这个版本可能需要额外适配。", "Can’t load the Mac executable or a required library. This version may need additional support.")
        case 6: deckText("Mac 游戏在启动时返回了错误。", "The Mac game returned an error during startup.")
        case 7: deckText("启动前文件已变化。请校验 Mac 版安装。", "Files changed before launch. Verify the Mac installation.")
        case 8, 9: deckText("游戏需要的 macOS 接口或动态库暂不兼容。无需重新下载游戏。", "A required macOS interface or library isn’t supported yet. There’s no need to download the game again.")
        case 11: deckText("Mac 游戏在启动时调用了不兼容的系统接口。无需重新下载游戏。", "The Mac game called an unsupported system interface at startup. There’s no need to download it again.")
        case 12: deckText("本次 USB 测试未能连接到配对的 Mac。请核对测试版本和游戏，并在电脑上重新开始本次连接。", "Couldn’t connect to the paired Mac for this USB test. Check the build and game, then restart the connection on the Mac.")
        case 10: deckText("无法为这款游戏准备连续的 JIT 内存，或所需的动态库未能全部载入。", "Couldn’t reserve contiguous JIT memory or load all required libraries.")
        default: deckText("Mac 游戏启动中止（\(status)）。", "Mac game launch stopped (\(status)).")
        }
    }

    // Use the same signed JIT helper and network cleanup as a Windows
    // launch. No additional debugger, port, pairing or desktop app.
    nonisolated private static func allocate(_ profile: DeckMacCodeSpace) throws -> DeckMacEngine.Pool {
        let caption = StikJITHelper.announceRiskyRequest()
        let pool = StikJITHelper.allocatePool(poolSize: profile.poolBytes)
        if caption { StikJITHelper.clearRequestCaption() }
        StikJITHelper.detachDebugger()
        WireGuardLoopback.stopRelayAsync()
        guard DeckJITNetwork.afterDetach() else {
            throw SteamFileError.invalid(deckText("JIT 连接未正常结束。", "The JIT connection didn’t close cleanly."))
        }
        JITNetworkShortcut.restoreBlocking()
        guard let pool else {
            throw SteamFileError.invalid(StikJITHelper.poolFailure ?? deckText("无法为 Mac 游戏准备 JIT 内存。", "Couldn’t prepare JIT memory for the Mac game."))
        }
        guard profile.fits(pool: pool.size, gap: StikJITHelper.poolHole?.off,
                           secondGap: StikJITHelper.poolHole2?.off) else {
            throw SteamFileError.invalid(deckText("可用的连续 JIT 内存不足。", "Not enough contiguous JIT memory."))
        }
        return .init(rx: pool.rx, rw: pool.rw, length: profile.imageBytes)
    }
}

private extension DeckMacLaunch {
    func report(_ issue: DeckMacTrial.Startup.Issue) {
        let reason: String
        switch issue {
        case .codeSpace: reason = deckText("系统拒绝了游戏引擎额外申请的可执行内存。", "The system denied the game engine’s request for more executable memory.")
        case .coreCodeSpace: reason = deckText("系统拒绝了额外的 JIT 内存请求，游戏的 .NET 运行时初始化失败。", "The system denied a request for more JIT memory, so the game’s .NET runtime couldn’t start.")
        case .coreCLR: reason = deckText("游戏的 .NET 运行时初始化失败。", "The game’s .NET runtime couldn’t start.")
        case .steamClient, .steamInit, .desktopGL: return
        case .managedEntry: reason = issue.returnNote
        case .interface: reason = deckText("游戏需要的 macOS 接口或动态库暂不兼容。", "A required macOS interface or library isn’t supported yet.")
        case .interrupted, .unity, .monoLoading, .applicationMenu: return
        }
        stopped(DeckLanguage.sentences(reason,
            deckText("如果启动停在这里，请从应用切换器关闭 GLaDiOS，再打开游戏详情查看说明。",
                     "If startup stalls here, close GLaDiOS in the app switcher, then reopen the game page for details.")))
    }
}
#endif
