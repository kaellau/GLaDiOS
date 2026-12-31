"""Show Mac editions in the library and keep Steam installs and launches on the same platform."""


def integrate_library(replace, read):
    # A platform change alone must invalidate the store's snapshot. Keep this
    # independent of the selected download, installed OS and iOS launch support.
    replace("BCDStore", '    var thirtyTwoBit = false', '''    var thirtyTwoBit = false
    var hasMacVersion = false''')
    replace("BCDStore", 'a.thirtyTwoBit == b.thirtyTwoBit',
            'a.thirtyTwoBit == b.thirtyTwoBit && a.hasMacVersion == b.hasMacVersion')
    replace("BCDLiveStore", '        game.thirtyTwoBit = entry?.bits == 32',
            '''        game.thirtyTwoBit = entry?.bits == 32
        game.hasMacVersion = DeckMacPorts.canInstall(item.owned)''')

    # GOG and Epic already return platform metadata for the current account.
    # Keep the fields optional for older offline caches. Their Windows-only
    # library admission and download rules stay intact.
    gog = "BCDGOG/BCDGOGCatalog"
    replace(gog, '    var artChecked: Date?', '''    var artChecked: Date?
    var hasMacVersion: Bool?''')
    replace(gog, 'let windows = ((item["worksOn"] as? [String: Any])?["Windows"] as? Bool) ?? false',
            '''let platforms = item["worksOn"] as? [String: Any]
            let windows = platforms?["Windows"] as? Bool == true''')
    replace(gog, 'image: imageBase(item["image"] as? String)))',
            '''image: imageBase(item["image"] as? String),
                                          hasMacVersion: platforms?["Mac"] as? Bool == true))''')
    replace("BCDGOG/BCDGOG", '        updated = cache.updated',
            '        updated = products.contains { $0.hasMacVersion == nil } ? nil : cache.updated')

    epic = "BCDEpic/BCDEpicCatalog"
    replace(epic, '    var kind: Kind = .unknown', '''    var kind: Kind = .unknown
    var hasMacVersion: Bool?''')
    replace(epic, '    static let revision = 2', '    static let revision = 3  // Keep Mac platform availability.')
    replace(epic, '        var kind: BCDEpicItem.Kind', '''        var kind: BCDEpicItem.Kind
        var hasMacVersion: Bool''')
    # Share Epic's existing parser for both array and single-string releases.
    source = read(epic)
    start = source.index('        let releases = entry["releaseInfo"]')
    end = source.index('        if !platforms.isEmpty,', start)
    parser = source[start:end]
    replace(epic, 'static func kind(_ entry: [String: Any]) -> BCDEpicItem.Kind {',
            'static func kind(_ entry: [String: Any], platforms: [String]? = nil) -> BCDEpicItem.Kind {')
    replace(epic, parser, '        let platforms = platforms ?? releasePlatforms(entry)\n')
    entry = '    private static func details(_ entry: [String: Any]) -> Details? {'
    replace(epic, entry, '    private static func releasePlatforms(_ entry: [String: Any]) -> [String] {\n'
            + parser + '        return platforms\n    }\n\n' + entry)
    replace(epic, 'return Details(kind: kind(entry), title:', '''let platforms = releasePlatforms(entry)
        let mac = platforms.contains { ["mac", "macos", "osx"].contains($0.lowercased()) }
        return Details(kind: kind(entry, platforms: platforms), hasMacVersion: mac, title:''')
    replace(epic, '                item.kind = details.kind', '''                item.kind = details.kind
                item.hasMacVersion = details.hasMacVersion''')
    replace("BCDEpic/BCDEpic", '        updated = cache.updated',
            '        updated = items.contains { $0.kind == .game && $0.hasMacVersion == nil } ? nil : cache.updated')

    # Include owned, queued and installed rows without scanning the entire
    # account again per game or matching titles across stores.
    for store, rows, key in (("GOG", "gog.products", "productID"), ("Epic", "epic.games", "app")):
        live = f"BCD{store}/BCDLiveStore{store}"
        records = f'        var byEntry: [String: BCD{store}InstallRecord] = [:]'
        replace(live, records, f'''        let catalog = {rows}
        let macIDs = Set(catalog.lazy.filter {{ $0.hasMacVersion == true }}.map(\\.id))
''' + records)
        replace(live, f'in {rows} where', 'in catalog where')
        replace(live, '            game.title = record.title',
                f'            game.hasMacVersion = macIDs.contains(record.{key})\n            game.title = record.title')
        replace(live, '            games.append(game)',
                '            game.hasMacVersion = macIDs.contains(id)\n            games.append(game)')


def integrate_duo_library(replace, read):
    # The optional Duo shell keeps BCD's own filter row, counts and sort menu.
    unit = "BCDLibraryView"
    replace(unit, 'case all, installed, store(BCDStoreFront)',
            'case all, installed, pinned, nativeMac, store(BCDStoreFront)')
    replace(unit, '[.all, .installed] + BCDStoreFront', '[.all, .installed, .pinned, .nativeMac] + BCDStoreFront')
    for key, value in (('rawValue', 'installed'), ('title', 'Installed')):
        anchor = f'        case .installed: return "{value}"'
        replace(unit, anchor, anchor + f'''
        case .pinned: return DeckScope.pinned.{key}
        case .nativeMac: return DeckScope.nativeMac.{key}''')
    # Both upstream layouts switch over the shared filter enum.
    for old, new in (
        ('case .all, .installed: return true', 'case .all, .installed, .pinned, .nativeMac: return true'),
        ('        case .launcher: return 0', '''        case .pinned: return store.games.lazy.filter { !$0.isWindowsDesktop && store.deck.collections.favorites.contains($0.id) }.count
        case .nativeMac: return store.games.lazy.filter(\\.hasMacVersion).count
        case .launcher: return 0'''),
        ('            case .installed: return game.state.isInstalled', '''            case .installed: return game.state.isInstalled
            case .pinned: return store.deck.collections.favorites.contains(game.id)
            case .nativeMac: return game.hasMacVersion'''),
        ('                    savesNotice\n', '''                    savesNotice
                    if filter == .nativeMac && query.isEmpty {
                        Text(verbatim: shown.isEmpty ? DeckLibrary.macEmpty : DeckLibrary.macNote)
                            .font(BCDStyle.body(14)).foregroundStyle(BCDStyle.textSoft)
                    }
'''),
    ):
        source = read(unit)
        if source.count(old) != 2:
            raise ValueError(("Expected both BCD library layouts", old))
        replace(unit, source, source.replace(old, new))


