// SPDX-License-Identifier: GPL-3.0-only
#if !IDECK_PREVIEW && canImport(UIKit)
import UIKit

/// Uses only the authenticated library connection for the verified Mac game.
/// This doesn't alter SteamAPI_Init or provide an in-game Steamworks client.
@MainActor final class DeckFM27Steam: NSObject {
    private let session: SteamSession
    private let owner: String
    private let account: UInt64
    private let app: UInt32
    private let build: UInt32
    private weak var scene: UIWindowScene?
    private var active = false
    private var finished = false
    private var announced: UInt64?
    private var heartbeat: Task<Void, Never>?
    private var reconnecting = false
    private var since: TimeInterval?
    private var uploading = false
    private var deferUntilNextLaunch = false

    private var key: String { "fm27.offline.\(account).\(app)" }
    private struct Interval: Codable {
        var start: UInt32
        var duration: UInt32
    }
    private var pending: [Interval] {
        get {
            guard let data = UserDefaults.standard.data(forKey: key) else { return [] }
            return (try? JSONDecoder().decode([Interval].self, from: data)) ?? []
        }
        set { UserDefaults.standard.set(try? JSONEncoder().encode(newValue), forKey: key) }
    }

    init?(_ install: DeckMacPlayer.Install, scene: UIWindowScene, verifiedAccount: UInt64?) {
        let library = SteamOwnedLibrary.shared
        let client = library.fmSession
        guard [4530410, 4530370].contains(install.match.appID),
              library.deckMacOwner == install.owner, let user = verifiedAccount, user != 0,
              (client.steamID == user || client.steamID == 0), !client.isSuspended, client.fmGame == nil else { return nil }
        self.session = client
        self.scene = scene
        self.account = user
        self.owner = install.owner
        self.app = install.match.appID
        self.build = install.match.buildID
        super.init()
        client.fmGame = self
    }

    static func blocked(_ data: Data) throws -> Bool {
        var decoder = ProtobufDecoder(data)
        var flag: UInt64?
        while let tag = try decoder.readTag() {
            if tag.fieldNumber == 2 {
                guard flag == nil, tag.wireType == .varint else { return true }
                flag = try decoder.readVarint()
            } else { try decoder.skip(wireType: tag.wireType) }
        }
        return (flag ?? 0) != 0
    }

    private var current: Bool {
        !finished && session.fmGame === self && SteamOwnedLibrary.shared.deckMacOwner == owner
    }
    private var connected: Bool {
        current && session.connectionState == .authenticated && session.steamID == account &&
        !session.fmBlocked && !session.isSuspended
    }

