import Foundation

/// 外部に出すリンク。公開先は tidalworks.jp（ページの用意ができるまでは未公開でも、参照先はここに集約する）
enum AppLinks {
    static let site = "https://tidalworks.jp/zekkeido"
    static var terms: URL { URL(string: "\(site)/terms")! }
    static var privacy: URL { URL(string: "\(site)/privacy")! }
    static var support: URL { URL(string: "mailto:support@tidalworks.jp")! }
    /// App Store のレビュー入力画面を直接開く（アプリ内の依頼と違い、回数の制限がない）
    static var writeReview: URL { URL(string: "https://apps.apple.com/jp/app/id6822182725?action=write-review")! }
}
