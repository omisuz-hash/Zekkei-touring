"""監視中のチャンネルの新着動画だけを、その日のうちに取り込む。

週一の収集は検索から広く拾うが、貢献の多い投稿者の新着は毎日見る。
YouTube のチャンネル RSS を読むので、検知には API の枠を使わない。
取り込むのはその日の新着だけで、取得待ちの山（数百本）には手を付けない。

結果は out/daily/ に JSON で残す。紹介投稿の下書きを作る段階が、これを読む。
"""
import json
import os
import re
import time
import urllib.request
from datetime import datetime, timedelta, timezone

from .pipeline import Pipeline, log

RSS = "https://www.youtube.com/feeds/videos.xml?channel_id={}"
UA = {"User-Agent": "zekkeido-feed/1.0"}
SOURCE = "watch:new_uploads"
SOURCE_LIKE = "watch:%"
NOTHING_NEW = 10   # 新着が無かったときの終了コード（呼び出し側が書き出しと流し込みを省くため）

# 冬に紹介しにくい道の見分け。紹介投稿の候補から外すために使う（道そのものは収録する）
WINTER_NG = re.compile(r"冬季閉鎖|冬期閉鎖|冬季通行止|冬期通行止|通行止め?\s*\(?冬|積雪|路面凍結|スノー")
SNOW_PREF = {"北海道", "青森県", "秋田県", "岩手県", "山形県", "新潟県"}
# 「スカイライン」という名前だけでは判定しない（鷲羽山スカイラインのように海沿いの低い道もある）
HIGH_ALT = re.compile(r"標高\s*1[,，]?[5-9]\d{2}|標高\s*2[,，]?\d{3}|渋峠|乗鞍|志賀")
WINTER_MONTHS = (12, 1, 2, 3)


def winter_risky(name, pref, cautions, season, summary) -> str:
    """冬に走りにくい理由。問題なければ空文字"""
    blob = " ".join(x or "" for x in (cautions, season, summary))
    if WINTER_NG.search(blob):
        return "冬季閉鎖・凍結の記載"
    if pref in SNOW_PREF:
        return f"{pref}（積雪期）"
    if HIGH_ALT.search(" ".join(x or "" for x in (name, summary))):
        return "高標高の可能性"
    return ""


def load_channels(path: str) -> list[dict]:
    chans = []
    with open(path, encoding="utf-8") as f:
        for ln in f:
            if ln.startswith("#") or not ln.strip():
                continue
            p = ln.rstrip("\n").split("\t")
            if p[0].startswith("UC"):
                chans.append({"id": p[0], "name": p[1] if len(p) > 1 else "", "subs": p[2] if len(p) > 2 else "",
                              "x": p[3] if len(p) > 3 else "", "dm": p[4] if len(p) > 4 else ""})
    return chans


def _unescape(s: str) -> str:
    for a, b in (("&amp;", "&"), ("&lt;", "<"), ("&gt;", ">"), ("&quot;", '"'), ("&#39;", "'")):
        s = s.replace(a, b)
    return s


def feed(cid: str, timeout: int = 25) -> list[dict]:
    """チャンネルの最新 15 本。取れなかったチャンネルは空で返し、全体は止めない"""
    try:
        x = urllib.request.urlopen(urllib.request.Request(RSS.format(cid), headers=UA),
                                   timeout=timeout).read().decode("utf-8", "ignore")
    except Exception as e:
        log(f"  RSS を取得できず {cid}: {str(e)[:60]}")
        return []
    out = []
    for e in re.findall(r"<entry>(.*?)</entry>", x, re.S):
        def g(tag):
            m = re.search(rf"<{tag}>(.*?)</{tag}>", e, re.S)
            return m.group(1).strip() if m else ""
        if g("yt:videoId"):
            out.append({"id": g("yt:videoId"), "title": _unescape(g("title")), "published": g("published")})
    return out


def new_uploads(store, chans: list[dict], days: int, fetch_feed=feed) -> list[dict]:
    """直近 days 日の新着と、手元での扱い（未取込 / 取得待ち / 取り込み済み）"""
    since = datetime.now(timezone.utc) - timedelta(days=days)
    rows = []
    for c in chans:
        for v in fetch_feed(c["id"]):
            try:
                pub = datetime.fromisoformat(v["published"].replace("Z", "+00:00"))
            except ValueError:
                continue
            if pub < since:
                continue
            row = store.video(v["id"])
            rows.append({"id": v["id"], "title": v["title"], "published": v["published"],
                         "channel": c["name"], "channel_id": c["id"], "x": c["x"], "dm": c["dm"], "subs": c["subs"],
                         "status": row["status"] if row else None})
        time.sleep(0.2)
    rows.sort(key=lambda r: r["published"], reverse=True)
    return rows