def integrate(replace, read):
    info = "SwiftSteam/Library/SteamAppInfo"
    owned = "SteamOwnedLibrary"
    download = "SwiftSteam/Content/DepotDownloader"
    manifest = "SwiftSteam/Content/DepotManifest"
    acf = "SwiftSteam/Install/AppManifestWriter"
    fetch = "SwiftSteam/Library/SteamLibraryFetcher"
    dlc = "BCDSteamDLC/BCDSteamDLC"
    service = dlc + "Service"
    replace(info, '    var simplifiedName: String?', '''    var deckOSExtended = ""
    var simplifiedName: String?''')
    replace(info, 'info.oslist = common["oslist"] as? String ?? ""',
            '''info.oslist = common["oslist"] as? String ?? ""
            info.deckOSExtended = common["osextended"] as? String ?? ""''')

    # Cache optional facts, never a permission to launch. Old catalogs still decode.
    # Preserve the offline list, but let the ordinary foreground refresh
    # populate platform offers when upgrading from older builds. Do the
    # same if the supported builds change. No network request per game.
    replace(owned, 'var account: String; var games: [SteamOwnedGame] }',
            'var account: String; var games: [SteamOwnedGame]; var macBuilds: [DeckMacGame.Build]? }')
    replace(owned, 'owned = cache.games; libraryUpdated = cache.updated',
            r'''owned = cache.games
            let current = cache.macBuilds == DeckMacJIT.allCases.map(\.build) &&
                !cache.games.contains { $0.deckMacOffer != nil && $0.deckMacOffer?.cpu == nil }
            libraryUpdated = current ? cache.updated : nil''')
    replace(owned, 'Cache(version: 2, updated: updated, account: account, games: owned)',
            r'Cache(version: 2, updated: updated, account: account, games: owned, macBuilds: DeckMacJIT.allCases.map(\.build))')
    replace(owned, '    var workshop: Bool?', '''    var workshop: Bool?
    var deckMacDepots: [Int]?
    var deckMacOffer: DeckMacOffer?
    var deckPort: DeckMacGame.Build?''')
    replace(owned, 'let depotLanguages = Set(info.depots.map', '''deckMacOffer = DeckMacOffer(info)
        let macDepots = info.deckMacDepotIDs
        deckMacDepots = macDepots.isEmpty ? nil : macDepots
        deckPort = info.deckMacBuild(DeckMacPorts.supported(info))
        let depotLanguages = Set(info.depots.map''')
    replace(owned, r'apps.filter(\.installableOnWindows)',
            'apps.filter { $0.installableOnWindows || $0.deckOffersMac }')
    replace(owned, 'windows-installable=', 'installable=')
    integrate_library(replace, read)
    integrate_duo_library(replace, read)
    replace("BCDGamePageLive", 'if let id, !game.state.isInstalled, let owned = steam.game(id) {',
            '''if let id, !game.state.isInstalled, let original = steam.game(id) {
            let estimate = steam.dlc.report(id)?.deckInstall
            let owned = DeckMacPorts.downloadInfo(original, estimate: estimate, into: &d)
            d.deckEdition = DeckMacPorts.versionRow(original)
            d.deckMacCheckAvailable = DeckMacProbe.available(original)''')
    replace("BCDGamePageLive", "        var settings = [languageSetting(appID, owned)]", '''        var settings = [languageSetting(appID, owned)]
        if let version = DeckMacPorts.versionRow(owned) { settings.insert(version, at: 0) }''')
    replace("BCDGamePageLive", 'headline: SteamLanguage.name(SteamLanguage.download(for: UInt32(appID)))',
            'headline: settings.first(where: { $0.id == "edition" })?.summary ?? SteamLanguage.name(SteamLanguage.download(for: UInt32(appID)))')
    # The storage warning can offer the existing Edition action. Keep
    # selection and download separate so the network cost is visible first.
    replace("BCDGamePageLive", '''                if settings {
                    d.groups = [downloadGroup(id, owned)]''', '''                if !settings, let version = d.deckEdition {
                    d.groups = [editionGroup(version)]
                }
                if settings {
                    d.groups = [downloadGroup(id, owned)]''')
    group = '    private func downloadGroup(_ appID: Int, _ owned: SteamOwnedGame) -> BCDGameSettingGroup {'
    replace("BCDGamePageLive", group, '''    private func editionGroup(_ version: BCDGameSetting) -> BCDGameSettingGroup {
        BCDGameSettingGroup(id: "download", title: "下载", symbol: "arrow.down.circle",
                            settings: [version], headline: version.summary)
    }

''' + group)
    warning = '            if let warning = details.installWarning { notes.append(Note(text: warning, warning: false)) }'
    replace("BCDGamePage", warning, '''            if !external, let size = space?.estimate, let free = space?.available,
               size > free, free >= DeckMacPacks.suggestedFree,
               let edition = details.deckEdition, details.deckMacInstall,
               edition.isDefault || edition.value == "macos",
               edition.choices.contains(where: { $0.value == DeckMacPacks.edition }), !notes.isEmpty {
                notes[notes.count - 1].fix = Choice(action: .set("edition", DeckMacPacks.edition),
                                                    title: "改为按需下载", symbol: "arrow.down.circle")
            }
''' + warning)
    replace("BCDGamePageLive", '        case "language":', '''        case "edition":
            if let id = appID(game) { DeckMacPorts.setEdition(value, appID: id) }
        case "deckMacBar":
            if let id = appID(game), let gameID = UInt32(exactly: id) {
                DeckMacPad.setBar(value.isEmpty ? nil : on, for: gameID)
            }
        case "deckMacPadKeys":
            if let id = appID(game), let gameID = UInt32(exactly: id) {
                DeckMacPad.setMapping(on, for: gameID)
            }
        case "language":''')
    replace("BCDGamePage", '    var canRepair = false', '''    var deckMacInstall = false
    var deckMacAttempt = false
    var deckMacNeedsJIT = false
    var deckEdition: BCDGameSetting?
    var deckMacCheckAvailable = false
    var canRepair = false''')
    # A failed initial install maps to .notInstalled, a failed update to
    # .broken. Both have a resumable transfer until explicitly cancelled.
    replace("BCDGamePage", '''        var playable = false
        switch game.state {''', '''        var playable = false
        let retry = details.deckMacInstall && details.installBlocker == nil && download?.failed != nil
        switch retry ? .queued : game.state {''')
    replace("BCDGamePage", '        if playable {', '''        if playable && details.deckMacInstall {
            notes += details.blockers.map { Note(text: $0, warning: true) }
            if details.blockers.isEmpty && details.deckMacNeedsJIT {
                if system.jit == .off {
                    notes.append(Note(text: "JIT is off. Games need it to start.", warning: true,
                                      fix: Choice(action: .enableJIT, title: "Turn on JIT", symbol: "bolt.fill")))
                } else if system.jit == .waiting {
                    notes.append(Note(text: "Turning on JIT…", warning: false))
                }
                if !system.increasedMemoryLimit {
                    notes.append(Note(text: "当前签名没有提高内存上限的权限，大型游戏可能提前退出。",
                                      warning: true, memoryGuide: true))
                }
            }
            if let note = details.storeNote { notes.append(Note(text: note, warning: false)) }
            if !details.blockers.isEmpty, main?.action == .play {
                main = others.isEmpty ? nil : others.removeFirst()
            }
        } else if playable {''')

    # Resolve again after fetching current PICS and applying the user's branch.
    replace("SteamInstall", "private static func record(appID: Int, steamApps: URL)",
            "static func record(appID: Int, steamApps: URL)")
    replace("SteamInstall", '        return size\n    }\n\n    /// Removes an app',
            '''        if appID == Int(DeckMacPacks.build.appID),
           let allocated = DeckMacStorage.allocated(state, apps: steamApps) { return allocated }
        return size
    }

    /// Removes an app''')
    replace(owned, 'fetcher.fetchInstallInfo(appID: UInt32(appID))',
            'fetcher.fetchInstallInfo(appID: UInt32(appID), steamApps: try ExternalDrives.nativeURL(library))')
    replace(fetch, 'func fetchInstallInfo(appID: UInt32)', 'func fetchInstallInfo(appID: UInt32, steamApps: URL? = nil)')
    replace(fetch, '        func eligible(_ d: SteamAppInfo.DepotInfo) -> Bool {',
            '''        let os = steamApps.map { DeckMacInstall.preferred(app, steamApps: $0).rawValue } ?? "windows"
        func eligible(_ d: SteamAppInfo.DepotInfo) -> Bool {''')
    replace(fetch, 'd.dlcAppID == nil && d.supports(os: "windows")', 'd.dlcAppID == nil && d.supports(os: os)')
    replace(fetch, r'Set(app.installDepots().compactMap(\.fromApp))',
            r'Set((os == "macos" ? app.deckMacProduct : app).installDepots(os: os).compactMap(\.fromApp))')

    # Use the same product, platform and language for the DLC page, the
    # license check, the install plan and DLC-only updates.
    replace(fetch, 'func dlcReport(appID: UInt32)', 'func dlcReport(appID: UInt32, steamApps: URL)')
    replace(fetch, 'let lacking = SteamDLC.needingOwnInfo(app: app, candidates: ownedDLC)',
            '''let os = DeckMacInstall.preferred(app, steamApps: steamApps).rawValue
        let product = os == "macos" ? app.deckMacWithDLC : app
        let lacking = SteamDLC.needingOwnInfo(app: product, candidates: ownedDLC, os: os)''')
    # The existing page lookup has the full base manifest before filtering
    # out unresolved shared depots. No extra requests or persistent cache.
    replace(dlc, 'struct SteamDLCReport: Equatable, Sendable {',
            'struct SteamDLCReport: Equatable, Sendable {\n    var deckInstall: DeckSteamInstallEstimate?')
    replace(fetch, 'SteamDLC.report(for: app.addingDLCDepots(own), ownedApps: owned, names: dlcNames)',
            'SteamDLC.report(for: product.addingDLCDepots(own), ownedApps: owned, names: dlcNames, os: os, language: os == "macos" ? product.deckMacProduct.depotLanguage : nil)\n        report.deckInstall = DeckSteamInstallEstimate(app, os: os)')
    replace(service, 'self.fetcher.dlcReport(appID: UInt32(appID))',
            'self.fetcher.dlcReport(appID: UInt32(appID), steamApps: self.steamApps(appID))')
    replace(service, 'fetcher.dlcReport(appID: UInt32(id))',
            'fetcher.dlcReport(appID: UInt32(id), steamApps: steamApps(id))')
    replace(service, 'func request(for info: SteamAppInfo, steamApps: URL)',
            'func request(for info: SteamAppInfo, steamApps: URL, os: String = "windows")')
    replace(service, 'candidates: wish.filter { owned?.contains($0) ?? true })',
            'candidates: wish.filter { owned?.contains($0) ?? true }, os: os)')
    replace(service, 'removalOnly: only, ownDepots: own)', 'removalOnly: only, ownDepots: own, os: os)')
    replace(dlc, 'ownDepots: [SteamAppInfo.DepotInfo] = [])',
            'ownDepots: [SteamAppInfo.DepotInfo] = [], os: String = "windows")')
    replace(dlc, 'func needingOwnInfo(app: SteamAppInfo, candidates: Set<UInt32>)',
            'func needingOwnInfo(app: SteamAppInfo, candidates: Set<UInt32>, os: String = "windows")')
    for variable in ("plannable", "listed"):
        replace(dlc, f'let {variable} = app.dlcDepots()',
                f'let {variable} = app.dlcDepots(os: os, language: os == "macos" ? app.deckMacProduct.depotLanguage : nil)')
    replace(dlc, 'var betaKey = "public"', 'var betaKey = "public"\n        var deckMac = false')
    replace(dlc, 'betaKey: SteamInstallFiles.betaKey(in: record) ?? "public")',
            'betaKey: SteamInstallFiles.betaKey(in: record) ?? "public", deckMac: record["iDeckPlatform"]?.string == "macos")')
    replace(dlc, 'customExecutables: state.customExecutables, betaKey: state.betaKey)',
            'customExecutables: state.customExecutables, betaKey: state.betaKey, deckMac: state.deckMac)')
    replace(owned, 'let dlcRequest = await dlc.request(for: info, steamApps: steamApps)',
            '''let macChannel = try DeckMacInstall.choose(info, steamApps: steamApps)
            let product = macChannel == nil ? info : info.deckMacWithDLC
            let dlcRequest = await dlc.request(for: product, steamApps: steamApps, os: macChannel == nil ? "windows" : "macos")''')
    replace(owned, 'dlc: dlcRequest) { [weak self] progress in',
            '''dlc: dlcRequest, macChannel: macChannel,
                                                      refreshServers: account != nil && recovery.canRefresh,
                                                      onDemand: onDemand) { [weak self] progress in''')
    # A brief loss of connectivity at the end of a large Mac install used
    # to strand its last chunk. Re-enter the normal installer so the server
    # list and journal are refreshed without trusting a stale byte count.
    replace(owned, '            let folder = try await downloader.install(info, steamApps: steamApps,',
            '''            let folder: URL
            let account = cachedAccount
            let onDemand = try macChannel.map { channel in
                guard channel.appID == DeckMacPacks.build.appID else { return false }
                return try DeckMacStorage.choice(in: steamApps)
            } ?? false
            if onDemand, library != SteamInstallPaths.libraryRelative {
                throw SteamFileError.invalid("按需安装仅支持 GLaDiOS 的本机游戏库。")
            }
            if macChannel != nil { ChunkDigestCheck.shared.enforce = true }
            var recovery = DeckSteamRecovery()
            while true {
                do {
                    folder = try await downloader.install(info, steamApps: steamApps,''')
    replace(owned, '''                self?.downloads[appID]?.progress = progress
                SteamDownloadBackground.shared.progress(progress)
            }
            downloads[appID] = nil''', r'''                        self?.downloads[appID]?.progress = progress
                        SteamDownloadBackground.shared.progress(progress)
                    }
                    break
                } catch {
                    try Task.checkCancellation()
                    guard let channel = macChannel, let account,
                          let delay = recovery.delay(for: error, received: downloads[appID]?.progress.doneBytes ?? 0)
                    else { throw error }
                    // The download stays active during backoff, so clear the rate for the UI and background replay.
                    if var item = downloads[appID], item.state == .active, item.progress.bytesPerSecond != 0 {
                        item.progress.bytesPerSecond = 0
                        downloads[appID] = item
                        SteamDownloadBackground.shared.progress(item.progress)
                    }
                    SteamLog.event("[steam-depot] resuming Mac download app=\(appID) delay=\(delay)")
                    try await Task.sleep(nanoseconds: delay * 1_000_000_000)
                    guard sameLibrary(account), downloads[appID]?.state == .active,
                          self.library(for: appID) == library else { throw CancellationError() }
                    guard try ExternalDrives.nativeURL(library, write: true) == steamApps,
                          try DeckMacInstall.choose(info, steamApps: steamApps) == channel
                    else { throw SteamFileError.invalid(DeckMacInstall.incomplete) }
                }
            }
            downloads[appID] = nil''')
    failed = r'''                downloads[appID]?.state = .failed(SteamSignIn.message(error))
                SteamLog.event("[steam-depot] failed app=\(appID) reason=\(Self.reason(error))")
                outcome = .failed(SteamSignIn.message(error))'''
    replace(owned, failed, r'''                let retained = DeckSteamRecovery.transient(error) &&
                    DeckMacInstall.pending(UInt32(appID), steamApps: steamApps(for: appID)) == .macos
                let message = retained ? "连接 Steam 时网络中断。已保留 Mac 版下载进度，恢复联网后点「重试」继续。" :
                    SteamSignIn.message(error)
                downloads[appID]?.state = .failed(message)
                SteamLog.event("[steam-depot] failed app=\(appID) reason=\(Self.reason(error))")
                outcome = .failed(message)''')
    replace(download, 'let retryAttempts = attemptsPerChunk',
            'let retryAttempts = macChannel == nil ? attemptsPerChunk : max(attemptsPerChunk, pool.count)')
    replace(download, '                 dlc: SteamDLCRequest = .none,', '''                 dlc: SteamDLCRequest = .none,
                 macChannel: DeckMacChannel? = nil, refreshServers: Bool = false, onDemand: Bool = false,''')
    # Use the existing host lock and accounting windows. End the pass at
    # a journal boundary so the group cancels outstanding requests and the
    # normal pause/resume path reopens the same app and manifest selection.
    replace(download, '    private var windowStart = 0.0', '''    private var deckPace = DeckSteamPace()
    var deckNeedsRefresh: Bool {
        lock.lock()
        defer { lock.unlock() }
        return rotates && deckPace.needsRefresh
    }
    private var windowStart = 0.0''')
    replace(download, '''    init(rotates: Bool = true) {
        self.rotates = rotates''', '''    init(rotates: Bool = true, backupOnly: Bool = false) {
        self.rotates = rotates
        deckPace.backupOnly = backupOnly''')
    replace(download, '''        let health = ContentHostHealth(rotates: rotatesContentServers)
        defer { health.finish() }''', '''        let health = ContentHostHealth(rotates: rotatesContentServers,
            backupOnly: refreshServers && contentHosts == nil && hosts == ["https://steampipe.akamaized.net"])
        defer { health.finish() }''')
    replace(download, '    func recordFailure(_ host: String, reason: String) {\n        lock.lock()',
            '''    func recordFailure(_ host: String, reason: String, transient: Bool = false) {
        lock.lock()
        deckPace.failed(transient: transient)''')
    replace(download, 'plan.health.recordFailure(host, reason: failureReason(error))',
            '''plan.health.recordFailure(host, reason: failureReason(error),
                                          transient: DeckSteamRecovery.transient(error))''')
    replace(download, '        completed = 0; transferred = 0; retries = 0',
            '''        deckPace.sample(bytes: transferred, completed: completed, seconds: now - windowStart)
        completed = 0; transferred = 0; retries = 0''')
    replace(download, 'maxConcurrentChunks: maxChunks, attemptsPerChunk: retryAttempts,',
            '''maxConcurrentChunks: maxChunks, attemptsPerChunk: retryAttempts,
            refreshServers: refreshServers && macChannel != nil && peer == nil,''')
    replace(download, '        attemptsPerChunk: Int,\n        journalDir: URL,',
            '''        attemptsPerChunk: Int,
        refreshServers: Bool,
        journalDir: URL,''')
    replace(download, '''                    if reused { state.reusedBytes += bytes }
                    enqueue()''', '''                    if reused { state.reusedBytes += bytes }
                    if refreshServers, state.totalBytes > state.doneBytes,
                       state.totalBytes - state.doneBytes > 256 << 20, plan.health.deckNeedsRefresh {
                        try Task.checkCancellation()
                        await onProgress(state)
                        throw DeckSteamRecovery.RefreshServers()
                    }
                    enqueue()''')
    replace(download, '        if dlc.removalOnly {', '''        if let macChannel, app.deckMacChannel != macChannel {
            throw SteamFileError.invalid(DeckMacInstall.incomplete)
        }
        let os = macChannel == nil ? "windows" : "macos"
        let macBuild = macChannel == nil ? nil : app.deckMacBuild(DeckMacPorts.supported(app))
        if onDemand, macBuild != DeckMacPacks.build || dlc.removalOnly { throw DeckMacStorage.invalid }
        if dlc.removalOnly {''')
    replace(download, 'let app = app.addingDLCDepots(dlc.extraDepots)',
            '''let combined = app.addingDLCDepots(dlc.extraDepots)
        let app = macChannel == nil ? combined : combined.deckMacWithDLC''')
    replace(download, 'app.installDepots(including: dlc.selected)',
            'app.installDepots(including: dlc.selected, os: os, language: macChannel == nil ? nil : app.deckMacProduct.depotLanguage)')
    replace(download, 'app.depotSelectionSummary()', 'app.depotSelectionSummary(os: os)')

    # ContentManifestPayload.FileMapping.linktarget (field 7) uses the
    # same filename encoding. The Windows install still skips links.
    replace(manifest, '        var chunks: [ChunkEntry]\n', '''        var linkTarget: String?
        var chunks: [ChunkEntry]
''')
    replace(manifest, '        var filename = ""', '''        var filename = ""
        var linkTarget: String?''')
    replace(manifest, '            case 6: // ChunkData', '''            case 7:
                let target = try decoder.readString()
                if !target.isEmpty { linkTarget = decryptFilename(target, depotKey: depotKey) }
            case 6: // ChunkData''')
    replace(manifest, 'size: size, flags: flags, chunks: chunks)',
            r'size: size, flags: flags, linkTarget: linkTarget?.replacingOccurrences(of: "\\", with: "/"), chunks: chunks)')
    create = "        try FileManager.default.createDirectory(at: installURL, withIntermediateDirectories: true)"
    replace(download, create, '''        if macChannel != nil {
            try DeckMacFiles.checkRoot(installURL)
            try DeckMacFiles.checkRoot(journalDir)
        }
''' + create)
    replace(download, 'try Self.prepare(plans: plans, installURL: installURL, journalDir: journalDir)',
            'try Self.prepare(plans: plans, installURL: installURL, journalDir: journalDir, mac: macChannel != nil, onDemand: onDemand)')
    replace(download, 'struct Prepared: Sendable {', '''struct Prepared: Sendable {
        var macFiles: DeckMacFiles?''')
    replace(download, 'journalDir: URL) throws -> Prepared {',
            'journalDir: URL, mac: Bool = false, onDemand: Bool = false) throws -> Prepared {')
    replace(download, 'var result = Prepared()', r'''var result = Prepared()
        if mac { result.macFiles = try DeckMacFiles(plans.map(\.manifest), in: installURL) }
        if onDemand {
            guard mac, try installURL.resourceValues(forKeys: [.volumeSupportsSparseFilesKey]).volumeSupportsSparseFiles == true
            else { throw SteamFileError.invalid("按需安装需要支持稀疏文件的本机存储。") }
            _ = try DeckMacStorage.validate(plans.map(\.manifest))
        }
        func key(_ name: String) -> String { mac ? name : Self.overlapKey(name) }''')
    replace(download, '                result.totalUncompressed += file.size',
            '''                let deferred = onDemand && DeckMacPacks.files[file.filename] == file.size
                if !deferred { result.totalUncompressed += file.size }''')
    replace(download, '                    let item = WorkItem(file: fileIndex, chunk: chunkIndex)',
            '''                    if deferred {
                        if !DeckMacPacks.preload(file.filename, offset: chunk.offset, length: chunk.uncompressedSize) { continue }
                        result.totalUncompressed += UInt64(chunk.uncompressedSize)
                    }
                    let item = WorkItem(file: fileIndex, chunk: chunkIndex)''')
    # A sparse file can already have its final logical length, even if a
    # canceled download never wrote a single byte. Use the verified work
    # list for the space check. Keep the same reserve as the runtime.
    existing = '        try await checkExisting(plans: plans, prepared: prepared, work: &work, state: &state, report: report)'
    replace(download, existing, existing + '''
        if onDemand, let free = installURL.freeSpace {
            var missing: UInt64 = 0
            for (i, items) in work.enumerated() {
                let files = plans[i].manifest.files
                for item in items {
                    missing += UInt64(files[item.file].chunks[item.chunk].uncompressedSize)
                }
            }
            let needed = missing + DeckMacPacks.reserve
            let available = UInt64(clamping: free)
            if missing > 0 && available < needed {
                throw SteamError.insufficientDiskSpace(needed: needed, available: available)
            }
        }''')
    replace(download, 'if SteamLANSetting.enabled, !work.allSatisfy', 'if !onDemand, SteamLANSetting.enabled, !work.allSatisfy')
    # A sparse hole can overlap a chunk that is only partly allocated (for
    # example, leading bytes written by a neighboring chunk) or hold a valid
    # all-zero chunk. Reject every chunk touching any APFS hole so full
    # installs and repairs always fetch and pwrite real physical blocks.
    replace(download, '''        #if canImport(Darwin)
        // ftruncate makes sparse files for new depots. On a resume, skip disk
        // reads and repeated hashing for whole holes. Never accept a hole as
        // a completed chunk unless its manifest digest matches that many zero
        // bytes. An unsupported SEEK_DATA falls back to the full verification.
        var attributes = stat()
        var sparse = fstat(fd, &attributes) == 0 && attributes.st_size > 0
            && attributes.st_blocks >= 0 && attributes.st_blocks < (attributes.st_size / 512)
        var nextData: UInt64 = 0
        var zeroes: [Int: Data] = [:]
        #endif
        var digest = [UInt8](repeating: 0, count: Int(CC_SHA1_DIGEST_LENGTH))
        for (i, chunk) in chunks.enumerated() {
            if i % 16 == 0 { try Task.checkCancellation() }
            let length = Int(chunk.uncompressedSize)
            guard chunk.sha.count == Int(CC_SHA1_DIGEST_LENGTH), length > 0, length <= blockSize else { continue }
            guard chunk.offset <= UInt64(Int64.max) - UInt64(length) else { continue }
            #if canImport(Darwin)
            if sparse && chunk.offset + UInt64(length) <= UInt64(attributes.st_size) {
                if chunk.offset >= nextData && chunk.offset >= blockStart + UInt64(blockLength) {
                    let result = lseek(fd, off_t(chunk.offset), SEEK_DATA)
                    if result >= 0 { nextData = UInt64(result) }
                    else if errno == ENXIO { nextData = UInt64(attributes.st_size) }
                    else { sparse = false; nextData = 0 }
                }
                if chunk.offset + UInt64(length) <= nextData {
                    if let zero = zeroes[length] {
                        results[i] = zero == chunk.sha
                    } else {
                        let zero = ChunkDigestCheck.sha1(Data(count: length))
                        if zeroes.count < 16 { zeroes[length] = zero }
                        results[i] = zero == chunk.sha
                    }
                    continue
                }
            }
            #endif''', '''        #if canImport(Darwin)
        // ftruncate creates sparse holes. Reject any chunk overlapping an
        // APFS hole (whether wholly inside or only partly allocated at its
        // edges) so resume and repair materialize real physical blocks for
        // every Steam game, including legitimate all-zero chunks.
        var attributes = stat()
        let fileSize = fstat(fd, &attributes) == 0 && attributes.st_size > 0 ? UInt64(attributes.st_size) : 0
        let firstHole = fileSize > 0 ? lseek(fd, 0, SEEK_HOLE) : -1
        var sparse = firstHole >= 0 && UInt64(firstHole) < fileSize
        var holeStart = sparse ? UInt64(firstHole) : fileSize
        var holeEnd: UInt64 = 0
        var lastOffset: UInt64 = 0
        #endif
        var digest = [UInt8](repeating: 0, count: Int(CC_SHA1_DIGEST_LENGTH))
        for (i, chunk) in chunks.enumerated() {
            if i % 16 == 0 { try Task.checkCancellation() }
            let length = Int(chunk.uncompressedSize)
            guard chunk.sha.count == Int(CC_SHA1_DIGEST_LENGTH), length > 0, length <= blockSize else { continue }
            guard chunk.offset <= UInt64(Int64.max) - UInt64(length) else { continue }
            #if canImport(Darwin)
            let chunkEnd = chunk.offset + UInt64(length)
            if fileSize > 0 && chunkEnd > fileSize { continue }
            if sparse {
                if chunk.offset < lastOffset {
                    let reset = lseek(fd, off_t(chunk.offset), SEEK_HOLE)
                    if reset >= off_t(chunk.offset) {
                        holeStart = UInt64(reset)
                        holeEnd = 0
                    } else {
                        sparse = false
                    }
                }
                lastOffset = chunk.offset
                var overlapsHole = false
                while sparse {
                    if chunkEnd <= holeStart { break }
                    if holeEnd <= holeStart {
                        let data = lseek(fd, off_t(holeStart), SEEK_DATA)
                        if data > off_t(holeStart) {
                            holeEnd = min(UInt64(data), fileSize)
                        } else if data == off_t(holeStart) {
                            let next = lseek(fd, off_t(holeStart), SEEK_HOLE)
                            if next > off_t(holeStart) && UInt64(next) < fileSize {
                                holeStart = UInt64(next)
                                holeEnd = 0
                                continue
                            }
                            holeStart = fileSize
                            holeEnd = fileSize
                            break
                        } else if errno == ENXIO {
                            holeEnd = fileSize
                        } else {
                            sparse = false
                            break
                        }
                    }
                    if chunk.offset >= holeEnd {
                        let next = lseek(fd, off_t(chunk.offset), SEEK_HOLE)
                        if next >= off_t(chunk.offset) && UInt64(next) < fileSize {
                            holeStart = UInt64(next)
                            holeEnd = 0
                            continue
                        }
                        holeStart = fileSize
                        holeEnd = fileSize
                        break
                    }
                    overlapsHole = true
                    break
                }
                if overlapsHole { continue }
            }
            #endif''')
    replace(download, 'lastOwner[Self.overlapKey(file.filename)] = index', 'lastOwner[key(file.filename)] = index')
    replace(download, 'let owner = lastOwner[Self.overlapKey(file.filename)]', 'let owner = lastOwner[key(file.filename)]')
    replace(download, 'let relative = SteamInstallFiles.safeRelativePath(file.filename, folded:',
            'let relative = mac ? Optional(file.filename) : SteamInstallFiles.safeRelativePath(file.filename, folded:')
    replace(download, '        // BCD DLC: DLC the player took away goes now',
            '''        try prepared.macFiles?.finish(in: installURL)
        // BCD DLC: DLC the player took away goes now''')
    replace(download, '        // 2. Prepare files and load journals off the main actor.',
            '''        if let macChannel {
            guard macChannel.accepts(plans.map { ($0.depotID, $0.manifestGID) },
                                     excluding: Set(licenseSkipped), pinned: macBuild != nil || onDemand),
                  !plans.contains(where: { $0.manifest.files.contains { $0.flags & DepotManifest.customExecutableFlag != 0 } })
            else { throw SteamFileError.invalid(DeckMacInstall.incomplete) }
            let mode = onDemand ? Data(DeckMacPacks.marker.utf8) : Data()
            try mode.write(to: journalDir.appendingPathComponent(DeckMacInstall.marker), options: .atomic)
        }
        // 2. Prepare files and load journals off the main actor.''')
    replace(download, 'where !journalNames.contains(name) {',
            'where name != DeckMacInstall.marker && !journalNames.contains(name) {')
    replace(download, '        // 4. Install record. Sizes come from the manifests; no tree walk.',
            '''        if let macChannel { try DeckMacInstall.validate(macChannel, at: installURL, files: prepared.macFiles) }
        if let macBuild { try DeckMacInstall.validate(macBuild, at: installURL) }
        // 4. Install record. Sizes come from the manifests; no tree walk.''')
    replace(download, 'customExecutables: custom, language: app.gameLanguage, betaKey: app.branch)',
            'customExecutables: custom, language: app.gameLanguage, betaKey: app.branch, deckMac: macChannel != nil, deckMacOnDemand: onDemand)')
    replace(acf, '        betaKey: String = "public"', '''        betaKey: String = "public",
        deckMac: Bool = false, deckMacOnDemand: Bool = false''')
    replace(acf, '        // Lowercase \'universe\', as Steam writes it.',
            r'''        if deckMac { lines.append("\t\"iDeckPlatform\"\t\t\"macos\"") }
        if deckMac && deckMacOnDemand { lines.append("\t\"\(DeckMacPacks.field)\"\t\t\"\(DeckMacPacks.marker)\"") }
        // Lowercase 'universe', as Steam writes it.''')
    # Keep the result with this exact install, including external libraries.
    # The updater's shared build cache only knows about managed installations.
    replace("MadeiraDock", '    let customExecutables: Bool', '''    var deckMac = false
    var deckMacReady = false
    var deckMacBuildID: UInt32 = 0
    var deckMacArchitecture: DeckMacBundle.Architecture? = nil
    var deckMacOnDemand = false
    var deckMacDiskBytes: Int64?
    var deckDepotIDs = Set<Int>()
    let customExecutables: Bool''')
    # Only retain the full record for the one app whose cached packs need sizing.
    # Other installs need just their public-build eligibility after filtering.
    game_signature = 'static func game(manifest data: Data, library: String) -> DockGame? {'
    replace("MadeiraDock", game_signature, game_signature + '''
        gameAndState(manifest: data, library: library)?.game
    }

    private static func gameAndState(manifest data: Data, library: String) -> (game: DockGame, state: SteamValue)? {''')
    replace("MadeiraDock", 'return DockGame(id: appID,', 'let game = DockGame(id: appID,')
    custom = 'customExecutables: !(state["CheckGuid"]?.fields.isEmpty ?? true))'
    replace("MadeiraDock", '                        installed: flags & 4 != 0, ' + custom,
            '''                            installed: flags & 4 != 0, deckMac: state["iDeckPlatform"]?.string == "macos",
                            deckMacReady: DeckMacPorts.matches(state, appID: appID, folder: folder),
                            deckMacBuildID: state["buildid"]?.string.flatMap(UInt32.init) ?? 0,
                            deckMacOnDemand: state[DeckMacPacks.field] != nil,
                            deckDepotIDs: Set((state["InstalledDepots"]?.fields ?? [:]).keys.compactMap { Int($0) }),
                            ''' + custom + '''
        return (game, state)''')
    replace("MadeiraDock", 'var result: [DockGame] = []', '''var result: [DockGame] = []
        var cacheableMacIDs = Set<Int>()
        var packRecord: SteamValue?''')
    replace("MadeiraDock", 'guard let game = game(manifest: data, library: library),',
            'guard let (game, state) = gameAndState(manifest: data, library: library),')
    replace("MadeiraDock", '                result.append(game)', '''                result.append(game)
                if game.id == Int(DeckMacPacks.build.appID) { packRecord = state }
                if game.deckMac, DeckMacInstall.canRemember(state) {
                    cacheableMacIDs.insert(game.id)
                }''')
    sort = '        return result.sorted { $0.name.localizedCaseInsensitiveCompare'
    replace("MadeiraDock", sort, '''        // Only probe installs that survived both library precedence and shared-depot filtering.
        for index in result.indices {
            let game = result[index]
            if let packRecord, game.id == Int(DeckMacPacks.build.appID) {
                let apps = drive.appendingPathComponent(game.library, isDirectory: true)
                result[index].deckMacDiskBytes = DeckMacStorage.allocated(packRecord, apps: apps)
            }
            guard game.deckMac, game.installed else { continue }
            let folder = drive.appendingPathComponent(game.library + "/common/" + game.installDir, isDirectory: true)
            let architecture = DeckMacBundle.installedArchitecture(in: folder)
            result[index].deckMacArchitecture = architecture
            if cacheableMacIDs.contains(game.id) {
                DeckMacInstall.remember(architecture, id: UInt32(game.id), build: game.deckMacBuildID)
            }
        }
''' + sort)
    replace("BCDLiveStore", '        var size = entry?.folderBytes',
            '        var size = installed?.deckMacDiskBytes ?? entry?.folderBytes')
    save = "            LibraryModel.shared.upsertSteam(DockGame(id: appID, name: info.name, installDir: folder.lastPathComponent,"
    replace(owned, save, """            let installedArchitecture: DeckMacBundle.Architecture?
            if macChannel != nil {
                installedArchitecture = await Task.detached(priority: .utility) {
                    DeckMacBundle.installedArchitecture(in: folder)
                }.value
                if info.branch == SteamAppInfo.publicBranch {
                    DeckMacInstall.remember(installedArchitecture, id: info.appID, build: info.buildID)
                }
            } else {
                installedArchitecture = nil
            }
""" + save)
    replace(owned, 'library: library, installed: true,\n                                                     customExecutables: false)',
            '''library: library, installed: true, deckMac: macChannel != nil,
                                                     deckMacReady: macChannel != nil && info.deckMacBuild(DeckMacPorts.supported(info)) != nil,
                                                     deckMacBuildID: info.branchBuildID,
                                                     deckMacArchitecture: installedArchitecture,
                                                     deckMacOnDemand: onDemand,
                                                     customExecutables: false)''')
    integrate_pack_source(replace, owned, download)
    integrate_session_downloads(replace, read, owned)
    # The store and classic library use the same ContentView Play closure.
    # A Mac install never passes through SteamPlayCheck, Wine or the Dock.
    replace("BCDLiveStore", """        starting = true
        settled { [weak self] in
            self?.starting = false
            self?.start(game)
        }""", """        starting = true
        let cover = DeckMacPlayer.coverForDismissal(game)
        settled { [weak self] in
            self?.starting = false
            DeckMacPlayer.handOver(cover) { self?.start(game) }
        }""")
    blocker = '            if let blocker = SteamPlayCheck.blocker(entry) {'
    replace("BCDLiveStore", blocker, '''            if DeckMacPorts.installed(installed, owned: SteamOwnedLibrary.shared.game(appID)) {
                launch(entry)
                return
            }
''' + blocker)
    # A Mac session never sets LibraryModel.current. Its menu, not the
    # library behind it, must receive a controller command during play.
    # A closing cloud prompt and onboarding keep their existing priority.
    command = '        guard (library.current == nil || library.desktopHome), !onboarding.presented else { return }'
    replace("BCDLiveFrontEnd", command, command + '\n        if DeckMacPlayer.routeCommand(name) { return }')
    # The JIT setup sheet and error alerts live on the original window.
    # On success the cover stays in place until the game has its own window.
    replace("ContentView", '            DeckJITNetwork.shared.finish(reason:"launch.canceled")',
            '            DeckMacPlayer.jitCanceled()\n            DeckJITNetwork.shared.finish(reason:"launch.canceled")')
    entry = "    private func launchLibraryEntry(_ entry: LibraryEntry) {"
    replace("ContentView", entry, '''    private func startMac(_ install: DeckMacPlayer.Install) {
        guard launchAfterJIT == nil, !DeckPartnerInstaller.shared.busy else { return }
        guard !Self.wineSequenceStarted, LibraryModel.sessionsThisRun == 0 else {
            library.restartNotice = LibraryModel.restartMessage
            return
        }
        DeckMacPlayer.check(install) { prepared in
            let play = {
                DeckMacPlayer.play(install, prepared: prepared) { Self.wineSequenceStarted = true }
            }
            if jitReadyForLaunch(entry: install.entry.id, then: play) { play() }
            else if launchAfterJIT == nil { DeckMacPlayer.jitCanceled() }
        }
        // check sets busy synchronously only when it accepted this install.
        if DeckMacPlayer.busy { DeckDockRequest.supersede() }
    }

''' + entry + '''
        guard !DeckMacPlayer.busy else { return }
        if let id = entry.steamAppID, let game = SteamGamesModel.shared.games.first(where: { $0.id == id }),
           DeckMacPorts.handle(game, launch: startMac) { return }''')
    dock = '        let dockTitle = SteamOwnedLibrary.shared.game(game.id)?.catalogName ?? BCDSteamNames.title(game.id,game.name,nil)'
    replace("ContentView", dock, '''        guard !DeckMacPlayer.busy else { return }
        if DeckMacPorts.handle(game, launch: startMac) { return }
''' + dock)
    session = 'LibraryModel.shared.current != nil || wine_process_is_running() != 0 || wineserver_is_running() != 0'
    replace(owned, session, 'DeckMacPlayer.running || ' + session)
    # Both a direct session end and the foreground timer can race prepareDock's
    # first wait, before heldForDock is set. The last waiter reconciles again.
    replace(owned, 'guard gate.reopen(sessionRunning: false)',
            'guard gate.reopen(sessionRunning: DeckDockRequest.preparingSteam)')
    details = '        guard game.state.isInstalled, let entry = entry(for: game) else { return d }'
    replace("BCDGamePageLive", details, details + '''
        if let id, let owned = steam.game(id), owned.deckMacOffer?.hasWindows == true,
           let version = DeckMacPorts.versionRow(owned), version.choices.isEmpty {
            d.deckEdition = version
        }
        if let id, let installed = SteamGamesModel.shared.games.first(where: { $0.id == id }),
           DeckMacPorts.installed(installed, owned: steam.game(id)) {
            DeckMacPorts.details(installed, bytes: installed.deckMacDiskBytes ?? entry.folderBytes ?? game.size, into: &d)
            if settings {
                d.groups = [libraryGroup(entry, gog: false, native: true)]
                if let gameID = UInt32(exactly: id) {
                    d.groups.insert(DeckGameOptions.macControls(gameID), at: 0)
                }
                if let version = d.deckEdition { d.groups.insert(editionGroup(version), at: 0) }
                if !installed.deckMacOnDemand, let location = locationGroup(game, entry) { d.groups.append(location) }
            }
            return d
        }''')
    # An upsert refreshes the size itself. Only skip the initial lookup when
    # no size is needed or the Mac details page already shows its scan result.
    replace("Library", 'func steamEntry(_ game: DockGame, title: String? = nil)',
            'func steamEntry(_ game: DockGame, title: String? = nil, readSize: Bool = true)')
    size = '        entry.folderBytes = SteamInstallFiles.sizeOnDisk(appID: game.id, steamApps: Self.drive.appendingPathComponent(game.library, isDirectory: true))'
    replace("Library", size + '\n', '        if readSize {\n    ' + size + '\n        }\n')
    replace("Library", 'var entry = steamEntry(game, title: title)',
            'var entry = steamEntry(game, title: title, readSize: false)')
    page = "BCDGamePageLive"
    replace(page, 'func entry(for game: BCDGame)', 'func entry(for game: BCDGame, readSize: Bool = true)')
    replace(page, 'return library.steamEntry(installed, title: game.title)',
            'return library.steamEntry(installed, title: game.title, readSize: readSize)')
    for check in ('entry.startsSteamGameDirectly', 'let appID = entry.steamAppID'):
        replace(page, 'guard let entry = entry(for: game), ' + check,
                'guard let entry = entry(for: game, readSize: false), ' + check)
    replace(page, details, '''        guard game.state.isInstalled else { return d }
        let scanned = id.flatMap { id in SteamGamesModel.shared.games.first { $0.id == id } }
        let native = scanned.map { DeckMacPorts.installed($0, owned: steam.game($0.id)) } ?? false
        guard let entry = entry(for: game, readSize: !native || scanned?.deckMacDiskBytes == nil) else { return d }''')
    replace(page, '''        if let id, let installed = SteamGamesModel.shared.games.first(where: { $0.id == id }),
           DeckMacPorts.installed(installed, owned: steam.game(id)) {''',
            '''        if native, let id, let installed = scanned {''')
    replace("BCDGamePageLive", '            if let id { d.groups.append(steamGroup(entry, id)) }',
            '''            if let version = d.deckEdition { d.groups.append(editionGroup(version)) }
            if let id { d.groups.append(steamGroup(entry, id)) }''')
    replace("BCDGamePageLive", "private func libraryGroup(_ entry: LibraryEntry, gog: Bool)",
            "private func libraryGroup(_ entry: LibraryEntry, gog: Bool, native: Bool = false)")
    icon = '        if !gog { settings += exeIconRows(entry) }'
    replace("BCDGamePageLive", icon, '''        if native {
            return BCDGameSettingGroup(id: "library", title: "游戏库", symbol: "books.vertical",
                                       settings: settings, headline: entry.title)
        }
''' + icon)
    update = '            } else if account.updateAvailable(appID: item.id, installedBuild:'
    replace("BCDLiveStore", update, '''            } else if (!DeckMacPorts.installed(installed, owned: item.owned) || DeckMacPorts.canInstall(item.owned)),
                      account.updateAvailable(appID: item.id, installedBuild:''')


