// SPDX-License-Identifier: GPL-3.0-only
import XCTest
@testable import DeckCore

final class FM27CloudStatusTests: XCTestCase {
    private let check = Date(timeIntervalSince1970: 1000)

    private func result(failed: Bool = false, conflicts: Bool = false, skipped: Bool = false,
                        pending: Bool = false, matches: Bool = true, career: Bool = true,
                        lastPlayed: Date? = nil) -> DeckFM27CloudStatus {
        .comparison(checked: check, lastPlayed: lastPlayed, failed: failed, conflicts: conflicts,
                    skipped: skipped, pending: pending, allMatch: matches, hasCareer: career)
    }

    func testConfirmedCareerRequiresCurrentComparison() {
        XCTAssertEqual(result(), .synced(check))
        XCTAssertEqual(result(lastPlayed: check.addingTimeInterval(-1)), .synced(check))
        XCTAssertEqual(result(lastPlayed: check.addingTimeInterval(1)), .unchecked)
        XCTAssertEqual(DeckFM27CloudStatus.comparison(checked: nil, lastPlayed: nil, failed: false,
                       conflicts: false, skipped: false, pending: false, allMatch: true, hasCareer: true), .unchecked)
        XCTAssertEqual(result(career: false), .noCareers)
    }

    func testIncompleteOrDivergentSavesNeverShowSuccess() {
        XCTAssertEqual(result(failed: true), .failed)
        XCTAssertEqual(result(conflicts: true, pending: true), .conflict)
        XCTAssertEqual(result(skipped: true), .skipped)
        XCTAssertEqual(result(skipped: true, career: false), .skipped)
        XCTAssertEqual(result(pending: true), .pending)
        XCTAssertEqual(result(matches: false), .pending)
    }
}
