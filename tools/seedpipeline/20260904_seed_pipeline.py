#!/usr/bin/env python3
"""絶景道シード自動収集パイプライン（CLI）

  YOUTUBE_API_KEY=... GEMINI_API_KEY=... GOOGLE_MAPS_API_KEY=... python3 20260904_seed_pipeline.py run
  python3 20260904_seed_pipeline.py export        # out/ に SQL・GeoJSON・レポートを出力
  python3 20260904_seed_pipeline.py stats
  python3 20260904_seed_pipeline.py discover --keywords "絶景 ツーリング" --pages 1
  python3 20260904_seed_pipeline.py import-json ../youtube/out/20260904_youtube_videos.json   # 取得済みデータの取り込み
  python3 20260904_seed_pipeline.py models        # 使える Gemini モデル一覧
  python3 20260904_seed_pipeline.py selftest      # API を使わない動作確認

段階: discover（検索）→ fetch（概要欄・コメント取得）→ extract（Gemini で道を抽出）→ georeference（地図 API で形状）→ dedupe（重複統合）→ export
すべて SQLite（out/seedpipeline.sqlite）に保存され、何度実行しても続きから再開する。
"""
import argparse
import json
import os
import re
import sys
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.chdir(os.path.dirname(os.path.abspath(__file__)))

from seedpipeline.config import Config
from seedpipeline.pipeline import Pipeline, log
from seedpipeline.export import export_sql, export_geojson, export_report
from seedpipeline.youtube import parse_chapters


def cmd_import_json(p: Pipeline, path: str) -> int:
    """tools/youtube の取得結果（YouTube API 消費なし）を fetched 状態で取り込む"""
    with open(path, encoding="utf-8") as f:
        videos = json.load(f)
    n = 0
    for v in videos:
        v.setdefault("channel_id", "")
        v["chapters"] = v.get("chapters") or parse_chapters(v.get("description", ""))
        v["comments"] = [{"author": c.get("author", ""), "text": c.get("text", ""), "likes": c.get("likes", 0),
                          "replies": [r.get("text", "") if isinstance(r, dict) else r for r in c.get("replies", [])]}
                         for c in v.get("comments", []) if c.get("road_related", True)]
        p.store.add_discovered([{"id": v["id"], "title": v.get("title", ""), "channel": v.get("channel", ""), "channel_id": v["channel_id"]}], "import")
        p.store.save_video(v, "fetched")
        n += 1
    return n


def cmd_export(p: Pipeline, out_dir: str, min_conf: float, min_scenery: float = 2.5):
    stamp = date.today().strftime("%Y%m%d")
    os.makedirs(out_dir, exist_ok=True)
    sql = os.path.join(out_dir, f"{stamp}_seed_roads_auto.sql")
    gj = os.path.join(out_dir, f"{stamp}_roads_auto.geojson")
    rep = os.path.join(out_dir, f"{stamp}_seed_report.md")
    n1 = export_sql(p.store, sql, min_confidence=min_conf, min_scenery=min_scenery)
    n2 = export_geojson(p.store, gj)
    export_report(p.store, rep)
    log(f"SQL {n1} 本 → {sql}")
    log(f"GeoJSON {n2} 本 → {gj}（https://geojson.io に貼ると地図で確認できる）")
    log(f"レポート → {rep}")


def cmd_redraw(p: Pipeline, args) -> int:
    """始点・終点が県の中心点に飛んだ道を引き直す。--apply が無ければ対象を並べるだけ（費用なし）"""
    from seedpipeline.redraw import redraw, report
    res = redraw(p, args.apply, args.limit, log)
    if not args.apply:
        print(f"対象 {len(res['targets'])} 本（引き直すときは --apply）")
        for r, bad in res["targets"]:
            print(f"  [{r['id']}] {r['name']}（{r['prefecture']}・言及 {r['mentions']}） {'/'.join(r[b + '_label'] for b in bad)}")
        return 0
    path = os.path.join("out", f"{date.today():%Y%m%d}_redraw_report.md")
    with open(path, "w", encoding="utf-8") as f:
        f.write(report(res, date.today().isoformat()))
    log(f"引き直し {len(res['fixed'])} 本 / 据え置き {len(res['left'])} 本 → {path}")
    return 1 if res.get("aborted") else 0


