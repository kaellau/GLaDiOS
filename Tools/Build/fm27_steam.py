# SPDX-License-Identifier: GPL-3.0-only
"""Extend the pinned Steam client for the verified FM27 Mac launch only."""


def install(app):
    sources = {}

    def replace(name, before, after):
        path = app / (name + ".swift")
        if path not in sources:
            sources[path] = path.read_text()
        if sources[path].count(before) != 1:
            raise ValueError("FM27 Steam integration: unexpected " + name + " source near " + before[:50])
        sources[path] = sources[path].replace(before, after)

    integrate(replace, "SteamOwnedLibrary")
    accounts(replace)
    for path, text in sources.items():
        path.write_text(text)


def accounts(replace):
    # Keep preview backends independent of the live Steam client.
    replace("BCDAccounts", "    var cloudOn = true", """    var cloudOn = true
    var fmCareers: Bool? = nil""")
    replace("BCDAccounts", "    func setCloud(_ on: Bool)", """    func setCloud(_ on: Bool)
    func setFMCareers(_ on: Bool)""")
    replace("BCDAccounts", "extension BCDAccountsBackend {", """extension BCDAccountsBackend {
    func setFMCareers(_ on: Bool) {}""")
    anchor = 'id: Self.prefix + "steam.cloud") { backend.setCloud($0) }'
    replace("BCDAccounts", anchor, anchor + '''
                if steam.cloudOn, let careers = steam.fmCareers {
                    Divider().overlay(BCDStyle.stroke)
                    BCDSectionKit.SwitchRow(title: "Sync FM27 local careers",
                        detail: "Sync .fm saves in Football Manager 27/games with Steam Cloud for this account. Names differing only in capitalization are skipped. Quit FM27 and finish syncing before switching devices.",
                        isOn: careers, id: Self.prefix + "steam.fmCareers") { backend.setFMCareers($0) }
                }''')
    anchor = 'SteamCloudSetting.shared.objectWillChange.map { _ in () }.eraseToAnyPublisher(),'
    replace("BCDAccountsLive", anchor, anchor + '''
            SteamOwnedLibrary.shared.objectWillChange.map { _ in () }.eraseToAnyPublisher(),
            SteamGamesModel.shared.objectWillChange.map { _ in () }.eraseToAnyPublisher(),''')
    anchor = 'cloudOn: SteamCloudSetting.shared.on,'
    replace("BCDAccountsLive", anchor, anchor + '''
                                      fmCareers: SteamOwnedLibrary.shared.fmCareers,''')
    anchor = '    func setCloud(_ on: Bool) { SteamCloudSetting.shared.on = on }'
    replace("BCDAccountsLive", anchor, anchor + '''
    func setFMCareers(_ on: Bool) { SteamOwnedLibrary.shared.setFMCareers(on) }''')