def _road_brief(r: dict, started: str, month: int) -> dict:
    risky = winter_risky(r.get("name"), r.get("prefecture"), r.get("cautions"), r.get("season"), r.get("summary"))
    return {"id": r["id"], "key": r["key"], "name": r["name"], "prefecture": r.get("prefecture") or "",
            "start_label": r.get("start_label") or "", "end_label": r.get("end_label") or "",
            "length_km": round((r.get("length_m") or 0) / 1000, 1),
            "scenery": r.get("scenery_hint"), "winding": r.get("winding_hint"), "mentions": r.get("mentions") or 0,
            "summary": r.get("summary") or "", "cautions": r.get("cautions") or "", "season": r.get("season") or "",
            "geo_status": r.get("geo_status"), "confidence": r.get("confidence"),
            "is_new": (r.get("created_at") or "") >= started,
            "winter_risk": risky, "postable_now": r.get("geo_status") == "ok" and not (risky and month in WINTER_MONTHS)}


def run_watch(p: Pipeline, channels_path: str, days: int = 3, dry_run: bool = False,
              out_dir: str = "out/daily", fetch_feed=feed) -> int:
    chans = load_channels(channels_path)
    log(f"{len(chans)} チャンネルの新着を確認します（直近 {days} 日）")
    rows = new_uploads(p.store, chans, days, fetch_feed)
    todo = [r for r in rows if r["status"] in (None, "discovered", "fetched")]
    log(f"新着 {len(rows)} 本（うち未取込 {len(todo)} 本）")
    for r in todo:
        log(f"  未取込: {r['published'][:10]} {r['channel'][:18]} / {r['title'][:44]}")
    if dry_run:
        log("確認のみ（--dry-run）。取り込みは行っていません。")
        return 0
    if not todo:
        return NOTHING_NEW

    p.cfg.require("youtube_api_key", "gemini_api_key")
    started = p.store.db.execute("select datetime('now')").fetchone()[0]
    ids = [r["id"] for r in todo]
    p.store.add_discovered([{"id": r["id"], "title": r["title"], "channel": r["channel"], "channel_id": r["channel_id"],
                             "published_at": r["published"]} for r in todo], SOURCE)
    p.store.mark_source(ids, SOURCE)   # 以前に検索で見つかって取得待ちだった動画も、今日の分として扱う

    n = len(todo)
    p._stage("取得（新着のみ）", lambda: p.fetch(limit=n, source_like=SOURCE_LIKE))
    p._stage("抽出（新着のみ）", lambda: p.extract(limit=n, video_analyses=min(5, n), source_like=SOURCE_LIKE))
    p._stage("形状", lambda: p.georeference(limit=80))
    p._stage("統合", p.dedupe)
    p._stage("スポット", lambda: p.spots(limit=80))
    p._stage("沿線の名所", lambda: p.wiki(limit=40))
    p._stage("写真", lambda: p.photos(limit=400))

    month = datetime.now().month
    news = []
    for r in todo:
        v = p.store.video(r["id"]) or {}
        roads = [dict(x) for x in p.store.db.execute(
            "select rd.* from roads rd join road_videos rv on rv.road_id = rd.id where rv.video_id = ? order by rd.mentions desc", (r["id"],))]
        news.append({"video_id": r["id"], "url": f"https://www.youtube.com/watch?v={r['id']}", "title": r["title"],
                     "published": r["published"], "channel": r["channel"], "channel_id": r["channel_id"],
                     "x": r["x"], "dm": r["dm"], "subs": r["subs"],
                     "status": v.get("status"), "reason": v.get("reason"),
                     "roads": [_road_brief(x, started, month) for x in roads]})
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, datetime.now().strftime("%Y%m%d_%H%M") + "_news.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"started": started, "videos": news}, f, ensure_ascii=False, indent=1)

    n_roads = sum(len(v["roads"]) for v in news)
    n_new = sum(1 for v in news for x in v["roads"] if x["is_new"])
    n_post = sum(1 for v in news for x in v["roads"] if x["postable_now"] and v["x"])
    log("== 今日の新着 ==")
    for v in news:
        names = "、".join(f"{x['name']}{'（新規）' if x['is_new'] else ''}" for x in v["roads"]) or f"道なし（{v['status']}: {v['reason'] or ''}）"
        log(f"  {v['channel'][:18]} / {v['title'][:30]} → {names}")
    log(f"動画 {len(news)} 本 → 道 {n_roads} 本（新規 {n_new}・既存の更新 {n_roads - n_new}）。いま紹介できる道 {n_post} 本")
    log(f"記録 → {path}")
    return 0
