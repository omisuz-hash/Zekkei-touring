"""各段階の実行。run で全段階を順に回す"""
import json
import time
import traceback
from .config import Config
from .store import Store
from .youtube import YouTube, QuotaExceeded, parse_chapters, looks_like_touring
from .gemini import Gemini
from .geo import make_geo, build_geometry, GeoError, CachedGeo
from .merge import road_key, analyze
from .http import HTTPError


def log(msg: str):
    print(time.strftime("%H:%M:%S"), msg, flush=True)


class Pipeline:
    def out_of_time(self, stage: str = "") -> bool:
        """制限時間を超えたか。超えていれば一度だけ知らせる（残りは翌日の実行で続きから処理される）"""
        if self.deadline is None or time.monotonic() < self.deadline:
            return False
        if not self._told_timeout:
            self._told_timeout = True
            log(f"制限時間（{self.cfg.time_budget_min} 分）に達したため、ここで切り上げます。残りは次回の実行で続きから処理されます。")
        return True

    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.store = Store(cfg.db_path)
        quota = self.store.quota()
        self.yt = YouTube(cfg.youtube_api_key, cfg.youtube_daily_budget, quota["youtube_units"]) if cfg.youtube_api_key else None
        self.llm = Gemini(cfg.gemini_api_key, cfg.gemini_model) if cfg.gemini_api_key else None
        self._geo = None
        self._told_timeout = False
        self.deadline = time.monotonic() + self.cfg.time_budget_min * 60 if self.cfg.time_budget_min > 0 else None


    @property
    def geo(self):
        if self._geo is None:
            self._geo = CachedGeo(make_geo(self.cfg.geo_provider, self.cfg.google_geocoding_api_key, self.cfg.google_routes_api_key), self.store)
        return self._geo

    def _spend_yt(self):
        # YouTube クライアントの累計を SQLite に同期
        q = self.store.quota()
        delta = self.yt.used - q["youtube_units"]
        if delta > 0:
            self.store.add_quota(youtube_units=delta)

    # 1. 発見 ------------------------------------------------------------
    def discover(self, keywords: list[str] | None = None, pages: int | None = None) -> int:
        self.cfg.require("youtube_api_key")
        kws = keywords or self.cfg.search_keywords
        pages = pages or self.cfg.search_pages_per_keyword
        found = 0
        try:
            for kw in kws:
                token = None
                for page in range(1, pages + 1):
                    if self.store.search_done(kw, page):
                        continue
                    items, token = self.yt.search(kw, token)
                    n = self.store.add_discovered(items, f"search:{kw}")
                    self.store.mark_search(kw, page)
                    self._spend_yt()
                    found += n
                    log(f"検索「{kw}」p{page}: {len(items)} 件（新規 {n}）")
                    if not token:
                        break
            # 当たりの多いチャンネルは投稿一覧を直接たどる（検索の 1/100 のコスト）
            for ch in self.store.channels_to_crawl(limit=self.cfg.channels_per_run):
                pl = self.yt.channel_uploads_playlist(ch["id"])
                if pl:
                    ids = self.yt.playlist_video_ids(pl, 200)
                    n = self.store.add_discovered([{"id": i, "channel_id": ch["id"], "channel": ch["title"]} for i in ids], f"channel:{ch['title']}")
                    found += n
                    log(f"チャンネル「{ch['title']}」: {len(ids)} 本（新規 {n}）")
                self.store.mark_channel_crawled(ch["id"])
                self._spend_yt()
            # 取得済みのチャンネルは、間隔をあけて最新の投稿だけ見直す（新着の拾い直し）
            rechecked = fresh = 0
            for ch in self.store.channels_to_recheck(self.cfg.channel_recheck_days, self.cfg.channel_rechecks_per_run):
                pl = self.yt.channel_uploads_playlist(ch["id"])
                if pl:
                    ids = self.yt.playlist_video_ids(pl, 50)
                    fresh += self.store.add_discovered([{"id": i, "channel_id": ch["id"], "channel": ch["title"]} for i in ids], f"channel:{ch['title']}")
                self.store.mark_channel_crawled(ch["id"])
                self._spend_yt()
                rechecked += 1
            if rechecked:
                found += fresh
                log(f"チャンネルの新着確認: {rechecked} チャンネル（新規 {fresh} 本）")
        except QuotaExceeded as e:
            log(f"停止: {e}")
        return found

    # 2. 取得 ------------------------------------------------------------
    def fetch(self, limit: int | None = None, source_like: str | None = None) -> int:
        self.cfg.require("youtube_api_key")
        limit = limit or self.cfg.max_videos_per_run
        pending = self.store.videos_by_status("discovered", limit, source_like)
        done = 0
        try:
            for i in range(0, len(pending), 50):
                batch = pending[i:i + 50]
                details = {v["id"]: v for v in self.yt.videos([v["id"] for v in batch])}
                for v in batch:
                    d = details.get(v["id"])
                    if not d:
                        self.store.set_status(v["id"], "skipped", "取得不可")
                        continue
                    if not (self.cfg.min_duration_s <= d["duration_s"] <= self.cfg.max_duration_s):
                        self.store.save_video(d, "skipped", "長さが対象外")
                        continue
                    if not looks_like_touring(d):
                        self.store.save_video(d, "skipped", "ツーリング動画でない（タイトル判定）")
                        continue
                    d["chapters"] = parse_chapters(d["description"])
                    d["comments"] = self.yt.comments(d["id"], 60) if d["comment_count"] else []
                    self.store.save_video(d, "fetched")
                    done += 1
                self._spend_yt()
                log(f"取得 {done} 本 / 使用ユニット {self.yt.used}")
        except QuotaExceeded as e:
            log(f"停止: {e}")
        return done

    # 3. 抽出 ------------------------------------------------------------
    MAX_EXTRACT_FAILURE_STREAK = 5

    def extract(self, limit: int | None = None, video_analyses: int | None = None, source_like: str | None = None) -> int:
        self.cfg.require("gemini_api_key")
        limit = limit or self.cfg.max_videos_per_run
        max_va = self.cfg.max_video_analyses_per_run if video_analyses is None else video_analyses
        used_va = self.store.quota()["video_analyses"]
        n_roads = 0
        self.rate_limited = False
        # Gemini 側の障害（キーの失効・請求設定など）が続いているあいだは、同じ実行の中で繰り返し試さない
        if getattr(self, "extract_blocked", False):
            return 0
        # 過去の障害でまとめて失敗になった動画は、動画側の問題ではないので抽出対象に戻す
        restored = self.store.restore_mass_failures()
        if restored:
            log(f"過去の障害で失敗になっていた {restored} 本を抽出対象に戻しました")
        streak: list[str] = []  # 連続して失敗した動画
        for v in self.store.videos_by_status("fetched", limit, source_like):
            if self.out_of_time(): break
            v["chapters"] = json.loads(v["chapters"] or "[]")
            v["tags"] = json.loads(v["tags"] or "[]")
            comments = json.loads(v["comments"] or "[]")
            try:
                res = self.llm.extract_from_text(v, comments)
                self.store.add_quota(gemini_calls=1)
                roads = [r for r in res.get("roads", []) if r.get("name") and r.get("start_label") and r.get("end_label")]
                status = "extracted"
                # 概要欄が薄く道が取れなかったツーリング動画は、映像を見て補う
                if res.get("is_touring_ride", True) and not roads and used_va < max_va and len(v.get("description") or "") < 800:
                    log(f"  映像解析: {v['title'][:40]}")
                    res = self.llm.extract_from_video(f"https://www.youtube.com/watch?v={v['id']}", v)
                    used_va += 1
                    self.store.add_quota(gemini_calls=1, video_analyses=1)
                    roads = [r for r in res.get("roads", []) if r.get("name") and r.get("start_label") and r.get("end_label")]
                    status = "video_analyzed"
                if not res.get("is_touring_ride", True) and not roads:
                    self.store.set_status(v["id"], "skipped", "ツーリング動画でない（LLM 判定）", res)
                    self.store.bump_channel(v["channel_id"], v["channel"], False)
                    continue
                for r in roads:
                    r.setdefault("prefecture", (res.get("prefectures") or [""])[0])
                    try:
                        self.store.upsert_road(road_key(r), r, v["id"])
                        n_roads += 1
                    except Exception as e:  # 1 本の道の不良データで全体を止めない
                        log(f"  道の保存に失敗（スキップ）: {str(r.get('name'))[:30]} - {e}")
                self.store.set_status(v["id"], status, f"{len(roads)} roads", res)
                self.store.bump_channel(v["channel_id"], v["channel"], bool(roads))
                log(f"抽出 {v['title'][:40]} → {len(roads)} 本")
                streak = []
            except HTTPError as e:
                if e.status == 429:
                    log("Gemini の利用枠に達したため抽出を中断します")
                    self.rate_limited = True
                    break
                if e.status == 404 and "model" in e.body.lower():
                    log(f"Gemini のモデル {self.cfg.gemini_model} が使えません。GEMINI_MODEL で別のモデルを指定してください: {e.body[:200]}")
                    break
                self.store.set_status(v["id"], "failed", str(e)[:200])
                log(f"失敗 {v['id']}: {e}")
                streak.append(v["id"])
                if len(streak) >= self.MAX_EXTRACT_FAILURE_STREAK:
                    # 動画ごとの問題ではなく Gemini 側の障害。残りを失敗にせず、次回の実行でやり直す
                    for vid in streak:
                        self.store.set_status(vid, "fetched")
                    self.extract_blocked = True
                    log(f"!! Gemini の呼び出しが {len(streak)} 本続けて失敗したため抽出を中断します（API キーの失効や請求設定を確認してください）: {str(e)[:200]}")
                    break
        return n_roads

    # 4. 形状づけ ---------------------------------------------------------
    def georeference(self, limit: int | None = None) -> int:
        ok = 0
        for r in self.store.roads_pending_geo(limit or self.cfg.max_geo_per_run):
            if self.out_of_time(): break
            r["via_labels"] = json.loads(r["via_labels"] or "[]")
            try:
                g = build_geometry(self.geo, r)
                self.store.save_geo(r["id"], g["coords"], g["length_m"], g["curviness"], None, g.get("suspect"))
                if g.get("suspect"):
                    log(f"形状 要確認: {r['name']} {g['length_m'] / 1000:.1f} km ({g['suspect']})")
                else:
                    ok += 1
                    log(f"形状 OK: {r['name']} {g['length_m'] / 1000:.1f} km")
            except (GeoError, HTTPError) as e:
                self.store.save_geo(r["id"], None, None, None, str(e)[:200])
                log(f"形状 NG: {r['name']} ({e})")
            self.store.add_quota(geo_calls=getattr(self.geo, "calls", 0))
            self.geo.calls = 0
        return ok

    def geo_one(self, road_id: int) -> tuple[dict | None, dict | None]:
        """1 本だけ形状を取り直す（人手で始点・終点を直した直後に使う）。
        戻り値は（直後の道, 形状の中身）。形状の中身には地点名の解決結果が入る"""
        r = self.store.road(road_id)
        if not r:
            return None, None
        r["via_labels"] = json.loads(r["via_labels"] or "[]")
        g = None
        try:
            g = build_geometry(self.geo, r)
            self.store.save_geo(r["id"], g["coords"], g["length_m"], g["curviness"], None, g.get("suspect"))
            if g.get("suspect"):
                log(f"形状 要確認: {r['name']} {g['length_m'] / 1000:.1f} km ({g['suspect']})")
            else:
                log(f"形状 OK: {r['name']} {g['length_m'] / 1000:.1f} km")
        except (GeoError, HTTPError) as e:
            self.store.save_geo(r["id"], None, None, None, str(e)[:200])
            log(f"形状 NG: {r['name']} ({e})")
        self.store.add_quota(geo_calls=getattr(self.geo, "calls", 0))
        self.geo.calls = 0
        return self.store.road(road_id), g

    # 4a'. 見直し: 後から分かった概算距離と形状が合わない道を、修復の対象に戻す ----------
    def recheck(self) -> int:
        changed = self.store.recheck_geometry()
        for name, km, approx in changed[:20]:
            log(f"見直し: {name} 経路 {km:.0f} km / 想定 {approx:.0f} km → 要確認に戻します")
        if len(changed) > 20:
            log(f"  ほか {len(changed) - 20} 本")
        return len(changed)

    # 4b'. スポット取り直し: 取得済みの文章から、立ち寄った店・展望台だけを聞き直す（軽い問い合わせ） ----------
    def respot(self, limit: int | None = None) -> int:
        if not self.llm:
            return 0
        n = 0
        self.rate_limited = False
        for v in self.store.videos_for_respot(limit or self.cfg.max_respot_per_run):
            if self.out_of_time(): break
            roads = self.store.roads_for_video(v["id"])[:5]
            if not roads:
                self.store.mark_video_spots_done(v["id"])
                continue
            v["chapters"] = json.loads(v["chapters"] or "[]")
            comments = json.loads(v["comments"] or "[]")
            try:
                spots = self.llm.extract_spots(v, comments, [r["name"] for r in roads])
                self.store.add_quota(gemini_calls=1)
            except HTTPError as e:
                if e.status == 429:
                    log("Gemini の利用枠に達したためスポット取り直しを中断します")
                    self.rate_limited = True
                    break
                log(f"スポット取り直し NG {v['id']}: {e}")
                self.store.mark_video_spots_done(v["id"])
                continue
            # どの道の途中かは、後の「スポット」段階で道からの距離（3 km 以内）で決まる。ここでは動画の道すべてに候補として付ける
            for r in roads:
                self.store.add_video_spots(r["id"], spots, v["id"])
            self.store.mark_video_spots_done(v["id"])
            n += len(spots)
            if spots:
                log(f"スポット候補 {v['title'][:30]} → " + "、".join(s['name'] for s in spots[:6]))
        return n

    def retry_respot(self) -> int:
        return self.store.reset_respot()

    # 4c'. 沿線の名所: Wikipedia の座標付き記事（峠・湖・滝・展望台・道の駅・神社仏閣）を道の近くから集める ----------
    def wiki(self, limit: int | None = None) -> int:
        from .wiki import spots_along
        n = 0
        for r in self.store.roads_pending_wiki(limit or self.cfg.max_wiki_per_run):
            if self.out_of_time(): break
            try:
                sps = spots_along(r)
            except HTTPError as e:
                if e.status == 429:
                    log("Wikipedia の呼び出し制限に達したため沿線の名所を中断します（次回に続きから再開）")
                    break
                log(f"沿線 NG: {r['name']} ({e})")
                sps = []
            except Exception as e:
                log(f"沿線 NG: {r['name']} ({e})")
                sps = []
            added = self.store.add_wiki_spots(r["id"], sps)
            n += added
            if sps:
                log(f"沿線 {r['name']}: " + "、".join(f"{s['name']}({s['kind']}{'・写真' if s.get('photo_url') else ''})" for s in sps))
        return n

    def retry_wiki(self) -> int:
        return self.store.reset_wiki()

    # 4c. スポット: 展望台・飲食店・道の駅などを道の近くに位置付ける ----------
    def spots(self, limit: int | None = None) -> int:
        from .spots import build_spots
        n = 0
        for r in self.store.roads_pending_spots(limit or self.cfg.max_spots_per_run):
            if self.out_of_time(): break
            try:
                sps = build_spots(self.geo, r)
            except Exception as e:  # 1 本の失敗で止めない
                log(f"スポット NG: {r['name']} ({e})")
                sps = []
            self.store.save_spots(r["id"], sps)
            n += len(sps)
            if sps:
                log(f"スポット {r['name']}: " + "、".join(f"{s['name']}({s['kind']})" for s in sps))
            self.store.add_quota(geo_calls=getattr(self.geo, "calls", 0))
            self.geo.calls = 0
        return n

    def retry_spots(self) -> int:
        return self.store.reset_spots()

    # 4d. 写真: スポットの代表写真を Wikimedia Commons から。無ければ紹介動画のサムネイル ----------
    def photos(self, limit: int | None = None) -> int:
        from .photos import find_commons_photo, find_wikipedia_image
        n = 0
        tally = {"commons": 0, "wikipedia": 0, "youtube": 0, "none": 0, "error": 0}
        first_error = None
        for sp in self.store.spots_pending_photo(limit or self.cfg.max_photos_per_run):
            if self.out_of_time(): break
            url = credit = source = None
            # 1) Commons: 地点の周辺の写真。展望台・峠・温泉は広めに、飲食店は店の近くだけ
            wide = sp["kind"] in ("viewpoint", "pass", "onsen", "rest")
            try:
                hit = find_commons_photo(sp["lat"], sp["lng"], sp["name"], radius_m=3000 if wide else 1500, near_m=1000 if wide else 400)
                if hit:
                    url, credit, source = hit["url"], hit["credit"], "commons"
            except HTTPError as e:
                if e.status == 429:
                    log("Wikimedia の呼び出し制限に達したため写真を中断します（次回に続きから再開）")
                    break
                tally["error"] += 1; first_error = first_error or str(e)
                log(f"写真 NG: {sp['name']} ({e})")
            except Exception as e:
                tally["error"] += 1; first_error = first_error or repr(e)
                log(f"写真 NG: {sp['name']} ({e})")
            # 2) 日本語 Wikipedia の記事画像（峠・展望台・道の駅は記事があることが多い）
            if not url:
                try:
                    hit = find_wikipedia_image(sp["name"], sp["lat"], sp["lng"])
                    if hit:
                        url, credit, source = hit["url"], hit["credit"], "wikipedia"
                except Exception as e:
                    log(f"写真 NG(wp): {sp['name']} ({e})")
            # 3) スポットを紹介した動画、無ければ道の代表動画のサムネイル
            if not url:
                vid = sp.get("video_id") or ((self.store.road_videos(sp["road_id"]) or [{}])[0].get("video_id"))
                if vid:
                    url, credit, source = f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg", "YouTube", "youtube"
            self.store.save_photo(sp["road_id"], sp["name"], url, credit, source)
            tally[source or "none"] = tally.get(source or "none", 0) + 1
            done = sum(tally.values())
            if done % 50 == 0:
                log(f"  … {done} 件（Commons {tally['commons']} / Wikipedia {tally['wikipedia']} / 動画 {tally['youtube']} / エラー {tally['error']}）")
            if url:
                n += 1
                log(f"写真 {sp['name']} ← {source}")
        log(f"写真の集計: Commons {tally['commons']} / Wikipedia {tally['wikipedia']} / 動画 {tally['youtube']} / 無し {tally['none']} / エラー {tally['error']}"
            + (f"（最初のエラー: {first_error[:200]}）" if first_error else ""))
        return n

    def retry_photos(self) -> int:
        return self.store.reset_photos()

    # 4b. 修復: 座標にできなかった道を、Gemini の一般知識で言い直して再試行 ----------
    def repair(self, limit: int = 100) -> int:
        if not self.llm:
            return 0
        n = 0
        for r in self.store.roads_to_repair(limit):
            if self.out_of_time(): break
            try:
                fix = self.llm.refine_road(r["name"], r["prefecture"] or "", r["road_number"] or "",
                                           r["start_label"], r["end_label"], r["geo_error"] or "")
                self.store.add_quota(gemini_calls=1)
            except HTTPError as e:
                if e.status == 429:
                    log("Gemini の利用枠に達したため修復を中断します")
                    break
                self.store.mark_repair_attempted(r["id"])
                continue
            if not fix.get("known") or not fix.get("start_label") or not fix.get("end_label"):
                self.store.mark_repair_attempted(r["id"])
                continue
            self.store.apply_repair(r["id"], fix)
            n += 1
            log(f"修復候補: {r['name']} → {fix['start_label']}（{fix.get('start_municipality','')}）〜 {fix['end_label']}（{fix.get('end_municipality','')}）")
        return n

    # 5. 統合 ------------------------------------------------------------
    def dedupe(self) -> int:
        # 要確認の道も対象にする。形は信頼しないので、その形状を採用することはしない
        roads = [r for r in self.store.roads(statuses=("ok", "suspect")) if r["geom"]]
        for r in roads:
            r["_coords"] = [tuple(c) for c in json.loads(r["geom"])]
        pairs, conflicts = analyze(roads)
        seen = set()
        n = 0
        for keep, drop, ratio, take_drop_geom in pairs:
            if drop in seen or keep in seen:
                continue
            self.store.merge_roads(keep, drop, take_drop_geom)
            seen.add(drop)
            n += 1
            log(f"統合: {drop} → {keep}（重なり {ratio:.0%}{'・長い方の形状を採用' if take_drop_geom else ''}）")
        # 統合で消えた道は確認対象から外す
        alive = {r["name"] for r in self.store.roads()}
        conflicts = [c for c in conflicts if c[0] in alive and c[1] in alive]
        self.store.save_name_conflicts(conflicts)
        for a, b, r in conflicts[:20]:
            log(f"確認: 同名だが形が違う「{a}」と「{b}」（重なり {r:.0%}）")
        if len(conflicts) > 20:
            log(f"  ほか {len(conflicts) - 20} 組")
        return n

    def retry_geo(self, include_ok: bool = False, reason_like: str | None = None) -> int:
        return self.store.reset_geo(("failed", "suspect", "ok") if include_ok else ("failed", "suspect"), reason_like)

    def reset_roads(self) -> int:
        return self.store.reset_roads()

    def retry_failed(self) -> int:
        cur = self.store.db.execute("update videos set status='fetched', reason=null where status='failed'")
        self.store.db.commit()
        return cur.rowcount

    def _stage(self, title, fn):
        log(f"== {title} ==")
        try:
            return fn() or 0
        except SystemExit as e:
            log(f"{title} をスキップ: {e}")
        except Exception:
            log(f"{title} で予期しないエラー。次の段階に進みます。\n{traceback.format_exc()}")
        return 0

    def run(self, until_empty: bool = False, max_rounds: int = 40):
        """各段階を順に実行。until_empty なら、処理するものが無くなるか API の枠に当たるまで繰り返す"""
        self._stage("発見", self.discover)
        for i in range(max_rounds if until_empty else 1):
            fetched = self._stage("取得", self.fetch)
            extracted = self._stage("抽出", self.extract)
            self._stage("見直し", self.recheck)
            geo = self._stage("形状", self.georeference)
            if self._stage("修復", self.repair):
                geo += self._stage("形状（修復後）", self.georeference)
            if not until_empty:
                break
            pending = self.store.stats()
            remaining = pending.get("videos_discovered", 0) + pending.get("videos_fetched", 0) + pending.get("roads_pending", 0)
            log(f"-- round {i + 1}: 取得 {fetched} / 抽出 {extracted} 本の道 / 形状 {geo} / 残り {remaining}")
            if getattr(self, "rate_limited", False):
                log("Gemini の利用枠待ち: 5 分後に再開します")
                time.sleep(300)
                continue
            if remaining == 0 or (fetched == 0 and extracted == 0 and geo == 0):
                break
        self._stage("統合", self.dedupe)
        self._stage("スポット取り直し", self.respot)
        self._stage("スポット", self.spots)
        self._stage("沿線の名所", self.wiki)
        self._stage("写真", self.photos)
        log("== 集計 ==")
        for k, v in sorted(self.store.stats().items()):
            log(f"  {k}: {v}")