def integrate(replace, owned):
    proto = "SwiftSteam/Core/SteamProtocol"
    session = "SwiftSteam/Core/SteamSession"
    replace(proto, "    case clientLicenseList = 780", """    case clientLicenseList = 780
    case clientGamesPlayed = 742
    case clientPlayingSessionState = 9600""")
    replace(proto, "enum SteamServiceMethod: String {", """enum SteamServiceMethod: String {
    case fmDisconnectedTime = "Player.RecordDisconnectedPlaytime#1" """.rstrip())
    replace(session, "    private(set) var connectionState: SteamConnectionState = .disconnected",
            """    @ObservationIgnored weak var fmGame: DeckFM27Steam?
    @ObservationIgnored private(set) var fmBlocked = false
    @ObservationIgnored private(set) var fmGeneration: UInt64 = 0
    private(set) var connectionState: SteamConnectionState = .disconnected {
        didSet {
            if connectionState == .authenticated { fmGeneration &+= 1 }
            else if oldValue == .authenticated { fmGame?.disconnected() }
        }
    }""")
    replace(session, "            licenseListBox.reset()", """            licenseListBox.reset()
            fmBlocked = false
            registerHandler(for: .clientPlayingSessionState) { [weak self] message in
                guard let self else { return }
                fmBlocked = (try? DeckFM27Steam.blocked(message.body)) ?? true
                if fmBlocked { fmGame?.blockedElsewhere() }
            }""")
    # Keep the gate closed for downloads, Workshop, and any second client.
    replace(session, "    func suspend() async {", """    func suspend() async {
        if fmGame != nil { return }""")
    replace(owned, "    private let session = SteamSession()", """    private let session = SteamSession()
    var fmSession: SteamSession { session }
    func fmPrepare(_ app: Int) async throws {
        guard Self.cloudEnabled else { return }
        for _ in 0..<600 where cloudBusy.contains(app) {
            try await Task.sleep(nanoseconds: 200_000_000)
        }
        guard !cloudBusy.contains(app) else {
            throw SteamFileError.invalid("Wait for Steam Cloud to finish before launching FM27.")
        }
        await syncCloud(app)
        if let item = cloud[app], !item.conflicts.isEmpty {
            SteamLog.event("[fm27-cloud] conflict kept both copies")
        }
    }""")
    # Auto-Cloud uses the Windows root on the wire. Only the Mac edition
    # uses the Documents-backed Application Support path on this device.
    replace(owned, "              let user = SteamCloudPaths.userFolder(drive: Self.drive) else { return nil }",
            """              let user = fmFallback(appID, game) ?? SteamCloudPaths.userFolder(drive: Self.drive) else { return nil }""")
    context = "    private func cloudContext(_ appID: Int)"
    replace(owned, context, """    private func fmMac(_ id: Int, _ installed: DockGame) -> Bool {
        // Trial installs are not on the built-in list of known Mac builds.
        [4530410, 4530370].contains(id) && installed.installed &&
            DeckMacPorts.installed(installed, owned: game(id))
    }
    private var fmCareerKey: String? {
        guard let owner = deckMacOwner, game(4530370) != nil,
              let local = SteamGamesModel.shared.games.first(where: { $0.id == 4530370 }),
              fmMac(4530370, local) else { return nil }
        return "fm27.cloud.careers." + owner
    }
    var fmCareers: Bool? {
        fmCareerKey.map { UserDefaults.standard.bool(forKey: $0) }
    }
    func setFMCareers(_ on: Bool) {
        guard Self.cloudEnabled, let key = fmCareerKey, !inSession,
              !cloudBusy.contains(4530370), cloud[4530370]?.phase != .checking,
              !deleting.contains(4530370), fmCareers != on else { return }
        UserDefaults.standard.set(on, forKey: key)
        cloud.removeValue(forKey: 4530370)
        if on {
            Task {
                guard key == fmCareerKey, fmCareers == true, !inSession else { return }
                await syncCloud(4530370)
            }
        }
    }
    private func fmFallback(_ id: Int, _ game: DockGame) -> (url: URL, candidates: Int, how: String)? {
        guard fmMac(id, game) else { return nil }
        return (Self.drive, 1, "FM27")
    }
""" + context)
    anchor = "        paths.scopeRoamingBaseline = appID == 2379780"
    replace(owned, anchor, anchor + r'''
        if user.how == "FM27" {
            let folder = appID == 4530410 ? "Football Manager 27 Demo" : "Football Manager 27"
            guard info.saveFiles.contains(where: {
                $0.root.lowercased() == "winappdatalocal" && $0.pattern.lowercased() == "*.fm" &&
                $0.path.lowercased() == "sports interactive/\(folder.lowercased())/cloud/games"
            }), let docs = FileManager.default.urls(for: .documentDirectory, in: .userDomainMask).first else {
                SteamLog.event("[fm27-cloud] app=\(appID) no matching Steam Auto-Cloud rules, local saves retained")
                return nil
            }
            paths.fmDocuments = docs.resolvingSymlinksInPath()
            paths.fmFolder = folder
            paths.fmLocalCareers = appID == 4530370 && fmCareers == true
            let source = paths.fmLocalCareers ? "games" : "cloud/games"
            SteamLog.event("[fm27-cloud] app=\(appID) checking Mac \(source) for Steam cloud/games")
            return (info, paths)
        }''')
    replace(owned, "if cacheMode != .off, !inSession,", "if paths.fmDocuments == nil, cacheMode != .off, !inSession,")
    replace(owned, "if audit.cloudFiles > 0, audit.count(.cloudOnly)", "if paths.fmDocuments == nil, audit.cloudFiles > 0, audit.count(.cloudOnly)")
    replace("SteamCloud", "    var scopeRoamingBaseline = false", """    var scopeRoamingBaseline = false
    var fmLocalCareers = false
    var fmDocuments: URL? = nil
    var fmFolder = "" """.rstrip())
    replace("SteamCloud", "func location(cloudPath: String)", "func location(cloudPath: String, probe: Bool = false)")
    replace("SteamCloud", 'save.path + "/x")) else', 'save.path + "/x"), probe: true) else')
    replace("SteamCloud", "        var (root, rest) = Self.split(cloudPath)", """        var (root, rest) = Self.split(cloudPath)
        if let docs = fmDocuments {
            guard root?.lowercased() == "winappdatalocal", let parts = components(rest),
                  parts.count >= 4, parts[0].lowercased() == "sports interactive",
                  parts[1].lowercased() == fmFolder.lowercased(), parts[2].lowercased() == "cloud",
                  let file = parts.last?.lowercased(),
                  (probe && file == "x") || file.hasSuffix(".fmf") ||
                    (parts.count == 5 && parts[3].lowercased() == "games" && file.hasSuffix(".fm"))
            else { return nil }
            // The directory probe ends in /x. Keep Steam's canonical wire
            // name while resolving both the probe and each .fm to local games.
            if fmLocalCareers, parts.count == 5, parts[3].lowercased() == "games",
               file == "x" || file.hasSuffix(".fm") {
                return (docs, ["Sports Interactive", fmFolder, "games", parts[4]])
            }
            return (docs, parts)
        }""")
    replace("SteamCloud", "        guard scopeRoamingBaseline, base == folder(root: \"WinAppDataRoaming\") else { return nil }",
            """        if fmDocuments != nil { return (fmLocalCareers ? "fm27-careers-" : "fm27-mac-") + fmFolder }
        guard scopeRoamingBaseline, base == folder(root: "WinAppDataRoaming") else { return nil }""")
    anchor = "        guard let externalLibraryRoot else { return url }"
    replace("SteamCloud", anchor, """        if let docs = fmDocuments, url != installFolder {
            let path = url.standardizedFileURL.path
            guard path == docs.path || path.hasPrefix(docs.path + "/"),
                  url.resolvingSymlinksInPath().path == path,
                  (try? FileManager.default.destinationOfSymbolicLink(atPath: path)) == nil
            else { throw ExternalStorageError.unsafePath }
            return url
        }
""" + anchor)
    anchor = '        folders.append(("", paths.remoteFolder, "*", true, nil))'
    replace("SteamCloud", anchor, '        if paths.fmDocuments == nil { ' + anchor.strip() + ' }')
    # iOS can store two careers that are the same filename to Windows.
    # Never let directory enumeration order decide which one wins.
    anchor = "struct SteamCloudAudit: Equatable, Sendable {"
    replace("SteamCloud", anchor, anchor + """
    var fmSkippedCareers = false""")
    anchor = "        for file in listing.files where file.persistState == 0 {"
    replace("SteamCloud", anchor, r'''        var ambiguous = Set<String>()
        if let docs = paths.fmDocuments, paths.fmLocalCareers {
            let games = try paths.resolve(base: docs, parts: ["Sports Interactive", paths.fmFolder, "games"])
            var localNames = Set<String>(), cloudNames = Set<String>()
            if FileManager.default.fileExists(atPath: games.path) {
                for name in try FileManager.default.contentsOfDirectory(atPath: games.path) {
                    let key = name.lowercased()
                    if key.hasSuffix(".fm"), !localNames.insert(key).inserted { ambiguous.insert(key) }
                }
            }
            for file in listing.files where file.persistState == 0 {
                guard let name = paths.location(cloudPath: file.path)?.parts.last?.lowercased(),
                      name.hasSuffix(".fm") else { continue }
                if !cloudNames.insert(name).inserted { ambiguous.insert(name) }
            }
            if !ambiguous.isEmpty {
                audit.fmSkippedCareers = true
                SteamLog.event("[fm27-cloud] skipped case-colliding careers=\(ambiguous.count), use Save As with distinct names")
            }
        }
''' + anchor)
    anchor = "            known.insert(key(url))"
    replace("SteamCloud", anchor, """            if ambiguous.contains(url.lastPathComponent.lowercased()) { audit.unmapped.append(file.path); continue }
""" + anchor)
    anchor = "                let fileKey = key(url)"
    replace("SteamCloud", anchor, """                if ambiguous.contains(url.lastPathComponent.lowercased()) { continue }
""" + anchor)
