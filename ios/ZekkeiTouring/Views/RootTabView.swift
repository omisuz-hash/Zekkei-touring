import SwiftUI
import StoreKit

struct RootTabView: View {
    @EnvironmentObject private var app: AppState
    @State private var showNickname = false
    @AppStorage("nicknamePrompted") private var nicknamePrompted = false
    @Environment(\.requestReview) private var requestReview
    @Environment(\.scenePhase) private var scenePhase

    init() {
        // タブバー: 半透明ダーク（デザイン v2）
        let tab = UITabBarAppearance()
        tab.configureWithTransparentBackground()
        tab.backgroundColor = UIColor(red: 14 / 255, green: 17 / 255, blue: 20 / 255, alpha: 0.9)
        tab.shadowColor = UIColor.white.withAlphaComponent(0.06)
        let inactive = UIColor(red: 110 / 255, green: 124 / 255, blue: 133 / 255, alpha: 1)
        tab.stackedLayoutAppearance.normal.iconColor = inactive
        tab.stackedLayoutAppearance.normal.titleTextAttributes = [.foregroundColor: inactive, .font: UIFont.systemFont(ofSize: 10, weight: .medium)]
        tab.stackedLayoutAppearance.selected.iconColor = .white
        tab.stackedLayoutAppearance.selected.titleTextAttributes = [.foregroundColor: UIColor.white, .font: UIFont.systemFont(ofSize: 10, weight: .medium)]
        UITabBar.appearance().standardAppearance = tab
        UITabBar.appearance().scrollEdgeAppearance = tab

        let nav = UINavigationBarAppearance()
        nav.configureWithTransparentBackground()
        nav.backgroundColor = UIColor(red: 11 / 255, green: 14 / 255, blue: 17 / 255, alpha: 0.9)
        nav.titleTextAttributes = [.foregroundColor: UIColor.white]
        nav.largeTitleTextAttributes = [.foregroundColor: UIColor.white]
        UINavigationBar.appearance().standardAppearance = nav
        UINavigationBar.appearance().scrollEdgeAppearance = nav
    }

    var body: some View {
        TabView {
            ExploreMapView()
                .tabItem { Label("探す", systemImage: "map") }
            RecordView()
                .tabItem { Label("記録", systemImage: "record.circle") }
            RidesListView()
                .tabItem { Label("走行記録", systemImage: "list.bullet") }
            ProfileView()
                .tabItem { Label("マイページ", systemImage: "person") }
        }
        .tint(.white)
        .preferredColorScheme(.dark)
        .sheet(isPresented: $showNickname) { NicknameView() }
        // レビュー依頼: 前面に戻ったとき（Google マップから戻った直後など）と、区切りのよい場面で確かめる
        .task { ReviewPrompter.noteActive() }
        .onChange(of: scenePhase) { _, phase in
            guard phase == .active else { return }
            ReviewPrompter.noteActive()
            attemptReview()
        }
        .onReceive(NotificationCenter.default.publisher(for: ReviewPrompter.attemptNotification)) { _ in attemptReview() }
        .onChange(of: app.profile?.needsNickname) { _, needs in
            // ログイン直後に一度だけニックネームの設定を促す（「あとで」も選べる）
            if needs == true, !nicknamePrompted {
                nicknamePrompted = true
                showNickname = true
            }
        }
        .alert("エラー", isPresented: Binding(get: { app.lastError != nil }, set: { if !$0 { app.lastError = nil } })) {
            Button("OK") { app.lastError = nil }
        } message: {
            Text(ZKError.humanized(app.lastError ?? ""))
        }
        .alert("取り込み", isPresented: Binding(get: { app.lastNotice != nil }, set: { if !$0 { app.lastNotice = nil } })) {
            Button("OK") { app.lastNotice = nil }
        } message: {
            Text(app.lastNotice ?? "")
        }
    }

    /// 条件を満たしていれば、Apple 標準のレビュー依頼を出す。画面の切り替わりと重ならないよう少し待つ
    private func attemptReview() {
        guard ReviewPrompter.shouldPrompt else { return }
        Task { @MainActor in
            try? await Task.sleep(nanoseconds: 1_500_000_000)
            guard ReviewPrompter.shouldPrompt, scenePhase == .active else { return }
            ReviewPrompter.markPrompted()
            requestReview()
        }
    }
}

#Preview {
    RootTabView().environmentObject(AppState(backend: MockBackend()))
}
