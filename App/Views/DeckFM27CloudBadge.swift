// SPDX-License-Identifier: GPL-3.0-only
#if !IDECK_PREVIEW && canImport(UIKit)
import SwiftUI

/// Observe the existing launcher session without starting another sync or
/// making the rest of the Home carousel depend on individual file updates.
struct DeckFM27CloudBadge: View {
    let lastPlayed: Date?
    @ObservedObject private var library = SteamOwnedLibrary.shared
    @ObservedObject private var installs = SteamGamesModel.shared
    @ObservedObject private var setting = SteamCloudSetting.shared
    private let appID = 4530370

    init(lastPlayed: Date?) {
        self.lastPlayed = lastPlayed
    }

    private var status: DeckFM27CloudStatus {
        guard setting.on else { return .off }
        guard library.signedIn else { return .signedOut }
        guard let enabled = library.fmCareers else { return .unavailable }
        guard enabled else { return .off }
        guard let state = library.cloud[appID] else { return .unchecked }
        switch state.phase {
        case .checking: return .checking
        case .downloading(let done, let total): return .downloading(done, total)
        case .uploading(let done, let total): return .uploading(done, total)
        case .failed: return .failed
        case .ready:
            let audit = state.audit
            return .comparison(checked: state.checked, lastPlayed: lastPlayed,
                               failed: state.problem != nil, conflicts: !state.conflicts.isEmpty,
                               skipped: audit.fmSkippedCareers || !audit.unmapped.isEmpty,
                               pending: !state.pendingUp.isEmpty || !state.pendingDown.isEmpty,
                               allMatch: audit.entries.allSatisfy { $0.kind == .same },
                               hasCareer: audit.entries.contains { $0.name.lowercased().hasSuffix(".fm") })
        }
    }

    var body: some View {
        if let game = installs.games.first(where: { $0.id == appID }),
           DeckMacPorts.installed(game, owned: library.game(appID)) {
            let label = presentation(status)
            HStack(spacing: 5) {
                if let symbol = label.symbol {
                    Image(systemName: symbol).accessibilityHidden(true)
                } else {
                    ProgressView().controlSize(.mini).tint(label.color).accessibilityHidden(true)
                }
                Text(verbatim: label.text).monospacedDigit()
            }
            .font(.subheadline.weight(.semibold))
            .foregroundStyle(label.color)
            .lineLimit(1).minimumScaleFactor(0.8)
            .padding(.horizontal, 9).padding(.vertical, 4)
            .background(.black.opacity(0.48), in: Capsule())
            .accessibilityElement(children: .ignore)
            .accessibilityLabel(Text(verbatim: deckText("Steam 云存档", "Steam Cloud")))
            .accessibilityValue(Text(verbatim: label.text))
            .accessibilityIdentifier("spotlight.fm27.cloud")
        }
    }

    private func presentation(_ status: DeckFM27CloudStatus) -> (symbol: String?, text: String, color: Color) {
        switch status {
        case .checking:
            return (nil, deckText("正在检查云存档", "Checking cloud…"), .white)
        case .uploading(let done, let total):
            return (nil, deckText("正在上传", "Uploading") + " \(done)/\(total)", .white)
        case .downloading(let done, let total):
            return (nil, deckText("正在下载", "Downloading") + " \(done)/\(total)", .white)
        case .synced(let date):
            let time = date.formatted(date: .omitted, time: .shortened)
            return ("checkmark.icloud", deckText("云存档已同步", "Cloud synced") + " · " + time, DeckInk.success)
        case .failed:
            return ("exclamationmark.icloud", deckText("同步失败", "Sync failed"), DeckInk.danger)
        case .conflict:
            return ("exclamationmark.icloud", deckText("云存档冲突", "Save conflict"), DeckInk.warning)
        case .skipped:
            return ("exclamationmark.icloud", deckText("部分存档已跳过", "Saves skipped"), DeckInk.warning)
        case .pending:
            return ("icloud", deckText("尚未同步", "Not synced"), DeckInk.warning)
        case .noCareers:
            return ("icloud", deckText("暂无生涯存档", "No careers"), .white)
        case .off:
            return ("icloud.slash", deckText("生涯同步已关闭", "Career sync off"), .white)
        case .signedOut:
            return ("icloud.slash", deckText("Steam 未登录", "Steam signed out"), .white)
        case .unavailable:
            return ("icloud.slash", deckText("云存档不可用", "Cloud unavailable"), DeckInk.warning)
        case .unchecked:
            return ("icloud", deckText("云存档尚未检查", "Cloud unchecked"), .white)
        }
    }
}
#endif