def integrate_session_downloads(replace, read, owned):
    # A cancelled download can outlive both the Steam wait and its replacement.
    # Keep user pauses effective and drain the queue once run() relinquishes active.
    replace(owned, 'if let current = active {', 'if let current = active, !current.task.isCancelled {')
    # A cancelled worker may outlive iOS's grace period. Keep the session
    # queue paused until the normal foreground callback, even if the other
    # background list is empty or its worker has not unwound yet.
    field = '    private var resumeAfterSession = Set<Int>()'
    replace(owned, field, field + '\n    private var backgroundExpired = false')
    pause = '    func pauseForBackground() {'
    replace(owned, pause, pause + '\n        backgroundExpired = true')
    awake = '    func resumeAfterBackground() {'
    replace(owned, awake, awake + '\n        backgroundExpired = false\n        defer { resumeSessionDownloads() }')
    # signInChanged has already checked for an actual account change.
    replace(owned, '        signedIn = now', '        signedIn = now\n        resumeAfterSession.removeAll()')
    source = read(owned)
    resume = source.index('            let resume = resumeAfterSession.sorted()')
    end = source.index('            // Steam records the session', resume)
    replace(owned, source[resume:end], '            resumeSessionDownloads()\n')
    dock = '    /// Before Madeira Dock writes'
    replace(owned, dock, r'''    private func resumeSessionDownloads() {
        guard !inSession, !backgroundExpired, active == nil, !resumeAfterSession.isEmpty else { return }
        let resume = resumeAfterSession.sorted().filter { downloads[$0]?.state == .paused }
        resumeAfterSession.removeAll()
        for id in resume { install(id) }
        if !resume.isEmpty { SteamLog.event("[steam-depot] resumed after a game session count=\(resume.count)") }
    }

''' + dock)
    ended = 'outcome: outcome, queueEmpty: queue.isEmpty)'
    replace(owned, ended, ended + '\n        resumeSessionDownloads()')


