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
    for path, text in sources.items():
        path.write_text(text)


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
            """              let user = SteamCloudPaths.userFolder(drive: Self.drive) ?? fmFallback(appID, game) else { return nil }""")
    context = "    private func cloudContext(_ appID: Int)"
    replace(owned, context, """    private func fmFallback(_ id: Int, _ game: DockGame) -> (url: URL, candidates: Int, how: String)? {
        guard [4530410, 4530370].contains(id), game.deckMacReady else { return nil }
        return (Self.drive, 1, "FM27")
    }
""" + context)
    anchor = "        paths.scopeRoamingBaseline = appID == 2379780"
    replace(owned, anchor, anchor + r'''
        if [4530410, 4530370].contains(appID), game.deckMacReady {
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
            SteamLog.event("[fm27-cloud] app=\(appID) checking Mac cloud/games")
            return (info, paths)
        }''')
    replace("SteamCloud", "    var scopeRoamingBaseline = false", """    var scopeRoamingBaseline = false
    var fmDocuments: URL? = nil
    var fmFolder = "" """.rstrip())
    replace("SteamCloud", "        var (root, rest) = Self.split(cloudPath)", """        var (root, rest) = Self.split(cloudPath)
        if let docs = fmDocuments {
            guard root?.lowercased() == "winappdatalocal", let parts = components(rest),
                  parts.count >= 4, parts[0].lowercased() == "sports interactive",
                  parts[1].lowercased() == fmFolder.lowercased(), parts[2].lowercased() == "cloud",
                  let file = parts.last?.lowercased(),
                  file == "x" || file.hasSuffix(".fmf") ||
                    (parts.count == 5 && parts[3].lowercased() == "games" && file.hasSuffix(".fm"))
            else { return nil }
            return (docs, parts)
        }""")
    replace("SteamCloud", "        guard scopeRoamingBaseline, base == folder(root: \"WinAppDataRoaming\") else { return nil }",
            """        if fmDocuments != nil { return "fm27-mac-" + fmFolder }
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