def cmd_check(cfg: Config) -> bool:
    """4 つのキーを最小限の呼び出しで検証する（YouTube 1 ユニット、他は各 1 回）"""
    from seedpipeline.youtube import YouTube
    from seedpipeline.gemini import Gemini
    from seedpipeline.geo import GoogleGeo
    from seedpipeline.http import HTTPError
    ok = True

    def report(name, fn):
        nonlocal ok
        try:
            r = fn()
            print(f"  OK   {name}: {r}")
        except HTTPError as e:
            ok = False
            hint = ""
            if e.status == 403 and ("not been used" in e.body or "disabled" in e.body):
                hint = "（API が有効化されていません）"
            elif e.status in (400, 403):
                hint = "（キーが無効か、API の制限に含まれていません）"
            print(f"  NG   {name}: HTTP {e.status} {hint}\n       {e.body[:200]}")
        except Exception as e:
            ok = False
            print(f"  NG   {name}: {e}")

    print("キーの検証:")
    if cfg.youtube_api_key:
        report("YouTube Data API", lambda: YouTube(cfg.youtube_api_key, 100).videos(["dQw4w9WgXcQ"])[0]["title"][:30])
    else:
        ok = False; print("  NG   YouTube: YOUTUBE_API_KEY 未設定")
    if cfg.gemini_api_key:
        def gem():
            g = Gemini(cfg.gemini_api_key, cfg.gemini_model)
            try:
                return f"モデル {cfg.gemini_model} 応答: {g.ping()}"
            except HTTPError as e:
                models = [m for m in g.list_models() if "flash" in m or "pro" in m]
                raise RuntimeError(f"モデル {cfg.gemini_model} が使えません（HTTP {e.status}）。GEMINI_MODEL で指定できる候補: {', '.join(models[:10])}")
        report("Gemini API", gem)
    else:
        ok = False; print("  NG   Gemini: GEMINI_API_KEY 未設定")
    if cfg.geo_provider == "google":
        geo = GoogleGeo(cfg.google_geocoding_api_key, cfg.google_routes_api_key)
        report("Geocoding API", lambda: geo.geocode("白樺湖", "長野県"))
        report("Routes API", lambda: f"{len(geo.route([(138.157, 36.109), (138.138, 36.223)]))} 点の経路")
    else:
        print("  --   地図: OpenStreetMap（無料）を使用")
    print("結果:", "すべて OK" if ok else "問題あり")
    return ok


def _selftest_redraw():
    """県の中心点に飛んだ端だけを直し、確かめられない道は元の形のまま残すこと"""
    from types import SimpleNamespace
    from seedpipeline.geo import CachedGeo
    from seedpipeline.redraw import redraw, report, NEIGHBORS
    from seedpipeline.store import Store
    assert len(NEIGHBORS) == 47
    for a, ns in NEIGHBORS.items():
        assert all(a in NEIGHBORS[n].split() for n in ns.split()), a

    class GoogleGeo:  # 控えの鍵に型の名前を使うため、本物と同じ名前にする
        calls = 0
        last_address = ""
        def geocode(self, label, prefecture, municipality=""):
            self.calls += 1
            table = {("大分県", "水分峠"): (131.29, 33.25, "大分県", "日本、大分県由布市湯布院町"),
                     ("熊本県", "一の宮"): (131.12, 32.94, "熊本県", "日本、熊本県阿蘇市一の宮町"),
                     ("", "遠い峠"): (130.70, 31.90, "熊本県", "日本、熊本県人吉市"),
                     ("", "同名の町"): (131.0, 32.9, "熊本県", "日本、熊本県菊池市")}
            r = table.get((prefecture, label)) or ((131.358, 33.154, "大分県", "日本、大分県") if prefecture == "大分県" else None)
            self.last_address = r[3] if r else ""
            return r[:3] if r else None
        def route(self, points):
            return [points[0], ((points[0][0] + points[-1][0]) / 2, (points[0][1] + points[-1][1]) / 2), points[-1]]
    st = Store(":memory:")
    geo = CachedGeo(GoogleGeo(), st)
    old = [[131.29, 33.25], [131.358, 33.154]]
    ids = {}
    for name, end in (("直る道", "一の宮"), ("遠すぎる道", "遠い峠"), ("別の町に当たる道", "同名の町"), ("正しい道", "水分峠")):
        ids[name] = st.upsert_road(name, {"name": name, "prefecture": "大分県", "start_label": "水分峠", "end_label": end,
                                          "approx_length_km": 40, "confidence": 0.9}, "v" + name)
        st.save_geo(ids[name], old, 12000, 0.1, None)
        geo.geocode("水分峠", "大分県"); geo.geocode(end, "大分県")
    pipe = SimpleNamespace(store=st, geo=geo)
    geo.calls = 0
    res = redraw(pipe, log=lambda *_: None)
    assert {r["name"] for r, _ in res["targets"]} == {"直る道", "遠すぎる道", "別の町に当たる道"} and geo.calls == 0
    res = redraw(pipe, apply=True, log=lambda *_: None)
    assert [r["name"] for r, *_ in res["fixed"]] == ["直る道"], res["left"]
    r = st.road(ids["直る道"])
    assert json.loads(r["end_point"]) == [131.12, 32.94] and r["start_point"] is None and r["spots_status"] == "pending"
    for name in ("遠すぎる道", "別の町に当たる道", "正しい道"):
        assert json.loads(st.road(ids[name])["geom"]) == old, name
    assert len(redraw(pipe)["targets"]) == 2  # 直した道は次から対象にならない
    assert "直る道" in report(res, "2026-12-28")


