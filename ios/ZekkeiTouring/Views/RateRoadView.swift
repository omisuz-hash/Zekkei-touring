import SwiftUI

/// 既存の絶景道に、走行記録なしで評価を投稿する。
///
/// 評価の投稿はこれまで「走る → 記録する → 区間を切り出す」流れからしか開けなかった。
/// そのため、よく知っている道が目の前にあっても一言も残せない状態だった。
/// 利用者からの指摘（投稿のイメージが沸かない／地元の道も共有できたら）に応じて入口を増やす。
struct RateRoadView: View {
    @EnvironmentObject private var app: AppState
    @Environment(\.dismiss) private var dismiss

    let road: ZekkeiRoad
    /// 投稿が終わったら、呼び出し元に読み直してもらう
    var onPosted: () -> Void = {}

    @State private var scores: [RatingAxis: Int] = Dictionary(uniqueKeysWithValues: RatingAxis.allCases.map { ($0, 3) })
    @State private var traffic = 0
    @State private var seasons: Set<String> = []
    @State private var comment = ""
    @State private var videoURL = ""
    @State private var pending: [PendingMedia] = []
    @State private var isSubmitting = false
    @State private var uploadNote: String?
    @State private var done = false

    private let seasonOptions = ["春", "夏", "秋", "冬", "早朝", "夕方"]

    private var validatedVideoURL: String? {
        let t = videoURL.trimmingCharacters(in: .whitespaces)
        guard !t.isEmpty, let u = URL(string: t), let host = u.host,
              host.contains("youtube.com") || host.contains("youtu.be") else { return nil }
        return t
    }