    func opened() {
        guard current, heartbeat == nil, let scene else { return }
        let center = NotificationCenter.default
        center.addObserver(self, selector: #selector(resign), name: UIScene.willDeactivateNotification, object: scene)
        center.addObserver(self, selector: #selector(resume), name: UIScene.didActivateNotification, object: scene)
        active = scene.activationState == .foregroundActive
        if session.connectionState != .authenticated { disconnected() }
        heartbeat = Task { [weak self] in
            while !Task.isCancelled {
                await self?.update()
                do { try await Task.sleep(nanoseconds: 12_000_000_000) } catch { return }
            }
        }
    }

    @objc private func resign() {
        checkpoint()
        active = false
        since = nil
        Task { await stopAnnouncement() }
    }

    @objc private func resume() {
        active = true
        if session.connectionState != .authenticated { disconnected() }
        Task { await update() }
    }

    func disconnected() {
        announced = nil
        if active && current && !session.fmBlocked && since == nil {
            since = ProcessInfo.processInfo.systemUptime
            SteamLog.event("[fm27-steam] disconnected, timing foreground play")
        }
    }

    func blockedElsewhere() {
        announced = nil
        since = nil
        SteamLog.event("[fm27-steam] another Steam session has priority")
    }

    private func checkpoint() {
        guard let previous = since, active, current, !session.fmBlocked else { return }
        let now = ProcessInfo.processInfo.systemUptime
        let dt = floor(now - previous)
        guard dt >= 1 else { return }
        since = now
        // Never credit an unattended suspension or a clock jump.
        guard dt <= 35, let start = UInt32(exactly: floor(Date().timeIntervalSince1970 - dt)) else { return }
        var queue = pending
        if let last = queue.last, last.start &+ last.duration == start, last.duration < 3600 {
            queue[queue.count - 1].duration += UInt32(dt)
        } else {
            queue.append(Interval(start: start, duration: UInt32(dt)))
        }
        pending = queue
    }

    private func flush() async {
        guard connected, !uploading, !deferUntilNextLaunch, !pending.isEmpty else { return }
        uploading = true
        defer { uploading = false }
        let batch = Array(pending.prefix(64))
        var request = ProtobufEncoder()
        for item in batch {
            var row = ProtobufEncoder()
            row.writeUInt32(fieldNumber: 1, value: app)
            row.writeUInt32(fieldNumber: 2, value: item.start)
            row.writeUInt32(fieldNumber: 3, value: item.duration)
            row.writeUInt32(fieldNumber: 4, value: 1)
            row.writeUInt32(fieldNumber: 5, value: UInt32(truncatingIfNeeded: account))
            request.writeBytes(fieldNumber: 3, value: row.data)
        }
        // A lost response is ambiguous. Keep that batch for diagnosis
        // separately so a reconnect never counts it a second time.
        let receipt = key + ".unconfirmed"
        UserDefaults.standard.set(try? JSONEncoder().encode(batch), forKey: receipt)
        pending = Array(pending.dropFirst(batch.count))
        do {
            let reply = try await session.callServiceMethodWithResult(method: .fmDisconnectedTime,
                                                                        body: request.data, timeout: 10)
            SteamLog.event("[fm27-steam] offline intervals=\(batch.count) result=\(reply.eresult)")
            if reply.eresult != 1 {
                pending = batch + pending
                deferUntilNextLaunch = true
            }
            UserDefaults.standard.removeObject(forKey: receipt)
        } catch {
            deferUntilNextLaunch = true
            SteamLog.event("[fm27-steam] offline receipt unknown, not replaying automatically")
        }
    }

    private func update() async {
        guard current, active, !session.fmBlocked, !reconnecting else { return }
        checkpoint()
        if session.connectionState == .reconnecting || session.connectionState == .connecting { return }
        reconnecting = true
        defer { reconnecting = false }
        do {
            try await session.ensureConnected()
            guard connected, active else { return }
            checkpoint()
            since = nil
            if announced != session.fmGeneration {
                var game = ProtobufEncoder(), playing = ProtobufEncoder()
                game.writeFixed64(fieldNumber: 2, value: UInt64(app))
                game.writeUInt32(fieldNumber: 26, value: build)
                playing.writeBytes(fieldNumber: 1, value: game.data)
                let generation = session.fmGeneration
                announced = generation
                try await session.sendMessage(eMsg: .clientGamesPlayed, body: playing.data)
                guard connected, announced == generation, active else { return }
                SteamLog.event("[fm27-steam] sent playing app=\(app) build=\(build)")
            }
            await flush()
        } catch {
            if session.connectionState != .authenticated { disconnected() }
            else { announced = nil }
        }
    }

    private func stopAnnouncement() async {
        guard connected, announced == session.fmGeneration else { return }
        announced = nil
        try? await session.sendMessage(eMsg: .clientGamesPlayed, body: Data())
        SteamLog.event("[fm27-steam] ended foreground session")
    }

    func finish() async {
        NotificationCenter.default.removeObserver(self)
        heartbeat?.cancel()
        checkpoint()
        active = false
        since = nil
        await stopAnnouncement()
        await flush()
        finished = true
        if session.fmGame === self { session.fmGame = nil }
    }
}
#endif
