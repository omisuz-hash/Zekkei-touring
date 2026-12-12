import SwiftUI
import MapKit
import AVKit

/// 道の詳細（未解放 → 解放）
struct RoadDetailView: View {
    @AppStorage(MapLook.key) private var mapLookRaw = MapLook.hybrid.rawValue
    private var mapLook: MapLook { MapLook(rawValue: mapLookRaw) ?? .hybrid }

    @EnvironmentObject private var app: AppState
    @Environment(\.dismiss) private var dismiss
    @State var road: ZekkeiRoad
    @State private var ratings: [RoadRating] = []
    @State private var media: [RoadMedia] = []
    @State private var videos: [RoadVideo] = []
    @State private var spots: [RoadSpot] = []
    @State private var viewing: RoadMedia?
    @State private var showReport = false
    @State private var reportReason = ""
    @State private var showSignIn = false
    @State private var showAddMedia = false
    @State private var showNavOptions = false
    @State private var showDeleteMine = false
    @State private var editingRating: RoadRating?
    @State private var isDeletingMine = false
    /// 走行記録なしで、この道に評価を投稿する
    @State private var showRate = false

    private var unlocked: Bool { app.isUnlocked(road) }

    var body: some View {
        ScrollView {
            // 子の 1 つが幅を押し広げても画面からはみ出さないようにする
            VStack(alignment: .leading, spacing: 16) {
                hero
                header
                routeRow
                if !spots.isEmpty {
                    if unlocked { spotSection } else { spotTeaser }
                }
                HStack(spacing: 8) {
                    StatTile(caption: "スコア", value: road.overallScore.map { String(format: "%.1f", $0) } ?? "–",
                             note: road.ratingCount > 0 ? "\(road.ratingCount) 件" : (road.isProvisional ? "動画から推定" : "評価待ち"), valueColor: ZK.highlight)
                    StatTile(caption: "絶景度", value: road.displayScenery.map { String(format: "%.1f", $0) } ?? "–",
                             note: road.ratingCount > 0 ? (road.avgScenery.map { $0 >= 4.5 ? "最高評価" : "5 点満点" } ?? "") : (road.isProvisional ? "動画から推定" : "評価待ち"))
                    StatTile(caption: "動画", value: "\(videos.count)", note: "YouTube")
                }
                // 主操作（閲覧枠を使う / ログイン）は半分の高さでも見える位置に置く
                if !unlocked { lockedContent }
                if let note = road.geometryNote {
                    Text(note).font(.system(size: 10)).foregroundStyle(ZK.caption)
                }
                // 動画は閲覧枠の外（無料側）。YouTube の規約上、視聴に条件を付けない
                if !videos.isEmpty { videoSection }
                if unlocked { unlockedContent }
                if !unlocked && !videos.isEmpty {
                    Text("上に引き上げると全体が見えます").font(.system(size: 11)).foregroundStyle(ZK.disabled).frame(maxWidth: .infinity)
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(.horizontal, 18).padding(.top, 8).padding(.bottom, 24)
        }
        .toolbar {
            ToolbarItem(placement: .topBarTrailing) {
                Menu {
                    if myRating == nil {
                        Button { rateTapped() } label: { Label("この道を評価する", systemImage: "star.bubble") }
                    }
                    Button { addMediaTapped() } label: { Label("写真・動画を追加", systemImage: "photo.badge.plus") }
                    if let mine = myRating {
                        Button { editingRating = mine } label: { Label("自分の評価を直す", systemImage: "square.and.pencil") }
                    }
                    if hasMyContribution {
                        Button(role: .destructive) { showDeleteMine = true } label: {
                            Label("自分の投稿を取り消す", systemImage: "trash")
                        }
                    }
                    Button(role: .destructive) { showReport = true } label: { Label("この道を通報", systemImage: "flag") }
                } label: { Image(systemName: "ellipsis.circle").foregroundStyle(.white) }
            }
        }
        .toolbarBackground(.hidden, for: .navigationBar)
        .alert("自分の投稿を取り消しますか", isPresented: $showDeleteMine) {
            Button("取り消す", role: .destructive) { Task { await deleteMine() } }
            Button("やめる", role: .cancel) {}
        } message: {
            Text("あなたが付けた評価と、あなたが上げた写真・動画を削除します。"
                 + "この道をあなたが作っていて、ほかの人の評価がまだ無い場合は、道そのものも削除されます。")
        }
        // ナビの出発地の選択。ヒーロー地図からもボタンからも同じものを出す
        .confirmationDialog("どこから走り始めますか", isPresented: $showNavOptions, titleVisibility: .visible) {
            Button("絶景道の始点から終点まで") { openNavigation(.roadStart) }
            Button("現在地から（始点を経由して走り切る）") { openNavigation(.currentLocation) }
            Button("逆向き：終点から始点まで") { openNavigation(.reversed) }
            Button("逆向き：現在地から（終点を経由して走り切る）") { openNavigation(.reversedFromCurrent) }
            Button("キャンセル", role: .cancel) {}
        } message: {
            Text("「現在地から」を選ぶと、始点までの道のりと道中が 1 本の経路になります。\n"
                 + "いまは経由地を「\(ZekkeiRoad.RouteDetail.stored.title)」で渡します。"
                 + "Google マップは経由地に着くたび案内をいったん終えるため、音声だけで走るときはマイページで減らせます。")
        }
        .alert("通報の理由", isPresented: $showReport) {
            TextField("理由", text: $reportReason)
            Button("送信") { report(targetType: "road", id: road.id) }
            Button("キャンセル", role: .cancel) {}
        }
        .sheet(isPresented: $showSignIn) { SignInView() }
        .sheet(isPresented: $showAddMedia) {
            AddMediaView(road: road) { added in
                media = added + media
                Task { if let fresh = try? await app.backend.road(id: road.id) { road = fresh } }
            }
        }
        .sheet(isPresented: $showRate) {
            RateRoadView(road: road) {
                Task {
                    // 投稿するとこの道は解放されるため、解放の状態ごと取り直す
                    await app.refreshAccount()
                    ratings = (try? await app.backend.ratings(for: road.id)) ?? []
                    media = (try? await app.backend.media(for: road.id)) ?? []
                    if let fresh = try? await app.backend.road(id: road.id) { road = fresh }
                }
            }
            .environmentObject(app)
        }
        .sheet(item: $editingRating) { r in
            EditRatingView(rating: r) {
                Task {
                    ratings = (try? await app.backend.ratings(for: road.id)) ?? []
                    if let fresh = try? await app.backend.road(id: road.id) { road = fresh }
                }
            }
            .environmentObject(app)
        }
        .sheet(item: $viewing) { m in
            MediaViewer(media: m, url: app.backend.publicURL(bucket: m.bucket, path: m.storagePath))
        }
        .task { videos = (try? await app.backend.videos(for: road.id)) ?? [] }
        .onAppear { ReviewPrompter.record(.roadOpened(road.id)) }
        .onDisappear { ReviewPrompter.requestAttempt() }
        // 評価が投稿されると集計が変わるため、開くたびに取り直す
        .task {
            if let fresh = try? await app.backend.road(id: road.id) { road = fresh }
        }
        .task {
            // 動画から抽出したスポットを先に出し、Apple の地図データで展望台・道の駅を補う
            var fromVideos: [RoadSpot] = []
            do { fromVideos = try await app.backend.spots(for: road.id) } catch {
                #if DEBUG
                print("spots の読み込みに失敗: \(error)")
                #endif
            }
            spots = fromVideos
            let extra = await SpotFinder.nearby(road: road, excluding: fromVideos)
            if !extra.isEmpty { spots = fromVideos + extra }
        }
        // 評価は、解放の前でも読み込む。自分が投稿済みかを判定するために要る。
        // 画面に出すかどうかは unlockedContent 側で分ける
        .task(id: road.id) {
            ratings = (try? await app.backend.ratings(for: road.id)) ?? []
        }
        .task(id: unlocked) {
            guard unlocked else { return }
            media = (try? await app.backend.media(for: road.id)) ?? []
        }
        .preferredColorScheme(.dark)
    }

    // MARK: 部品

    /// ヒーロー: 代表写真（無ければ動画のサムネイル）と、道全体が収まる地図
    private var hero: some View {
        VStack(spacing: 8) {
            if let url = heroImageURL {
                AsyncImage(url: url) { phase in
                    if case .success(let img) = phase { img.resizable().scaledToFill() } else { Color.white.opacity(0.05) }
                }
                .frame(height: 190).frame(maxWidth: .infinity).clipped()
                .overlay(alignment: .bottomLeading) {
                    LinearGradient(colors: [.clear, .black.opacity(0.55)], startPoint: .center, endPoint: .bottom)
                    if case .video(_, let v) = heroContent {
                        // 押せば動画へ飛ぶと分かるよう、YouTube の記号を立てる
                        HStack(spacing: 7) {
                            Image(systemName: "play.fill").font(.system(size: 11, weight: .black)).foregroundStyle(.white)
                                .frame(width: 30, height: 21)
                                .background(Color(hex: 0xFF0000), in: RoundedRectangle(cornerRadius: 6, style: .continuous))
                            Text(v.channel ?? "YouTube で見る").font(.system(size: 11, weight: .semibold))
                                .foregroundStyle(.white).lineLimit(1)
                        }
                        .padding(10)
                    }
                }
                .clipShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
                // 動画のサムネイルを出しているときは、押したらその動画へ
                .contentShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
                .onTapGesture {
                    if case .video(_, let v) = heroContent, let u = v.playURL { UIApplication.shared.open(u) }
                }
            }
            Map(initialPosition: .region(region)) {
                MapPolyline(coordinates: road.coordinates).stroke(ZK.color(for: road).opacity(0.35), lineWidth: 14)
                MapPolyline(coordinates: road.coordinates).stroke(ZK.color(for: road), lineWidth: 5)
                if let s = road.coordinates.first { Annotation("", coordinate: s) { pin("S") } }
                if let e = road.coordinates.last { Annotation("", coordinate: e) { pin("E") } }
                // スポットの位置も閲覧枠の対象。解放前は地図にも出さない
                ForEach(unlocked ? spots : []) { sp in
                    Annotation(sp.name, coordinate: sp.coordinate, anchor: .bottom) { spotPin(sp) }
                        .annotationTitles(.hidden)
                }
            }
            .zkMapStyle(mapLook, elevation: .flat)
            .mapControlVisibility(.hidden)
            .allowsHitTesting(false)
            .frame(height: heroImageURL == nil ? 220 : 160)
            .clipShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
            .overlay(RoundedRectangle(cornerRadius: 14, style: .continuous).stroke(ZK.border, lineWidth: 1))
            .overlay(alignment: .bottomTrailing) {
                Label(unlocked ? "Google マップでナビ" : "閲覧枠を使うと地図アプリへ渡せます",
                      systemImage: unlocked ? "arrow.up.right.square" : "lock.fill")
                    .font(.system(size: 11, weight: .semibold))
                    .foregroundStyle(unlocked ? .white : Color.white.opacity(0.65))
                    .padding(.horizontal, 10).padding(.vertical, 6).glassPill(radius: 999).padding(8)
            }
            .contentShape(Rectangle())
            .onTapGesture { if unlocked { showNavOptions = true } }
        }
    }

    /// スポットのピン。動画由来は明るく、Apple の地図データ由来は控えめに
    private func spotPin(_ sp: RoadSpot) -> some View {
        Image(systemName: sp.icon).font(.system(size: 9, weight: .bold))
            .foregroundStyle(sp.isCurated ? ZK.primaryButtonText : .white)
            .frame(width: 20, height: 20)
            .background(sp.isCurated ? ZK.accent : Color.black.opacity(0.55))
            .clipShape(Circle())
            .overlay(Circle().stroke(sp.isCurated ? .white.opacity(0.9) : .white.opacity(0.4), lineWidth: 1))
    }

    /// 立ち寄りスポット: タップで Google マップにその場所を表示
    /// 枠を使う前のスポット。何件あるかだけ伝え、場所は見せない
    private var spotTeaser: some View {
        HStack(spacing: 10) {
            Image(systemName: "mappin.and.ellipse").font(.system(size: 15)).foregroundStyle(ZK.accent)
            VStack(alignment: .leading, spacing: 2) {
                Text("立ち寄りスポット \(spots.count) 件").font(.system(size: 13, weight: .semibold)).foregroundStyle(.white)
                Text("展望台・飲食店・道の駅など。閲覧枠を使うと場所と地図への案内が見られます")
                    .font(.system(size: 11)).foregroundStyle(ZK.caption)
            }
            Spacer(minLength: 0)
            Image(systemName: "lock.fill").font(.system(size: 12)).foregroundStyle(ZK.caption)
        }
        .padding(12).innerGroup(radius: 12)
    }

    private var spotSection: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack {
                CaptionLabel(text: "立ち寄りスポット")
                Spacer()
                if spots.contains(where: { $0.isCurated }) {
                    Text(spots.contains(where: { $0.isFromVideo }) ? "● 動画で紹介・名所" : "● 沿線の名所").font(.system(size: 9, weight: .semibold)).foregroundStyle(ZK.accent)
                }
            }
            ScrollView(.horizontal, showsIndicators: false) {
                HStack(spacing: 8) {
                    ForEach(spots) { sp in
                        Button {
                            if let u = sp.googleMapsURL { UIApplication.shared.open(u) }
                        } label: { spotCard(sp) }
                    }
                }
            }
        }
    }