def integrate_pack_source(replace, owned, download):
    import fm27_steam
    fm27_steam.integrate(replace, owned)
    """Use Steam's active library and normal depot, manifest and chunk requests."""
    entry = '    func install(_ appID: Int, library: String? = nil) {'
    replace(owned, entry, '''    var deckMacOwner: String? {
        guard signedIn, let cachedAccount, Self.accountKey(SteamSignIn.accountName) == cachedAccount else { return nil }
        return cachedAccount
    }

    func deckCheckMac(_ id: Int) async throws -> DeckMacBundle.Architecture {
        guard let owner = deckMacOwner, let game = game(id), DeckMacProbe.available(game),
              let app = UInt32(exactly: id), let build = UInt32(exactly: game.buildID)
        else { throw DeckMacProbe.Failure.stale }
        func current() throws {
            try Task.checkCancellation()
            guard sameLibrary(owner), self.game(id)?.buildID == game.buildID,
                  branchToDownload(id) == SteamAppInfo.publicBranch, downloads[id] == nil,
                  !SteamGamesModel.shared.games.contains(where: { $0.id == id }),
                  DeckMacInstall.pending(app, steamApps: steamApps(for: id)) == nil
            else { throw DeckMacProbe.Failure.stale }
        }
        try current()
        guard let info = try await fetcher.fetchAppInfo(appID: app), info.appID == app, info.buildID == build
        else { throw DeckMacProbe.Failure.stale }
        try current()
        guard let entry = info.deckTrialEntry, let channel = info.deckMacChannel else { throw DeckMacProbe.Failure.unknown }
        let base = info.deckMacProduct.installDepots(os: "macos").filter { $0.language.isEmpty }
        guard (1...8).contains(base.count) else { throw DeckMacProbe.Failure.unknown }
        let hosts = try await downloader.contentServers(appID: app).filter { $0.hasPrefix("https://") }
        guard !hosts.isEmpty else { throw DeckMacProbe.Failure.offline }
        var plans = [UInt32: DepotDownloader.DepotPlan]()
        var skipped = Set<UInt32>()
        for depot in base {
            try current()
            let id = depot.depotID
            guard let gid = channel.manifests[id], gid == depot.publicManifestID,
                  depot.fromApp == nil, !depot.isSharedInstall else { throw DeckMacProbe.Failure.unknown }
            let key: Data
            do {
                key = try await downloader.depotKey(depotID: id, appID: app, refresh: true)
            } catch SteamError.depotKeyNotFound(let refused) {
                guard refused == id, channel.macBase.contains(id) else { throw DeckMacProbe.Failure.unknown }
                let owned = try await fetcher.ownedDepotIDs()
                guard !owned.contains(id), !channel.macBase.isDisjoint(with: owned)
                else { throw DeckMacProbe.Failure.unknown }
                skipped.insert(id)
                continue
            }
            try current()
            plans[id] = try await downloader.deckProbePlan(app: app, depot: id, gid: gid, key: key, hosts: hosts)
        }
        try current()
        guard !plans.isEmpty, skipped.isEmpty || !channel.macBase.isDisjoint(with: plans.keys)
        else { throw DeckMacProbe.Failure.unknown }
        let selected = plans
        let architecture = try await DeckMacProbe.inspect(entry, manifests: selected.values.map { $0.manifest }) { id, chunk in
            guard let plan = selected[id] else { throw DeckMacProbe.Failure.unknown }
            return try await DepotDownloader.fetchCDNChunk(chunk, plan: plan, path: nil, attempts: 2, seed: 0)
        }
        try current()
        DeckMacInstall.remember(architecture, id: app, build: build)
        dlc.load(id, force: true)
        return architecture
    }

    func deckTrialSource(_ record: DeckMacTrial.Record, owner: String) async throws -> (DeckMacTrial.Source, [DepotManifest]) {
        let app = record.appID
        func checkAccount() throws {
            try Task.checkCancellation()
            guard sameLibrary(owner), game(Int(app)) != nil, downloads[Int(app)] == nil else {
                throw DeckMacTrial.Failure.changed
            }
        }
        try checkAccount()
        guard let info = try await fetcher.fetchAppInfo(appID: app) else { throw DeckMacTrial.Failure.source }
        try checkAccount()
        var licenses: Set<UInt32>?
        if let channel = info.deckMacChannel, !channel.macBase.isSubset(of: record.depots.keys) {
            licenses = try await fetcher.ownedDepotIDs()
            try checkAccount()
        }
        let source = try record.source(info, licenses: licenses)
        let servers = try await downloader.contentServers(appID: app).filter { $0.hasPrefix("https://") }
        guard !servers.isEmpty else { throw DeckMacTrial.Failure.source }
        var result = [DepotManifest]()
        for (id, gid) in source.depots.sorted(by: { $0.key < $1.key }) {
            try checkAccount()
            let key = try await downloader.depotKey(depotID: id, appID: app, refresh: true)
            try checkAccount()
            result.append(try await downloader.fetchManifest(depotID: id, appID: app, manifestGID: gid,
                                                             key: key, hosts: servers, requireRequestCode: true))
        }
        try checkAccount()
        return (source, result)
    }

    func deckProfileManifests(_ profile: DeckMacJIT, owner: String) async throws -> [DepotManifest] {
        let app = profile.rawValue
        func checkAccount() throws {
            try Task.checkCancellation()
            guard sameLibrary(owner), game(Int(app)) != nil, downloads[Int(app)] == nil else {
                throw DeckMacTrial.Failure.changed
            }
        }
        try checkAccount()
        let servers = try await downloader.contentServers(appID: app).filter { $0.hasPrefix("https://") }
        guard !servers.isEmpty else { throw DeckMacTrial.Failure.source }
        var result = [DepotManifest]()
        for (id, gid) in profile.depots.sorted(by: { $0.key < $1.key }) {
            try checkAccount()
            let key = try await downloader.depotKey(depotID: id, appID: app, refresh: true)
            try checkAccount()
            result.append(try await downloader.fetchManifest(depotID: id, appID: app, manifestGID: gid,
                                                             key: key, hosts: servers))
        }
        try checkAccount()
        return result
    }

    func deckPackSource() async throws -> DepotDownloader.DepotPlan {
        let id = Int(DeckMacPacks.build.appID)
        guard let account = cachedAccount, sameLibrary(account), signedIn, game(id) != nil,
              downloads[id] == nil, !inSession else { throw DeckMacStorage.invalid }
        downloader.directoryFallback = SteamSignIn.flag("MADEIRA_STEAM_CDN_FALLBACK", default: true)
        let plan = try await downloader.deckPackPlan()
        guard sameLibrary(account), signedIn, !inSession, downloads[id] == nil else { throw CancellationError() }
        return plan
    }

''' + entry)
    entry = '    private func chunkHosts(_ hosts: [String]) -> [String] {'
    replace(download, entry, r'''    func deckProbePlan(app: UInt32, depot: UInt32, gid: UInt64, key: Data, hosts: [String]) async throws -> DepotPlan {
        let owner = session.steamID
        guard owner != 0, !hosts.isEmpty, hosts.allSatisfy({ $0.hasPrefix("https://") })
        else { throw DeckMacProbe.Failure.offline }
        let manifest = try await fetchManifest(depotID: depot, appID: app, manifestGID: gid,
                                               key: key, hosts: hosts, requireRequestCode: true)
        guard manifest.depotID == depot, manifest.manifestGID == gid, session.steamID == owner
        else { throw DeckMacProbe.Failure.stale }
        let candidates = chunkHosts(hosts)
        let auth = try await authorize(candidates, depotID: depot, appID: app)
        let pool = DeckMacStorage.chunkHosts(candidates, auth: auth, regional: [])
        guard !pool.isEmpty, session.steamID == owner else { throw DeckMacProbe.Failure.offline }
        return DepotPlan(depotID: depot, manifestGID: gid, key: key, manifest: manifest, hosts: pool, auth: auth,
                         declaredSize: manifest.totalUncompressedSize, health: ContentHostHealth(rotates: rotatesContentServers))
    }

    func deckPackPlan() async throws -> DepotPlan {
        let build = DeckMacPacks.build
        try await session.ensureConnected()
        let owner = session.steamID
        guard owner != 0 else { throw DeckMacStorage.invalid }
        let hosts = try await contentServers(appID: build.appID)
        let secure = hosts.filter { $0.hasPrefix("https://") }
        guard !secure.isEmpty else { throw DeckMacStorage.invalid }
        let key = try await depotKey(depotID: build.depotID, appID: build.appID, refresh: true)
        let manifest = try await fetchManifest(depotID: build.depotID, appID: build.appID,
                                                manifestGID: build.manifestID, key: key, hosts: secure)
        let candidates = chunkHosts(hosts)
        let auth = try await authorize(candidates, depotID: build.depotID, appID: build.appID)
        let pool = DeckMacStorage.chunkHosts(candidates, auth: auth, regional: directoryFallback ? Self.plainHTTPHosts : [])
        guard !pool.isEmpty else { throw DeckMacStorage.invalid }
        guard session.steamID == owner else { throw CancellationError() }
        let https = pool.filter { $0.hasPrefix("https://") }.count
        SteamLog.event("[ideck-packs] nodes=\(pool.count) secure=\(https)")
        return DepotPlan(depotID: build.depotID, manifestGID: build.manifestID, key: key,
                         manifest: manifest, hosts: pool, auth: auth,
                         declaredSize: manifest.totalUncompressedSize, health: ContentHostHealth(rotates: rotatesContentServers))
    }

''' + entry)
    # Return verified bytes to the archive reader. Only the normal installer
    # writes by pathname. A guest always uses the already validated FD.
    start = '''        var lastError: Error = SteamError.chunkDownloadFailed("None of Steam's content servers answered.")'''
    replace(download, start, '''        _ = try await fetchCDNChunk(chunk, plan: plan, path: path, attempts: attempts, seed: seed)
    }

    nonisolated static func fetchCDNChunk(_ chunk: DepotManifest.ChunkEntry, plan: DepotPlan,
                                           path: String?, attempts: Int, seed: Int) async throws -> Data {
''' + start)
    replace(download, 'func download(_ urlString: String, timeout: TimeInterval = 30) async throws -> Data {',
            '''func download(_ urlString: String, timeout: TimeInterval = 30,
                                               onDemand: Bool = false) async throws -> Data {''')
    replace(download, 'let (data, response) = try await http.data(for: request)',
            '''let (data, response) = try await http.data(for: request, delegate: onDemand ? DeckMacStorage.NoRedirect.shared : nil)''')
    replace(download, 'let encrypted = try await download(url, timeout: plan.hosts.count > 1 && attempt < 2 ? 12 : 30)',
            '''let encrypted = try await download(url, timeout: path == nil ? 10 : (plan.hosts.count > 1 && attempt < 2 ? 12 : 30),
                                                    onDemand: path == nil)''')
    replace(download, '            try write(data, to: path, offset: chunk.offset)\n            let written =',
            '''            if let path { try write(data, to: path, offset: chunk.offset) }
            let written =''')
    replace(download, '            return\n        }\n        throw lastError\n    }\n\n    /// One chunk from the PC',
            '            return data\n        }\n        throw lastError\n    }\n\n    /// One chunk from the PC')
