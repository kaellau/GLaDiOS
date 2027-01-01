// SPDX-License-Identifier: GPL-3.0-only
import Foundation

/// A transfer completing is not proof that both copies match. Only the
/// comparison after the transfer can produce a dated success.
enum DeckFM27CloudStatus: Equatable, Sendable {
    case signedOut, off, unavailable, unchecked, checking, failed
    case uploading(Int, Int), downloading(Int, Int)
    case conflict, skipped, pending, noCareers, synced(Date)

    static func comparison(checked: Date?, lastPlayed: Date?, failed: Bool,
                           conflicts: Bool, skipped: Bool, pending: Bool,
                           allMatch: Bool, hasCareer: Bool) -> Self {
        if failed { return .failed }
        if conflicts { return .conflict }
        if skipped { return .skipped }
        // A pre-launch result no longer covers saves made in that session.
        guard let checked, checked >= (lastPlayed ?? .distantPast) else { return .unchecked }
        if pending || !allMatch { return .pending }
        return hasCareer ? .synced(checked) : .noCareers
    }
}