    var body: some View {
        NavigationStack {
            Group {
                if done {
                    posted
                } else {
                    form
                }
            }
            .background(ZK.bg)
            .navigationTitle(done ? "" : "この道を評価する")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                if !done {
                    ToolbarItem(placement: .topBarLeading) {
                        Button("キャンセル") { dismiss() }.foregroundStyle(ZK.accent)
                    }
                }
            }
        }
        .preferredColorScheme(.dark)
    }

    /// 投稿後。閲覧枠は増えないため、枠の残りは出さない
    private var posted: some View {
        VStack(spacing: 14) {
            ZStack {
                Circle().fill(ZK.tagBg)
                Circle().stroke(ZK.accent, lineWidth: 1.2)
                Image(systemName: "checkmark").font(.system(size: 30, weight: .bold)).foregroundStyle(ZK.highlight)
            }
            .frame(width: 72, height: 72)
            Text("投稿しました").font(.system(size: 22, weight: .bold)).foregroundStyle(.white)
            Text("「\(road.name)」").font(.system(size: 14, weight: .semibold))
                .foregroundStyle(ZK.highlight).multilineTextAlignment(.center)
            Text("ほかのライダーが行き先を決めるときの手がかりになります。\n内容は「⋯」からいつでも直せます。")
                .font(.system(size: 12)).lineSpacing(4).foregroundStyle(ZK.caption)
                .multilineTextAlignment(.center)
            if let uploadNote {
                Text(uploadNote).font(.system(size: 12)).foregroundStyle(ZK.errorText)
            }
            Button("閉じる") { dismiss() }
                .buttonStyle(PrimaryButtonStyle()).padding(.horizontal, 24).padding(.top, 8)
        }
        .padding(24)
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .background(ZK.bg)
    }

    private var form: some View {
        Form {
            Section {
                VStack(alignment: .leading, spacing: 4) {
                    Text(road.name).font(.system(size: 17, weight: .bold)).foregroundStyle(.white)
                    if let s = road.startLabel, let e = road.endLabel {
                        Text("\(s) 〜 \(e)").font(.system(size: 12)).foregroundStyle(ZK.caption)
                    }
                }
                .listRowBackground(Color.clear).listRowInsets(EdgeInsets(top: 4, leading: 4, bottom: 8, trailing: 4))
            }
            Section {
                ForEach(RatingAxis.allCases) { axis in
                    HStack(spacing: 8) {
                        VStack(alignment: .leading, spacing: 2) {
                            Text(axis.title).font(.system(size: 14, weight: .bold)).foregroundStyle(.white)
                            Text(axis.caption).font(.system(size: 10)).foregroundStyle(ZK.caption).lineLimit(1)
                        }
                        Spacer(minLength: 0)
                        StarPicker(value: Binding(get: { scores[axis] ?? 3 }, set: { scores[axis] = $0 }))
                    }
                    .padding(.vertical, 2)
                }
            }
            Section {
                VStack(alignment: .leading, spacing: 10) {
                    CaptionLabel(text: "おすすめの季節・時間帯", size: 10)
                    LazyVGrid(columns: [GridItem(.adaptive(minimum: 64), spacing: 8)], alignment: .leading, spacing: 8) {
                        ForEach(seasonOptions, id: \.self) { s in
                            Chip(text: s, selected: seasons.contains(s))
                                .onTapGesture { if seasons.contains(s) { seasons.remove(s) } else { seasons.insert(s) } }
                        }
                    }
                    Stepper("交通量: \(traffic == 0 ? "未入力" : "\(traffic)/5")", value: $traffic, in: 0...5)
                        .font(.system(size: 14)).foregroundStyle(ZK.body)
                }
                .listRowBackground(Color.clear).listRowInsets(EdgeInsets(top: 8, leading: 4, bottom: 8, trailing: 4))
            }
            Section {
                TextField("", text: $comment,
                          prompt: Text("この道の見どころ、注意点など").foregroundStyle(ZK.disabled),
                          axis: .vertical).lineLimit(3...6)
            } header: { CaptionLabel(text: "コメント", size: 10) }
            MediaPickerSection(pending: $pending)
            Section {
                TextField("", text: $videoURL,
                          prompt: Text("https://www.youtube.com/watch?v=...").foregroundStyle(ZK.disabled))
                    .keyboardType(.URL).textInputAutocapitalization(.never).autocorrectionDisabled()
            } header: { CaptionLabel(text: "紹介動画の URL（任意）", size: 10) }
            Section {
                Button {
                    Task { await submit() }
                } label: {
                    HStack(spacing: 8) {
                        if isSubmitting { ProgressView().tint(ZK.primaryButtonText) }
                        Text(isSubmitting && !pending.isEmpty ? "写真・動画を送信中…" : "投稿する")
                    }
                }
                .buttonStyle(PrimaryButtonStyle(height: 54, radius: 16, font: .system(size: 17, weight: .bold)))
                .disabled(isSubmitting)
                .listRowBackground(Color.clear).listRowInsets(EdgeInsets())
                Text("走った記録がなくても投稿できます。同じ道へは一人 1 件まで。後から直せます。\n書くとこの道は枠を使わずに見られますが、枠は増えません。")
                    .font(.system(size: 11)).foregroundStyle(ZK.caption)
                    .multilineTextAlignment(.center).frame(maxWidth: .infinity)
                    .listRowBackground(Color.clear)
            }
        }
        .scrollContentBackground(.hidden)
        .background(ZK.bg)
        .tint(ZK.accent)
    }

    private func submit() async {
        guard let userId = app.backend.currentUserId else {
            app.lastError = "投稿するにはログインが必要です。マイページからログインしてください。"
            return
        }
        isSubmitting = true
        defer { isSubmitting = false }
        let seasonText = seasonOptions.filter { seasons.contains($0) }.joined(separator: "・")
        // 走行記録に紐づかない評価。rideLogId を空にすることで、
        // サーバー側で閲覧枠を増やさず、一人一道 1 件に制限される
        let rating = RoadRating(
            roadId: road.id, userId: userId, rideLogId: nil,
            scenery: scores[.scenery] ?? 3, rideQuality: scores[.rideQuality] ?? 3,
            winding: scores[.winding] ?? 3, restStops: scores[.restStops] ?? 3,
            parking: scores[.parking] ?? 3,
            traffic: traffic == 0 ? nil : traffic,
            season: seasonText.isEmpty ? nil : seasonText,
            comment: comment.isEmpty ? nil : comment,
            videoUrl: validatedVideoURL, riddenAt: nil)
        do {
            try await app.backend.submitRating(rating)
            var failed = 0
            for m in pending {
                do { _ = try await app.backend.publish(m, roadId: road.id, ratingId: rating.id, userId: userId) }
                catch { failed += 1 }
            }
            if failed > 0 { uploadNote = "写真・動画 \(failed) 件の送信に失敗しました" }
            await app.refreshAccount()
            onPosted()
            ReviewPrompter.record(.ratingPosted)
            done = true
        } catch {
            let m = error.localizedDescription
            if m.contains("road_ratings_no_ride_unique") || m.contains("duplicate key") {
                app.lastError = "この道にはすでに投稿しています。「⋯」から「自分の評価を直す」でご変更ください。"
            } else {
                app.lastError = m
            }
        }
    }
}
