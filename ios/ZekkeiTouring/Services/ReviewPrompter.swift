import Foundation

/// App Store のレビュー依頼を「いつ頼むか」を決める。
/// 表示そのものは Apple の標準の仕組みが行い、1 人につき年 3 回までしか出ない。
/// 回数が限られるので、アプリの価値を実感した直後にだけ頼む:
///   ・Google マップへ書き出した直後
///   ・評価を投稿した直後
///   ・道の詳細を通算 5 本開いたとき
/// 入れたばかりの人には頼まない（初回から 3 日以上・2 日以上の利用）。同じ版では 1 回まで。
enum ReviewPrompter {
    enum Event {
        case roadOpened(UUID)
        case exportedToMaps
        case ratingPosted
    }

    /// 「いま頼んでよいか確かめてほしい」という合図。画面の一番外側（RootTabView）が受け取る
    static let attemptNotification = Notification.Name("review.attempt")

    private static let minDaysSinceInstall = 3
    private static let minActiveDays = 2
    private static let roadsForPrompt = 5

    private enum Key {
        static let firstSeen = "review.firstSeen"
        static let activeDays = "review.activeDays"
        static let roads = "review.roadsOpened"
        static let pending = "review.pending"
        static let promptedVersion = "review.promptedVersion"
    }

    private static var store: UserDefaults { .standard }

    /// アプリが前面に来るたびに呼ぶ。使い始めた日と、使った日を覚える
    static func noteActive(now: Date = Date()) {
        if store.object(forKey: Key.firstSeen) == nil {
            store.set(installDate(fallback: now).timeIntervalSince1970, forKey: Key.firstSeen)
        }
        let day = dayString(now)
        var days = store.stringArray(forKey: Key.activeDays) ?? []
        if !days.contains(day) {
            days.append(day)
            store.set(Array(days.suffix(30)), forKey: Key.activeDays)
        }
    }

    /// きっかけになる操作を記録する。条件に届いたら「頼む予定」にしておく
    static func record(_ event: Event) {
        // この版ですでに頼んでいたら、予定を積まない（次の版の起動直後に出てしまうのを防ぐ）
        if alreadyPromptedThisVersion { return }
        switch event {
        case .exportedToMaps, .ratingPosted:
            store.set(true, forKey: Key.pending)
        case .roadOpened(let id):
            var ids = store.stringArray(forKey: Key.roads) ?? []
            let s = id.uuidString
            if !ids.contains(s) {
                ids.append(s)
                store.set(Array(ids.suffix(50)), forKey: Key.roads)
            }
            if ids.count >= roadsForPrompt { store.set(true, forKey: Key.pending) }
        }
    }

    /// いま頼んでよいか
    static var shouldPrompt: Bool {
        guard store.bool(forKey: Key.pending) else { return false }
        #if DEBUG
        // 開発中は日数と版の条件を外し、きっかけの直後に必ず出るようにして確認できるようにする
        return true
        #else
        if alreadyPromptedThisVersion { return false }
        guard store.object(forKey: Key.firstSeen) != nil else { return false }
        let first = Date(timeIntervalSince1970: store.double(forKey: Key.firstSeen))
        guard Date().timeIntervalSince(first) >= Double(minDaysSinceInstall) * 86_400 else { return false }
        return (store.stringArray(forKey: Key.activeDays) ?? []).count >= minActiveDays
        #endif
    }

    /// 頼んだことを記録する（実際に表示されたかどうかは Apple 側の判断で、アプリには分からない）
    static func markPrompted() {
        store.set(false, forKey: Key.pending)
        store.set(AppVersion.marketing, forKey: Key.promptedVersion)
    }

    /// 区切りのよい場面（道の詳細を閉じた、投稿完了を閉じた）で呼ぶ
    static func requestAttempt() {
        NotificationCenter.default.post(name: attemptNotification, object: nil)
    }

    private static var alreadyPromptedThisVersion: Bool {
        #if DEBUG
        return false
        #else
        return store.string(forKey: Key.promptedVersion) == AppVersion.marketing
        #endif
    }

    /// アプリを入れた日の目安。書類フォルダが作られた日を使う（この機能が入る前から使っている人のため）
    private static func installDate(fallback: Date) -> Date {
        guard let url = FileManager.default.urls(for: .documentDirectory, in: .userDomainMask).first,
              let attrs = try? FileManager.default.attributesOfItem(atPath: url.path),
              let created = attrs[.creationDate] as? Date else { return fallback }
        return min(created, fallback)
    }

    private static func dayString(_ date: Date) -> String {
        let c = Calendar.current.dateComponents([.year, .month, .day], from: date)
        return "\(c.year ?? 0)-\(c.month ?? 0)-\(c.day ?? 0)"
    }
}