    /// スポットのカード: 代表写真（Wikimedia Commons または紹介動画のサムネイル）＋ 名前 ＋ 一言
    private func spotCard(_ sp: RoadSpot) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            ZStack(alignment: .topLeading) {
                if let url = sp.photoURL {
                    AsyncImage(url: url) { phase in
                        if case .success(let img) = phase { img.resizable().scaledToFill() } else { spotPlaceholder(sp) }
                    }
                } else {
                    spotPlaceholder(sp)
                }
                Image(systemName: sp.icon).font(.system(size: 9, weight: .bold))
                    .foregroundStyle(sp.isCurated ? ZK.primaryButtonText : .white)
                    .frame(width: 18, height: 18)
                    .background(sp.isCurated ? ZK.accent : Color.black.opacity(0.55)).clipShape(Circle())
                    .padding(6)
            }
            .frame(width: 150, height: 84).clipped()
            VStack(alignment: .leading, spacing: 2) {
                Text(sp.name).font(.system(size: 12, weight: .bold)).foregroundStyle(.white).lineLimit(1)
                Text(sp.note?.isEmpty == false ? sp.note! : sp.kindLabel).font(.system(size: 9)).foregroundStyle(ZK.caption).lineLimit(1)
                if let credit = sp.photoCredit, sp.photoSource == "commons" || sp.photoSource == "wikipedia" {
                    Text(credit).font(.system(size: 7)).foregroundStyle(ZK.disabled).lineLimit(1)
                }
            }
            .padding(.horizontal, 8).padding(.vertical, 6).frame(width: 150, alignment: .leading)
        }
        .background(sp.isCurated ? ZK.tagBg : Color.white.opacity(0.04))
        .clipShape(RoundedRectangle(cornerRadius: 10))
        .overlay(RoundedRectangle(cornerRadius: 10).stroke(sp.isCurated ? ZK.accent.opacity(0.6) : ZK.chipBorder, lineWidth: 1))
    }

    private func spotPlaceholder(_ sp: RoadSpot) -> some View {
        ZStack {
            LinearGradient(colors: [Color(hex: 0x1B2A33), Color(hex: 0x0F1A21)], startPoint: .top, endPoint: .bottom)
            Image(systemName: sp.icon).font(.system(size: 22)).foregroundStyle(ZK.caption.opacity(0.6))
        }
    }

    private func pin(_ t: String) -> some View {
        Text(t).font(.system(size: 9, weight: .heavy)).foregroundStyle(ZK.primaryButtonText)
            .frame(width: 18, height: 18).background(ZK.highlight).clipShape(Circle())
            .overlay(Circle().stroke(.black.opacity(0.5), lineWidth: 1))
    }

    /// ヒーローに何を出しているか。動画のサムネイルのときは、押して YouTube へ渡せるよう動画も持つ
    private enum Hero {
        case photo(URL)
        case video(URL, RoadVideo)
        var url: URL { switch self { case .photo(let u): return u; case .video(let u, _): return u } }
    }

    private var heroContent: Hero? {
        if let cover = road.coverPath, let u = app.backend.publicURL(bucket: MediaKind.photo.bucket, path: cover) { return .photo(u) }
        // スポットに本物の写真が 2 枚以上あるときだけ、展望台を優先してヒーローに使う（1 枚だけならカード側に残す）
        let real = spots.filter(\.hasRealPhoto)
        if real.count >= 2, let sp = real.first(where: { $0.kind == "viewpoint" }) ?? real.first, let u = sp.photoURL { return .photo(u) }
        if let top = videos.first, let u = URL(string: "https://i.ytimg.com/vi/\(top.videoId)/hqdefault.jpg") { return .video(u, top) }
        return nil
    }

    private var heroImageURL: URL? { heroContent?.url }

    private var region: MKCoordinateRegion {
        let c = GeoUtils.center(of: road.coordinates) ?? CLLocationCoordinate2D(latitude: 36, longitude: 138)
        let lats = road.coordinates.map(\.latitude), lngs = road.coordinates.map(\.longitude)
        return MKCoordinateRegion(center: c, span: MKCoordinateSpan(
            latitudeDelta: max(0.03, ((lats.max() ?? 0) - (lats.min() ?? 0)) * 1.5),
            longitudeDelta: max(0.03, ((lngs.max() ?? 0) - (lngs.min() ?? 0)) * 1.5)))
    }

    private var header: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack(spacing: 10) {
                CodeTag(code: road.shortCode, fromVideo: road.isFromVideos, muted: road.ratingCount == 0)
                Text(road.isFromVideos ? "動画・編集部登録" : "ライダー投稿").font(.system(size: 10)).foregroundStyle(ZK.caption)
            }
            Text(road.name).font(.system(size: 24, weight: .bold)).foregroundStyle(.white).fixedSize(horizontal: false, vertical: true)
            Text(road.prefecture ?? "").font(.system(size: 12)).foregroundStyle(ZK.caption)
        }
    }

    private var routeRow: some View {
        HStack(alignment: .center, spacing: 8) {
            VStack(alignment: .leading, spacing: 3) {
                CaptionLabel(text: "始点")
                Text(road.startLabel ?? "–").font(.system(size: 17, weight: .bold)).foregroundStyle(.white).lineLimit(1)
            }
            Spacer(minLength: 0)
            VStack(spacing: 4) {
                Text(road.lengthKmText).font(.system(size: 10)).foregroundStyle(ZK.body)
                HStack(spacing: 0) {
                    Circle().fill(ZK.accent).frame(width: 5, height: 5)
                    Rectangle().fill(ZK.accent).frame(width: 86, height: 1)
                    Circle().fill(ZK.accent).frame(width: 5, height: 5)
                }
                Text(road.curviness.map { String(format: "曲がり %.0f%%", $0 * 100) } ?? " ").font(.system(size: 10)).foregroundStyle(ZK.caption)
            }
            Spacer(minLength: 0)
            VStack(alignment: .trailing, spacing: 3) {
                CaptionLabel(text: "終点")
                Text(road.endLabel ?? "–").font(.system(size: 17, weight: .bold)).foregroundStyle(.white).lineLimit(1)
            }
        }
        .padding(.horizontal, 14).padding(.vertical, 12)
        .innerGroup(radius: 14, thin: true)
    }

    private var lockedContent: some View {
        VStack(spacing: 10) {
            if app.isSignedIn {
                Button {
                    Task { _ = await app.unlock(road) }
                } label: {
                    HStack(spacing: 8) {
                        Text("閲覧枠を 1 つ使って見る")
                        Text("残り \(app.creditBalance)").fontWeight(.regular).opacity(0.7)
                    }
                }
                .buttonStyle(PrimaryButtonStyle())
                .disabled(app.creditBalance <= 0)
                Text("評価の内訳・立ち寄りスポットの場所・Google マップへのナビが見られます。\n走った記録から絶景道を投稿すると閲覧枠が増えます。")
                    .font(.system(size: 11)).foregroundStyle(ZK.caption).multilineTextAlignment(.center)
                Text("閲覧枠は毎月 10 つ補充されます").font(.system(size: 11)).foregroundStyle(ZK.disabled)
                // 投稿は貢献であり、枠を使わせる筋合いがない。
                // 投稿するとこの道は解放されるため、枠が無い人の出口にもなる
                if myRating == nil {
                    Divider().overlay(ZK.border).padding(.vertical, 2)
                    Button { rateTapped() } label: {
                        HStack(spacing: 6) {
                            Image(systemName: "star.bubble").font(.system(size: 13, weight: .semibold))
                            Text("この道を知っている — 評価を書く").font(.system(size: 14, weight: .bold))
                        }
                        .foregroundStyle(ZK.accent)
                    }
                    Text("走った記録がなくても投稿できます。\n書くとこの道は枠を使わずに見られますが、枠は増えません。")
                        .font(.system(size: 11)).lineSpacing(3).foregroundStyle(ZK.caption)
                        .multilineTextAlignment(.center)
                }
            } else {
                Button("ログインして見る") { showSignIn = true }.buttonStyle(PrimaryButtonStyle())
            }
        }
        .padding(.top, 4)
    }

    /// 注意事項。動画ごとの記述が「/」で連結されているため（言及の多い道では 100 件を超える）、
    /// 重複を除いて先頭の数件だけ出す。読点では切らない。文の途中で切れてしまうため
    private var cautions: [String] {
        guard let d = road.description else { return [] }
        let raw = d.split(separator: "\n").filter { $0.hasPrefix("注意") }
            .flatMap { $0.dropFirst(2).trimmingCharacters(in: CharacterSet(charactersIn: ": ：")).components(separatedBy: "/") }
            .map { $0.trimmingCharacters(in: .whitespaces) }
            .filter { !$0.isEmpty }
        var seen = Set<String>()
        var out: [String] = []
        for c in raw where seen.insert(c).inserted {
            out.append(c)
            if out.count >= 3 { break }
        }
        return out
    }

    private var bodyText: String {
        (road.description ?? "").split(separator: "\n").filter { !$0.hasPrefix("注意") && !$0.hasPrefix("（") }.joined(separator: "\n")
    }

    @ViewBuilder private var unlockedContent: some View {
        VStack(alignment: .leading, spacing: 10) {
            CaptionLabel(text: road.ratingCount > 0 ? "ライダーの評価" : "動画からの推定値（ライダー評価が付くと置き換わります）")
            ForEach(RatingAxis.allCases) { axis in
                AxisBar(title: axis.title, value: value(for: axis))
            }
        }
        if !cautions.isEmpty {
            VStack(alignment: .leading, spacing: 6) {
                CaptionLabel(text: "注意")
                ForEach(cautions, id: \.self) { c in
                    HStack(alignment: .top, spacing: 6) {
                        Image(systemName: "exclamationmark.triangle.fill")
                            .font(.system(size: 10)).foregroundStyle(ZK.accent).padding(.top, 2)
                        Text(c).font(.system(size: 12)).lineSpacing(4).foregroundStyle(ZK.body)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
        }
        if !bodyText.isEmpty {
            Text(bodyText).font(.system(size: 13)).lineSpacing(6).foregroundStyle(ZK.body)
        }
        if !media.isEmpty {
            VStack(alignment: .leading, spacing: 8) {
                CaptionLabel(text: "写真・動画 \(media.count)")
                ScrollView(.horizontal, showsIndicators: false) {
                    HStack(spacing: 8) {
                        ForEach(media) { m in
                            MediaThumb(media: m, url: app.backend.thumbnailURL(for: m)).onTapGesture { viewing = m }
                        }
                    }
                }
            }
        }
        VStack(alignment: .leading, spacing: 8) {
            HStack(alignment: .firstTextBaseline) {
                CaptionLabel(text: "コメント \(ratings.count)")
                Spacer(minLength: 8)
                if myRating == nil {
                    Button { rateTapped() } label: {
                        HStack(spacing: 4) {
                            Image(systemName: "star.bubble").font(.system(size: 11, weight: .semibold))
                            Text("この道を評価する").font(.system(size: 12, weight: .semibold))
                        }
                        .foregroundStyle(ZK.accent)
                    }
                }
            }
            if ratings.isEmpty {
                Text("まだコメントはありません。走った記録がなくても、知っている道なら評価を残せます。")
                    .font(.system(size: 13)).lineSpacing(4).foregroundStyle(ZK.caption)
            }
            ForEach(ratings) { r in
                VStack(alignment: .leading, spacing: 6) {
                    HStack(spacing: 8) {
                        AvatarView(path: r.author?.avatarUrl, name: r.authorName, size: 26)
                        Text(r.authorName).font(.system(size: 12, weight: .bold)).foregroundStyle(.white).lineLimit(1)
                        Text(RatingAxis.allCases.map { "\(r.score(for: $0))" }.joined(separator: " · ")).font(.system(size: 12, weight: .semibold)).foregroundStyle(ZK.accent)
                        Spacer(minLength: 0)
                        if let s = r.season, !s.isEmpty { Text(s).font(.system(size: 10)).foregroundStyle(ZK.caption) }
                    }
                    if let c = r.comment, !c.isEmpty { Text(c).font(.system(size: 13)).lineSpacing(5).foregroundStyle(ZK.body) }
                    // 自分の評価は、その場で直せるようにする（長押しに隠さない）
                    if r.userId == app.backend.currentUserId {
                        HStack(spacing: 8) {
                            Text("自分の評価").font(.system(size: 10, weight: .bold)).foregroundStyle(ZK.caption)
                            Spacer(minLength: 0)
                            Button { editingRating = r } label: {
                                Label("直す", systemImage: "square.and.pencil")
                                    .font(.system(size: 12, weight: .semibold)).foregroundStyle(ZK.accent)
                            }
                        }
                    }
                }
                .padding(12).innerGroup(radius: 12, thin: true)
                .contextMenu {
                    Button(role: .destructive) { report(targetType: "rating", id: r.id) } label: { Label("この投稿を通報", systemImage: "flag") }
                    Button(role: .destructive) { Task { try? await app.backend.block(userId: r.userId) } } label: { Label("この投稿者をブロック", systemImage: "hand.raised") }
                }
            }
        }
        Button { showNavOptions = true } label: {
            Label("Google マップでナビ", systemImage: "arrow.triangle.turn.up.right.diamond")
        }
        .buttonStyle(PrimaryButtonStyle())
    }

    private var videoSection: some View {
        VStack(alignment: .leading, spacing: 8) {
            CaptionLabel(text: "この道が登場する動画 \(videos.count)")
            ForEach(videos.prefix(3)) { v in
                if let url = v.playURL { Link(destination: url) { VideoRow(video: v) } }
            }
            if videos.count > 3 {
                NavigationLink {
                    List(videos) { v in
                        Group {
                            if let url = v.playURL { Link(destination: url) { VideoRow(video: v) } }
                        }
                        .listRowBackground(Color.clear)
                    }
                    .listStyle(.plain).background(ZK.bg).navigationTitle("動画一覧")
                } label: {
                    Text("すべての動画を見る（\(videos.count)）").font(.system(size: 13, weight: .semibold)).foregroundStyle(ZK.accent)
                }
            }
        }
    }

    private func value(for axis: RatingAxis) -> Double? {
        switch axis {
        case .scenery: return road.displayScenery
        case .rideQuality: return road.displayRideQuality
        case .winding: return road.displayWinding
        case .restStops: return road.displayRestStops
        case .parking: return road.displayParking
        }
    }

    private func report(targetType: String, id: UUID) {
        let reason = reportReason.isEmpty ? "不適切な内容" : reportReason
        Task { try? await app.backend.report(targetType: targetType, targetId: id, reason: reason) }
        reportReason = ""
    }

    /// Google マップに「この道に沿った経路」を渡す。Google マップのアプリが入っていれば自動でそちらが開き、そのままナビに使える
    /// 写真・動画の追加。ログインは必要だが、走行記録は無くてよい
    private func addMediaTapped() {
        if app.isSignedIn { showAddMedia = true } else { showSignIn = true }
    }

    private func rateTapped() {
        if app.isSignedIn { showRate = true } else { showSignIn = true }
    }

    /// この道に付けた自分の評価（あれば）
    private var myRating: RoadRating? {
        guard let me = app.backend.currentUserId else { return nil }
        return ratings.first { $0.userId == me }
    }

    /// この道に自分の投稿があるか
    private var hasMyContribution: Bool {
        guard let me = app.backend.currentUserId else { return false }
        return ratings.contains { $0.userId == me } || media.contains { $0.userId == me }
    }

    private func deleteMine() async {
        guard let me = app.backend.currentUserId else { return }
        isDeletingMine = true
        defer { isDeletingMine = false }
        do {
            // 先に保管してある実体を消す（データベースの行が消えると場所が分からなくなるため）
            for bucket in Set(media.filter { $0.userId == me }.map(\.bucket)) {
                let paths = media.filter { $0.userId == me && $0.bucket == bucket }.map(\.storagePath)
                try? await app.backend.removeStorageObjects(bucket: bucket, paths: paths)
            }
            let roadGone = try await app.backend.deleteMyContribution(roadId: road.id)
            app.store.forgetPublishedRoad(road.id)
            await app.refreshAccount()
            if roadGone {
                dismiss()
            } else {
                ratings = (try? await app.backend.ratings(for: road.id)) ?? []
                media = (try? await app.backend.media(for: road.id)) ?? []
                if let fresh = try? await app.backend.road(id: road.id) { road = fresh }
            }
        } catch {
            app.lastError = error.localizedDescription
        }
    }

    private func openNavigation(_ origin: ZekkeiRoad.RouteOrigin) {
        // Google マップが入っていなければ Safari の案内ページに落ちるため、
        // その場合は Apple マップに渡す（経由地は 1 か所までだが、ナビは始められる）
        let hasGoogleMaps = URL(string: "comgooglemaps://").map { UIApplication.shared.canOpenURL($0) } ?? false
        let url = hasGoogleMaps ? road.googleMapsRouteURL(from: origin) : road.appleMapsRouteURL(from: origin)
        guard let url else { return }
        UIApplication.shared.open(url)
        // 地図アプリから戻ってきたときに、レビューを頼む候補にする
        ReviewPrompter.record(.exportedToMaps)
    }
}

/// 動画の 1 行（96×54 サムネイル・タイトル・チャンネル・登場時刻）
struct VideoRow: View {
    let video: RoadVideo
    var body: some View {
        HStack(spacing: 10) {
            AsyncImage(url: video.thumbnailURL) { phase in
                if case .success(let img) = phase { img.resizable().scaledToFill() } else { Color.white.opacity(0.06) }
            }
            .frame(width: 96, height: 54).clipped().clipShape(RoundedRectangle(cornerRadius: 6))
            VStack(alignment: .leading, spacing: 3) {
                Text(video.title ?? "動画").font(.system(size: 13, weight: .semibold)).foregroundStyle(.white).lineLimit(2)
                HStack(spacing: 6) {
                    if let c = video.channel { Text(c).font(.system(size: 11)).foregroundStyle(ZK.caption).lineLimit(1) }
                    if let t = video.timestampLabel, !t.isEmpty {
                        Text(t).font(.system(size: 10, weight: .semibold)).foregroundStyle(ZK.accent)
                    }
                }
            }
            Spacer(minLength: 0)
            Image(systemName: "arrow.up.right").font(.system(size: 12)).foregroundStyle(ZK.caption)
        }
        .padding(8).innerGroup(radius: 10, thin: true)
    }
}

/// 一覧用のサムネイル
struct MediaThumb: View {
    let media: RoadMedia
    let url: URL?
    var body: some View {
        AsyncImage(url: url) { phase in
            switch phase {
            case .success(let img): img.resizable().scaledToFill()
            case .failure: Image(systemName: "photo").foregroundStyle(ZK.caption)
            default: ProgressView().tint(.white)
            }
        }
        .frame(width: 104, height: 104).clipped()
        .clipShape(RoundedRectangle(cornerRadius: 10))
        .overlay(alignment: .bottomLeading) {
            if media.kind == .video {
                Label(media.durationS.map { String(format: "%.0f:%02.0f", ($0 / 60).rounded(.down), $0.truncatingRemainder(dividingBy: 60)) } ?? "", systemImage: "play.fill")
                    .font(.system(size: 10, weight: .semibold)).foregroundStyle(.white).padding(4)
                    .background(.black.opacity(0.55), in: RoundedRectangle(cornerRadius: 4)).padding(4)
            }
        }
    }
}

/// 全画面表示。写真は拡大、動画は再生
struct MediaViewer: View {
    let media: RoadMedia
    let url: URL?
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        NavigationStack {
            Group {
                if media.kind == .video, let url {
                    VideoPlayer(player: AVPlayer(url: url))
                } else {
                    AsyncImage(url: url) { phase in
                        if case .success(let img) = phase { img.resizable().scaledToFit() } else { ProgressView().tint(.white) }
                    }
                }
            }
            .background(.black)
            .toolbar { ToolbarItem(placement: .topBarTrailing) { Button("閉じる") { dismiss() } } }
        }
        .preferredColorScheme(.dark)
    }
}