def cmd_selftest():
    import math
    from seedpipeline.geo import decode_polyline, simplify, length_m, curviness, ewkt, line_overlap, one_way_of_out_and_back
    from seedpipeline.merge import road_key, normalize_name, name_relation, distinct_by_name, analyze
    from seedpipeline.store import Store
    line = decode_polyline("_p~iF~ps|U_ulLnnqC_mqNvxq`@")
    assert len(line) == 3 and abs(line[0][1] - 38.5) < 1e-6, line
    # 地点が見つからず県の中心点が返ったときは、始点・終点に使わない
    from seedpipeline.geo import build_geometry, is_prefecture_only, GeoError
    for addr in ("日本、大分県", "日本、北海道", "大分県, 日本"):
        assert is_prefecture_only(addr), addr
    for addr in ("", "日本、大分県由布市", "日本、〒869-2612 熊本県阿蘇市一の宮町宮地", "日本、京都府京都市"):
        assert not is_prefecture_only(addr), addr

    class _FakeGeo:
        last_address = ""
        def geocode(self, label, prefecture, municipality=""):
            self.last_address = "日本、大分県" if label == "阿蘇市一の宮" else "日本、大分県由布市"
            return (131.36, 33.15, "大分県") if label == "阿蘇市一の宮" else (131.29, 33.25, "大分県")
        def route(self, points):
            return [points[0], points[-1]]
    fake = {"name": "試験", "prefecture": "大分県", "start_label": "水分峠", "end_label": "阿蘇市一の宮"}
    try:
        build_geometry(_FakeGeo(), fake)
        raise AssertionError("県の中心点を終点に採用しています")
    except GeoError:
        pass
    assert build_geometry(_FakeGeo(), {**fake, "end_label": "由布市役所", "start_point": "[131.2, 33.2]"})["coords"]
    assert normalize_name("国道 411 号線 大菩薩ライン") == normalize_name("国道411号大菩薩ライン")
    assert road_key({"name": "ビーナスライン（白樺湖〜美ヶ原）", "prefecture": "長野県"}) == road_key({"name": "ビーナスライン", "prefecture": "長野県"})
    assert road_key({"name": "国道152号", "road_number": "国道152号", "prefecture": "長野県"}) == "num:国道152号:長野"
    a = [(138.157, 36.109), (138.196, 36.103), (138.185, 36.119)]
    assert line_overlap(a, a) == 1.0
    # 頂点を間引いた線とも重なると判定できる（頂点同士の距離で測ると取りこぼす）
    assert line_overlap(a, [a[0], a[-1]]) < 0.9 and line_overlap([a[0], a[1]], a) == 1.0
    # 名前の判定: 同じ道の呼び分けは統合し、区別語・路線番号違いは統合しない
    assert name_relation(normalize_name("ミルクロード"), normalize_name("阿蘇ミルクロード")) != "none"
    assert name_relation(normalize_name("林道川乗線"), normalize_name("林道日向沢線")) == "none"
    assert distinct_by_name(normalize_name("エサヌカ線"), normalize_name("裏エサヌカ線"))
    assert distinct_by_name(normalize_name("国道42号"), normalize_name("国道421号"))
    assert not distinct_by_name(normalize_name("ミルクロード"), normalize_name("阿蘇ミルクロード"))
    # 行って戻る経路は片道に切り、別の道を通って戻る周回路はそのまま
    assert one_way_of_out_and_back([(138.157 + i * 0.002, 36.109 + i * 0.001) for i in range(12)]
                                  + [(138.157 + i * 0.002, 36.109 + i * 0.001) for i in range(11, -1, -1)]) is not None
    assert one_way_of_out_and_back([(138.157 + 0.02 * math.cos(t * math.pi / 8), 36.109 + 0.02 * math.sin(t * math.pi / 8)) for t in range(17)]) is None
    assert length_m(a) > 5000 and 0 <= curviness(a) <= 1
    assert ewkt(a).startswith("SRID=4326;LINESTRING(138.157000 36.109000")
    st = Store(":memory:")
    st.add_discovered([{"id": "v1", "title": "t", "channel": "c", "channel_id": "ch"}], "test")
    st.save_video({"id": "v1", "title": "t", "channel": "c", "channel_id": "ch", "view_count": 10}, "fetched")
    rid = st.upsert_road("name:test", {"name": "test", "start_label": "a", "end_label": "b", "scenery_hint": 4, "confidence": 0.8}, "v1")
    st.add_discovered([{"id": "v2", "title": "t2", "channel": "c", "channel_id": "ch"}], "test")
    st.save_video({"id": "v2", "title": "t2", "channel": "c", "channel_id": "ch", "view_count": 5}, "fetched")
    rid2 = st.upsert_road("name:test", {"name": "test", "start_label": "a", "end_label": "b", "scenery_hint": 2, "confidence": 0.6}, "v2")
    r = st.roads()[0]
    assert rid == rid2 and r["mentions"] == 2 and abs(r["scenery_hint"] - 3.0) < 1e-9 and r["confidence"] == 0.8, r
    st.save_geo(rid, [list(c) for c in a], 5000, 0.3, None)
    assert st.roads(geo_ok_only=True)[0]["geo_status"] == "ok"
    # 統合と確認対象の判定が通ること（確認対象の保存・読み出しも含む）
    rs = [dict(r) for r in st.roads(statuses=("ok",))]
    for x in rs:
        x["_coords"] = [tuple(c) for c in json.loads(x["geom"])]
    dups, conflicts = analyze(rs)
    assert dups == [] and conflicts == []
    st.save_name_conflicts([("道A", "道B", 0.1)])
    assert st.name_conflicts()[0]["name_a"] == "道A"
    # まとまった失敗（API 側の障害）だけを抽出対象に戻し、個別の失敗は残す
    for i in range(25):
        st.add_discovered([{"id": f"f{i}", "title": "t", "channel": "c", "channel_id": "ch"}], "test")
        st.set_status(f"f{i}", "failed", "HTTP 403: key" if i < 24 else "HTTP 400: bad")
    assert st.restore_mass_failures(20) == 24 and st.stats().get("videos_failed") == 1
    # チャンネルの新着の拾い直し: 確認日の無いもの・古いものだけが対象になり、確認後は間隔があくまで外れる
    st.bump_channel("chA", "A", True)
    assert st.channels_to_recheck(7, 10) == []          # 投稿一覧を未取得のものは対象外
    st.db.execute("update channels set crawled=1 where id='chA'")
    assert [c["id"] for c in st.channels_to_recheck(7, 10)] == ["chA"]
    st.mark_channel_crawled("chA")
    assert st.channels_to_recheck(7, 10) == []
    st.db.execute("update channels set checked_at=date('now','localtime','-8 days') where id='chA'")
    assert [c["id"] for c in st.channels_to_recheck(7, 10)] == ["chA"]
    tmp = "out/_selftest.sql"
    os.makedirs("out", exist_ok=True)
    assert export_sql(st, tmp) == 1
    assert "insert into public.zekkei_roads" in open(tmp, encoding="utf-8").read()
    os.remove(tmp)
    _selftest_redraw()
    print("selftest ok")


