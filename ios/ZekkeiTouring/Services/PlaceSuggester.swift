import Foundation
import MapKit
import CoreLocation

/// 投稿画面の「始点・終点の目印」と「都道府県」を、区間の座標から埋めるための候補を出す。
/// Apple の地図データを使う（無料・キー不要・位置情報の許可も不要）。
/// 通信できないときや何も見つからないときは空を返し、これまでどおり手入力に任せる
enum PlaceSuggester {
    struct Suggestion {
        /// 都道府県（例: 長野県）
        var prefecture: String?
        /// 目印の候補。先頭を既定値に使う。重複なし
        var labels: [String]
    }

    /// 住所から取り出した文字だけを持ち回る（地図の型は並行処理をまたげないため）
    private struct Address {
        var prefecture: String?
        var landmarks: [String]
        var area: String?
    }

    static func suggest(at c: CLLocationCoordinate2D, poiRadiusM: Double = 800, limit: Int = 4) async -> Suggestion {
        let pois = await nearbyNames(c, radiusM: poiRadiusM)
        let addr = await address(c)
        // 湖・公園・峠などの広く知られた名前 → 近くの施設（近い順） → 「茅野市北山」のような地名、の順に並べる
        var ordered: [String] = addr?.landmarks ?? []
        ordered.append(contentsOf: pois)
        if let area = addr?.area { ordered.append(area) }
        var labels: [String] = []
        for s in ordered {
            let t = s.trimmingCharacters(in: .whitespacesAndNewlines)
            if !t.isEmpty && !labels.contains(t) { labels.append(t) }
            if labels.count >= limit { break }
        }
        return Suggestion(prefecture: addr?.prefecture, labels: labels)
    }

    /// 地点の近くにある施設の名前を、近い順に
    private static func nearbyNames(_ c: CLLocationCoordinate2D, radiusM: Double) async -> [String] {
        let req = MKLocalPointsOfInterestRequest(center: c, radius: radiusM)
        guard let res = try? await MKLocalSearch(request: req).start() else { return [] }
        let found = res.mapItems.compactMap { item -> (name: String, dist: Double)? in
            guard let name = item.name, !name.isEmpty else { return nil }
            return (name: name, dist: GeoUtils.distance(c, item.placemark.coordinate))
        }
        return found.sorted { $0.dist < $1.dist }.map { $0.name }
    }

    /// 座標から住所を引く
    private static func address(_ c: CLLocationCoordinate2D) async -> Address? {
        let loc = CLLocation(latitude: c.latitude, longitude: c.longitude)
        guard let marks = try? await CLGeocoder().reverseGeocodeLocation(loc, preferredLocale: Locale(identifier: "ja_JP")),
              let pm = marks.first else { return nil }
        let area = [pm.locality, pm.subLocality].compactMap { $0 }.joined()
        return Address(prefecture: pm.administrativeArea, landmarks: pm.areasOfInterest ?? [], area: area.isEmpty ? nil : area)
    }
}