COORD_RE = re.compile(r"(-?\d{1,2}\.\d{3,})\s*,\s*\+?\s*(-?\d{1,3}\.\d{3,})")


def _parse_point(text: str):
    """「35.4206,138.8713」や Google マップの URL から [経度, 緯度] を取り出す。
    "none" なら解除を表す空リストを返す"""
    t = (text or "").strip()
    if t.lower() in ("none", "なし", "解除"):
        return []
    m = COORD_RE.search(t.replace("%2C", ",").replace("%2c", ","))
    if not m:
        raise ValueError(f"座標として読めません: {text}（例: 35.4206,138.8713）")
    lat, lng = float(m.group(1)), float(m.group(2))
    if not (-90 <= lat <= 90 and -180 <= lng <= 180):
        raise ValueError(f"座標の範囲が不正です: {text}")
    return [lng, lat]


def cmd_contributors(p: Pipeline, args) -> int:
    """道の元になった動画のチャンネルを、貢献の多い順に並べる。
    謝意を伝える相手の一覧と、紹介の声かけ先を決めるための材料"""
    rows = p.store.contributors(args.limit)
    if not rows:
        print("まだ集計できる動画がありません")
        return 1

    stats = {}
    if args.with_stats:
        if not p.yt:
            print("（YOUTUBE_API_KEY が未設定のため、登録者数は取れません）\n")
        else:
            try:
                stats = p.yt.channel_stats([r["channel_id"] for r in rows])
                p._spend_yt()
            except Exception as e:
                print(f"（登録者数の取得に失敗したため、本数のみで出します: {e}）\n")

    def subs(r):
        v = stats.get(r["channel_id"], {}).get("subscribers")
        return "—" if v is None else f"{v:,}"

    total = sum(r["roads"] for r in rows)
    print(f"チャンネル {len(rows)} 件 / 道のべ {total} 本\n")
    head = f"{'順':>3}  {'道':>4} {'動画':>4}"
    if stats:
        head += f" {'登録者':>9}"
    print(head + f"  {'最新':<11} チャンネル")
    for i, r in enumerate(rows[:40], 1):
        line = f"{i:>3}  {r['roads']:>4} {r['videos']:>4}"
        if stats:
            line += f" {subs(r):>9}"
        print(line + f"  {(r['latest'] or '')[:10]:<11} {r['channel']}")
    if len(rows) > 40:
        print(f"      … ほか {len(rows) - 40} 件")
    if args.csv:
        import csv
        os.makedirs(os.path.dirname(args.csv) or ".", exist_ok=True)
        with open(args.csv, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.writer(f)
            w.writerow(["順位", "チャンネル名", "チャンネルID", "道の本数", "動画の本数",
                        "登録者数", "総再生数", "最新の投稿日", "チャンネルURL"])
            for i, r in enumerate(rows, 1):
                url = f"https://www.youtube.com/channel/{r['channel_id']}" if r["channel_id"] else ""
                st = stats.get(r["channel_id"], {})
                w.writerow([i, r["channel"], r["channel_id"], r["roads"], r["videos"],
                            st.get("subscribers", ""), st.get("views", ""),
                            (r["latest"] or "")[:10], url])
        print(f"\nCSV → {args.csv}")
    return 0


def _show_road(r: dict):
    via = ", ".join(json.loads(r["via_labels"] or "[]")) or "なし"
    km = f"{(r['length_m'] or 0) / 1000:.1f} km" if r.get("length_m") else "未取得"
    print(f"  [{r['id']}] {r['name']}（{r['prefecture']}）")
    print(f"      始点: {r['start_label']} / 終点: {r['end_label']} / 経由: {via}")
    print(f"      想定 {r['approx_length_km'] or '—'} km / 経路 {km} / 状態 {r['geo_status']}"
          + (f" ({r['geo_error']})" if r.get("geo_error") else ""))
    for label, v in (("始点", r.get("start_point")), ("終点", r.get("end_point"))):
        if v:
            pt = json.loads(v)
            print(f"      {label}の座標を留めています: {pt[1]:.5f},{pt[0]:.5f}")


def cmd_fix_road(p: Pipeline, args) -> int:
    """実走して分かった正しい区間を手で入れ、その 1 本だけ地図 API に問い直す。

    直す指定が無ければ、候補を並べて見せるだけで終わる（まず確認してから直せる）"""
    if not args.id and not args.query:
        print("道の名前の一部か、--id のどちらかを指定してください")
        return 1
    found = [p.store.road(args.id)] if args.id else p.store.find_roads(args.query)
    found = [r for r in found if r]
    if not found:
        print(f"「{args.query or args.id}」に当たる道がありません")
        return 1
    edits = {k: getattr(args, k) for k in ("start", "end", "via", "km", "pref", "start_at", "end_at")}
    if not any(v is not None for v in edits.values()):
        print(f"候補 {len(found)} 本:")
        for r in found:
            _show_road(r)
        print("\n直すときは --start / --end / --via / --km / --start-at / --end-at を付けてください（同名が複数なら --id も）")
        return 0
    if len(found) > 1:
        print(f"候補が {len(found)} 本あります。--id で 1 本に絞ってください:")
        for r in found:
            _show_road(r)
        return 1

    r = found[0]
    print("変更前:")
    _show_road(r)
    via = json.loads(r["via_labels"] or "[]")
    if args.via is not None:
        via = [v.strip() for v in args.via.split(",") if v.strip()]
    fix = {
        "start_label": args.start or r["start_label"],
        "start_municipality": r["start_municipality"] or "",
        "end_label": args.end or r["end_label"],
        "end_municipality": r["end_municipality"] or "",
        "via_labels": via,
        "approx_length_km": args.km if args.km is not None else r["approx_length_km"],
        "prefecture": args.pref or "",
    }
    try:
        start_pt = _parse_point(args.start_at) if args.start_at else None
        end_pt = _parse_point(args.end_at) if args.end_at else None
    except ValueError as e:
        print(e)
        return 1
    # apply_repair は言い直しとして座標の留めを解除するため、留め直しはその後に行う
    p.store.apply_repair(r["id"], fix)
    if start_pt is not None or end_pt is not None:
        p.store.pin_points(r["id"], start_pt, end_pt)
    elif r.get("start_point") or r.get("end_point"):
        # 既に留めてあった座標は、明示的に解除されない限り引き継ぐ
        p.store.pin_points(r["id"],
                           json.loads(r["start_point"]) if r.get("start_point") else None,
                           json.loads(r["end_point"]) if r.get("end_point") else None)
    after, g = p.geo_one(r["id"])
    print("変更後:")
    if after:
        _show_road(after)
    if g and g.get("points"):
        labels = [fix["start_label"]] + list(fix["via_labels"]) + [fix["end_label"]]
        print("      地点名の解決結果（地図で確かめるとき用）:")
        for i, pt in enumerate(g["points"]):
            name = labels[i] if i < len(labels) else "?"
            print(f"        {name}: https://www.google.com/maps?q={pt[1]:.5f},{pt[0]:.5f}")
        print("      ※ 経由地は始点・終点から離れすぎていると自動で外れるため、並びがずれることがある")
    print("\n反映するには export してから、出力された SQL を Supabase に適用してください")
    return 0


def main():
    ap = argparse.ArgumentParser(description="絶景道シード自動収集")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="全段階を実行"); r.add_argument("--until-empty", action="store_true", help="処理対象が無くなるか API の枠に当たるまで繰り返す")
    d = sub.add_parser("discover", help="検索で動画を集める")
    d.add_argument("--keywords", nargs="*")
    d.add_argument("--pages", type=int)
    f = sub.add_parser("fetch", help="概要欄・コメントを取得"); f.add_argument("--limit", type=int)
    e = sub.add_parser("extract", help="Gemini で道を抽出"); e.add_argument("--limit", type=int); e.add_argument("--video-analyses", type=int)
    g = sub.add_parser("georeference", help="地図 API で形状を付ける"); g.add_argument("--limit", type=int, default=200)
    rp = sub.add_parser("repair", help="座標にできなかった道を Gemini の一般知識で言い直して再試行"); rp.add_argument("--limit", type=int, default=100)
    sub.add_parser("dedupe", help="重複統合")
    sub.add_parser("recheck", help="概算距離と合わない形状を要確認に戻す（後から距離が分かった道の見直し）")
    sp = sub.add_parser("spots", help="展望台・飲食店・道の駅などを道の近くに位置付ける"); sp.add_argument("--limit", type=int)
    sub.add_parser("retry-spots", help="全ての道のスポットを位置付けし直す")
    rs = sub.add_parser("respot", help="取得済みの動画の文章から立ち寄りスポットを取り直す（Gemini・軽い問い合わせ）"); rs.add_argument("--limit", type=int)
    sub.add_parser("retry-respot", help="全ての動画をスポット取り直しの対象に戻す")
    wk = sub.add_parser("wiki", help="Wikipedia の沿線記事から名所スポットを集める"); wk.add_argument("--limit", type=int)
    sub.add_parser("retry-wiki", help="全ての道を沿線の名所の対象に戻す")
    ph = sub.add_parser("photos", help="スポットの代表写真を Wikimedia Commons から取る"); ph.add_argument("--limit", type=int)
    sub.add_parser("retry-photos", help="写真が無いスポットをもう一度探す")
    pt = sub.add_parser("photo-test", help="1 地点で写真探索を試す（例: photo-test 宮ヶ瀬湖 35.5236 139.2461）")
    pt.add_argument("name"); pt.add_argument("lat", type=float); pt.add_argument("lng", type=float)
    x = sub.add_parser("export", help="SQL / GeoJSON / レポートを出力"); x.add_argument("--out", default="out"); x.add_argument("--min-confidence", type=float, default=0.5); x.add_argument("--min-scenery", type=float, default=2.5)
    sub.add_parser("stats")
    i = sub.add_parser("import-json", help="tools/youtube の取得結果を取り込む"); i.add_argument("path")
    sub.add_parser("models", help="使える Gemini モデル")
    sub.add_parser("selftest")
    sub.add_parser("check", help="4 つのキーを検証")
    sub.add_parser("retry-failed", help="失敗した動画を再度抽出対象に戻す")
    rg = sub.add_parser("retry-geo", help="形状が失敗・要確認の道をやり直す"); rg.add_argument("--all", action="store_true", help="OK の道も含めて全てやり直す")
    rg.add_argument("--reason", help="失敗理由にこの文字を含む道だけに絞る（例: 近すぎ）")
    sub.add_parser("reset-roads", help="抽出結果を全て消して抽出からやり直す（動画の取得結果は残る）")
    co = sub.add_parser("contributors", help="道の元になった動画のチャンネルを、貢献の多い順に並べる")
    co.add_argument("--limit", type=int, default=100)
    co.add_argument("--csv", help="CSV に書き出す先（省略すると画面に出すだけ）")
    co.add_argument("--with-stats", action="store_true",
                    help="チャンネルの登録者数・総再生数も取る（YouTube API を 50 件あたり 1 ユニット使う）")
    fr = sub.add_parser("fix-road", help="実走の知見で道の始点・終点を手で直し、その 1 本だけ形状を取り直す")
    fr.add_argument("query", nargs="?", default="", help="道の名前の一部（例: パノラマ台）。--id を使うときは省略できる")
    fr.add_argument("--start", help="始点の目印に差し替える")
    fr.add_argument("--end", help="終点の目印に差し替える")
    fr.add_argument("--via", help="経由地をカンマ区切りで差し替える（空文字で全て外す）")
    fr.add_argument("--km", type=float, help="想定の距離（km）。経路がこれと大きく食い違うと要確認になる")
    fr.add_argument("--pref", help="都道府県を差し替える")
    fr.add_argument("--start-at", help="始点の座標を直接留める（例: 35.4206,138.8713。Google マップの地点長押しでコピーできる。解除は none）")
    fr.add_argument("--end-at", help="終点の座標を直接留める（同上）")
    fr.add_argument("--id", type=int, help="同名が複数あるときに id で選ぶ")
    wt = sub.add_parser("watch", help="監視中のチャンネルの新着動画だけを取り込む（毎日用。取得待ちの山には手を付けない）")
    wt.add_argument("--channels", default="20261210_watch_channels.tsv")
    wt.add_argument("--days", type=int, default=3, help="何日前までの投稿を新着とみなすか")
    wt.add_argument("--dry-run", action="store_true", help="新着の確認だけ行い、取り込まない（費用なし）")
    rd = sub.add_parser("redraw", help="始点・終点が県の中心点に飛んだ道を引き直す（--apply が無ければ対象を並べるだけ）")
    rd.add_argument("--apply", action="store_true"); rd.add_argument("--limit", type=int)
    args = ap.parse_args()

    if args.cmd == "selftest":
        return cmd_selftest()
    cfg = Config()
    if args.cmd == "check":
        return sys.exit(0 if cmd_check(cfg) else 1)
    p = Pipeline(cfg)
    if args.cmd == "watch":
        from seedpipeline.watch import run_watch
        return sys.exit(run_watch(p, args.channels, args.days, args.dry_run))
    if args.cmd == "run":
        p.run(until_empty=args.until_empty); cmd_export(p, "out", 0.5)
    elif args.cmd == "discover":
        log(f"新規 {p.discover(args.keywords, args.pages)} 本")
    elif args.cmd == "fetch":
        log(f"取得 {p.fetch(args.limit)} 本")
    elif args.cmd == "extract":
        log(f"抽出 {p.extract(args.limit, args.video_analyses)} 本の道")
    elif args.cmd == "georeference":
        log(f"形状 OK {p.georeference(args.limit)} 本")
    elif args.cmd == "repair":
        n = p.repair(args.limit); log(f"修復候補 {n} 本 → 形状 OK {p.georeference() if n else 0} 本")
    elif args.cmd == "dedupe":
        log(f"統合 {p.dedupe()} 組")
    elif args.cmd == "recheck":
        print(f"{p.recheck()} 本を要確認に戻しました")
    elif args.cmd == "spots":
        print(f"スポット {p.spots(args.limit)} 件")
    elif args.cmd == "photos":
        print(f"写真 {p.photos(args.limit)} 件")
    elif args.cmd == "photo-test":
        from seedpipeline.photos import find_commons_photo, find_wikipedia_image
        try:
            print("Commons:", find_commons_photo(args.lat, args.lng, args.name, radius_m=3000, near_m=1000))
        except Exception as e:
            print("Commons NG:", repr(e))
        try:
            print("Wikipedia:", find_wikipedia_image(args.name, args.lat, args.lng))
        except Exception as e:
            print("Wikipedia NG:", repr(e))
    elif args.cmd == "retry-photos":
        print(f"{p.retry_photos()} 件のスポットを対象に戻しました")
    elif args.cmd == "respot":
        print(f"スポット候補 {p.respot(args.limit)} 件")
    elif args.cmd == "retry-respot":
        print(f"{p.retry_respot()} 本の動画を対象に戻しました")
    elif args.cmd == "wiki":
        print(f"沿線の名所 {p.wiki(args.limit)} 件")
    elif args.cmd == "retry-wiki":
        print(f"{p.retry_wiki()} 本の道を対象に戻しました")
    elif args.cmd == "retry-spots":
        print(f"{p.retry_spots()} 本の道を対象に戻しました")
    elif args.cmd == "export":
        cmd_export(p, args.out, args.min_confidence, args.min_scenery)
    elif args.cmd == "stats":
        for k, v in sorted(p.store.stats().items()):
            print(f"{k}: {v}")
        print("quota:", p.store.quota())
    elif args.cmd == "retry-geo":
        log(f"{p.retry_geo(args.all, args.reason)} 本の形状をやり直し対象にしました")
    elif args.cmd == "contributors":
        return cmd_contributors(p, args)
    elif args.cmd == "fix-road":
        return cmd_fix_road(p, args)
    elif args.cmd == "redraw":
        return sys.exit(cmd_redraw(p, args))
    elif args.cmd == "reset-roads":
        log(f"{p.reset_roads()} 本の道を消し、動画を抽出前に戻しました")
    elif args.cmd == "retry-failed":
        log(f"{p.retry_failed()} 本を抽出対象に戻しました")
    elif args.cmd == "import-json":
        log(f"取り込み {cmd_import_json(p, args.path)} 本")
    elif args.cmd == "models":
        cfg.require("gemini_api_key")
        print("\n".join(p.llm.list_models()))


if __name__ == "__main__":
    main()
