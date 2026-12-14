#!/usr/bin/env python3
"""スポット写真の審査: いま付いている写真が「景色の写真」かどうかを Gemini に見てもらう（標準ライブラリのみ）。

  cd ~/Zekkei-touring/tools/seedpipeline
  source ~/.zekkei_keys
  python3 20261211_photo_review.py                    # 言及の多い道から 200 枚を審査し、一覧を作る
  python3 20261211_photo_review.py --limit 50         # 枚数を変える
  python3 20261211_photo_review.py --order random     # 無作為に選ぶ
  python3 20261211_photo_review.py --report-only      # 審査済みの結果から一覧だけ作り直す（費用なし）
  python3 20261211_photo_review.py --redo             # 以前の基準で審査した写真を、いまの基準でやり直す

写真は「地点に近いもの」で選ばれており、被写体は見ていない（大門峠に影絵美術館の写真が付く、等）。
ここでは選び直しはせず、まず審査だけを行う。結果は photo_reviews 表に写真の URL ごとに残るので、
同じ写真を二度審査することはない。Supabase には何も書き込まない。

出力: 審査結果の一覧（HTML）と、使ったトークン数・全件に広げたときの見込み。

審査のあと、評価の低い写真の差し替え先を探す:

  python3 20261211_photo_review.py --find-swaps --limit 100   # 差し替え案を作り、前後を並べた一覧を出す
  python3 20261211_photo_review.py --apply-swaps              # 案を手元のデータベースに反映（元の写真は記録に残る）
  python3 20261211_photo_review.py --undo-swaps               # 反映を取り消し、元の写真に戻す

対象は「場所の写真に見えない（✕）」または「見栄えが 2 点以下」のスポット。周辺の別の写真と、名前で探した写真を
同じ基準で審査し、いまより良いものがあれば入れ替える。良い候補が無いときは、✕ で動画由来のスポットだけ
紹介動画のサムネイルに切り替え、それ以外はいまの写真を残す。
アプリへの反映は、--apply-swaps のあとにいつもの export と seed で行う。
"""
import argparse
import base64
import html
import json
import os
import re
import sqlite3
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from seedpipeline.geo import haversine_m  # noqa: E402
from seedpipeline.http import HTTPError, request  # noqa: E402
from seedpipeline.photos import BAD_WORDS, COMMONS, _pace, _strip_html, _tokens  # noqa: E402

API = "https://generativelanguage.googleapis.com/v1beta"
UA = "zekkei-touring-seedpipeline/1.0 (https://github.com/omisuz-hash/zekkei-touring)"
MAX_IMAGE_BYTES = 8 * 1024 * 1024
PACE_S = 1.0   # Wikimedia への配慮。1 枚ごとの間隔
RUBRIC = "v2"  # 採点基準の版。基準を変えたら上げる（古い版の結果は --redo でやり直せる）

SUBJECTS = ["landscape", "road", "water", "building", "shrine_temple", "interior",
            "food", "monument", "sign_map", "people", "vehicle", "other"]
SUBJECT_JA = {"landscape": "風景", "road": "道", "water": "海・湖・川・滝", "building": "建物",
              "shrine_temple": "神社・寺", "interior": "屋内", "food": "料理", "monument": "碑・像・物",
              "sign_map": "看板・地図・書類", "people": "人物", "vehicle": "乗り物", "other": "その他"}
ISSUES = ["none", "dark", "blurry", "low_res", "monochrome_or_old", "cluttered"]
ISSUE_JA = {"none": "", "dark": "暗い", "blurry": "ぼやけ", "low_res": "粗い",
            "monochrome_or_old": "白黒・古写真", "cluttered": "雑然"}

FITS = ["yes", "plausible", "no"]
FIT_MARK = {"yes": "◯", "plausible": "△", "no": "✕"}

SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "subject": {"type": "STRING", "enum": SUBJECTS, "description": "写真の主な被写体"},
        "scenic_score": {"type": "INTEGER", "description": "ツーリング先の表紙としての見栄え 1-5"},
        "shows_road": {"type": "BOOLEAN", "description": "道路が写っているか"},
        "issue": {"type": "STRING", "enum": ISSUES, "description": "画質や写りの問題。無ければ none"},
        "fits": {"type": "ARRAY", "description": "番号を振った場所の名前それぞれについて、この写真がその場所の写真として通るか",
                 "items": {"type": "OBJECT",
                           "properties": {"no": {"type": "INTEGER", "description": "場所の番号"},
                                          "fit": {"type": "STRING", "enum": FITS}},
                           "required": ["no", "fit"]}},
        "reason": {"type": "STRING", "description": "採点の理由を日本語 30 字以内で"},
    },
    "required": ["subject", "scenic_score", "shows_road", "issue", "fits", "reason"],
}

PROMPT = """バイクツーリング向けの地図アプリで、立ち寄り先や道の表紙に使う写真を選んでいます。
この写真について、二つのことを別々に答えてください。

【1】表紙としての見栄え（scenic_score）。写真そのものだけで 1〜5 で採点します。場所の名前は考慮しません。
5 = 思わず行きたくなる景色。山並み・海・湖・高原・眺望・気持ちよく伸びる道など、広がりのある風景
4 = 良い風景写真。景色が主役で、明るく構図も整っている
3 = 場所は分かるが平凡。建物の外観、寺社、普通の街並みや道路など
2 = 表紙には弱い。看板・説明板・石碑の接写・駐車場・施設の一部・暗い写真・白黒の古写真など
1 = 使えない。地図・図面・書類・屋内・人物の記念写真・無関係な物
塔・灯台・橋・鳥居・風車など、その土地の目印が開けた景色の中に立っている写真は、
物の写真ではなく風景として採点してください（景色と一体なら 4 以上になりえます）。

【2】場所の写真として通るか（fits）。この写真は次の場所に付けられています。番号ごとに答えてください。
{names}
yes = その場所そのもの、またはそこからの眺めだと見て自然
plausible = その場所かは分からないが、周辺の景色として違和感はない
no = その場所の写真には見えない（例: 飲食店なのに店も料理も写っていない風景、展望台なのに建物の屋内）
飲食店・温泉・道の駅は、建物の外観・店内・料理・浴場など、その施設が写っているときだけ yes としてください。"""

KIND_JA = {"viewpoint": "展望台", "food": "飲食店", "rest": "道の駅・休憩", "pass": "峠", "onsen": "温泉", "other": "その他"}


def open_db(path: str) -> sqlite3.Connection:
    if not os.path.exists(path):
        sys.exit(f"データベースがありません: {path}")
    db = sqlite3.connect(path, timeout=60)   # 週次の収集と重なっても、書き込みの順番待ちで落ちないように
    db.row_factory = sqlite3.Row
    db.execute("""create table if not exists photo_reviews (
        photo_url text primary key, score integer, subject text, shows_road integer, issue text, reason text,
        model text, tokens_in integer, tokens_out integer, error text, reviewed_at text)""")
    cols = {r[1] for r in db.execute("pragma table_info(photo_reviews)")}
    for col in ("fits", "rubric"):
        if col not in cols:
            db.execute(f"alter table photo_reviews add column {col} text")
    # 差し替えの候補（審査した写真）と、スポットごとの結論。結論には元の写真を残し、いつでも戻せるようにする
    db.execute("""create table if not exists photo_candidates (
        road_id integer, name text, photo_url text, credit text, title text, dist real, matched integer,
        score integer, fit text, subject text, reason text, error text, reviewed_at text,
        primary key (road_id, name, photo_url))""")
    db.execute("""create table if not exists photo_swaps (
        road_id integer, name text, kind text,
        old_url text, old_credit text, old_source text, old_score integer, old_fit text,
        new_url text, new_credit text, new_source text, new_score integer, new_fit text, new_reason text,
        action text, tried integer, status text default 'proposed', searched_at text, applied_at text,
        primary key (road_id, name))""")
    db.commit()
    return db


def candidates(db: sqlite3.Connection, limit: int, order: str, redo: bool = False) -> list[sqlite3.Row]:
    """審査がまだの写真を、写真の URL ごとに 1 件ずつ。言及の多い道（＝よく見られる道）を先に。
    redo のときは、古い基準で審査した写真をいまの基準でやり直す"""
    by = "random()" if order == "random" else "max(r.mentions) desc, max(r.scenery_hint) desc"
    if redo:
        cond = "exists (select 1 from photo_reviews p where p.photo_url = s.photo_url and coalesce(p.rubric, '') <> ?)"
    else:
        cond = "not exists (select 1 from photo_reviews p where p.photo_url = s.photo_url and p.error is null and coalesce(p.rubric, '') = ?)"
    return db.execute(f"""
        select s.photo_url, s.photo_source, max(r.mentions) as mentions, count(*) as uses
        from spots s join roads r on r.id = s.road_id
        where s.photo_url is not null and s.photo_url <> ''
          and s.photo_source in ('commons', 'wikipedia')
          and r.geo_status = 'ok'
          and {cond}
        group by s.photo_url
        order by {by}
        limit ?""", (RUBRIC, limit)).fetchall()


def places(db: sqlite3.Connection, url: str, cap: int = 6) -> list[tuple[str, str]]:
    """この写真が付いている場所（名前, 種類）。同じ写真が複数の場所で使い回されていることがある"""
    rows = db.execute("select name, kind, count(*) c from spots where photo_url = ? group by name, kind order by c desc, name limit ?",
                      (url, cap)).fetchall()
    return [(r["name"] or "", r["kind"] or "other") for r in rows]


def pending_total(db: sqlite3.Connection) -> tuple[int, int]:
    total = db.execute("""select count(distinct s.photo_url) from spots s join roads r on r.id = s.road_id
        where s.photo_url is not null and s.photo_url <> '' and s.photo_source in ('commons','wikipedia')
          and r.geo_status = 'ok'""").fetchone()[0]
    done = db.execute("select count(*) from photo_reviews where error is null and coalesce(rubric, '') = ?", (RUBRIC,)).fetchone()[0]
    return total, done


class RateLimited(Exception):
    """Wikimedia の呼び出し制限。待っても解けないときは実行を中断する"""


def review_url(url: str) -> str:
    """審査用には小さい画像で足りる。Wikimedia のサムネイルは標準の幅（500px）に落として取りに行く"""
    if "wikimedia.org" in url and "/thumb/" in url:
        m = re.search(r"/(\d+)px-([^/]+)$", url)   # 幅は最後の区切りにある（ファイル名そのものが 960px- で始まる例に備える）
        if m and int(m.group(1)) > 500:
            return url[:m.start()] + "/500px-" + m.group(2)
    return url


def fetch_image(url: str, timeout: int = 40) -> tuple[bytes, str]:
    for wait in (30, 60, None):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA}), timeout=timeout) as r:
                mime = (r.headers.get("Content-Type") or "image/jpeg").split(";")[0].strip()
                data = r.read(MAX_IMAGE_BYTES + 1)
                if len(data) > MAX_IMAGE_BYTES:
                    raise ValueError("画像が大きすぎます")
                return data, mime
        except urllib.error.HTTPError as e:
            if e.code == 429:
                if wait is None:
                    raise RateLimited(url)
                time.sleep(wait)
                continue
            raise
    raise RateLimited(url)


# 採点は見れば決まる作業なので、モデルの「考える量」を絞る。受け付ける指定はモデルの世代で違うため、順に試して通ったものを使い続ける
THINKING_MODES = [("最小", {"thinkingLevel": "minimal"}), ("なし", {"thinkingBudget": 0}), ("既定", None)]
_thinking = {"i": 0}


def review(key: str, model: str, img: bytes, mime: str, names: list[tuple[str, str]]) -> tuple[dict, int, int]:
    listing = "\n".join(f"{i}. {n}（{KIND_JA.get(k, k)}）" for i, (n, k) in enumerate(names, 1))
    while True:
        label, cfg = THINKING_MODES[_thinking["i"]]
        gen = {"temperature": 0.0, "maxOutputTokens": 2048,
               "response_mime_type": "application/json", "response_schema": SCHEMA}
        if cfg:
            gen["thinkingConfig"] = cfg
        body = {"contents": [{"role": "user", "parts": [
                    {"inline_data": {"mime_type": mime, "data": base64.b64encode(img).decode("ascii")}},
                    {"text": PROMPT.format(names=listing)}]}],
                "generationConfig": gen}
        try:
            data = request(f"{API}/models/{model}:generateContent", method="POST", body=body,
                           headers={"x-goog-api-key": key}, timeout=120)
            break
        except HTTPError as e:
            if e.status == 400 and cfg and "thinking" in e.body.lower() and _thinking["i"] < len(THINKING_MODES) - 1:
                _thinking["i"] += 1   # この指定は受け付けないモデル。次の指定で同じ写真をやり直す
                continue
            raise
    um = data.get("usageMetadata") or {}
    t_in = int(um.get("promptTokenCount") or 0)
    t_out = int(um.get("candidatesTokenCount") or 0) + int(um.get("thoughtsTokenCount") or 0)
    cands = data.get("candidates") or []
    if not cands or "content" not in cands[0]:
        raise ValueError(f"応答なし: {json.dumps(data.get('promptFeedback') or {}, ensure_ascii=False)[:120]}")
    text = "".join(p.get("text", "") for p in cands[0]["content"].get("parts", []))
    out = json.loads(text)
    out["scenic_score"] = max(1, min(5, int(out.get("scenic_score") or 1)))
    if out.get("subject") not in SUBJECTS:
        out["subject"] = "other"
    if out.get("issue") not in ISSUES:
        out["issue"] = "none"
    fits = {}
    for f in out.get("fits") or []:
        try:
            i = int(f.get("no")) - 1
        except (TypeError, ValueError, AttributeError):
            continue
        if 0 <= i < len(names) and f.get("fit") in FITS:
            fits[names[i][0]] = f["fit"]
    out["fits"] = fits
    return out, t_in, t_out


def save(db, url, model, res=None, t_in=0, t_out=0, error=None):
    r = res or {}
    db.execute("""insert into photo_reviews(photo_url, score, subject, shows_road, issue, reason, model, tokens_in, tokens_out, error, reviewed_at, fits, rubric)
                  values (?,?,?,?,?,?,?,?,?,?,?,?,?)
                  on conflict(photo_url) do update set score=excluded.score, subject=excluded.subject, shows_road=excluded.shows_road,
                    issue=excluded.issue, reason=excluded.reason, model=excluded.model, tokens_in=excluded.tokens_in,
                    tokens_out=excluded.tokens_out, error=excluded.error, reviewed_at=excluded.reviewed_at,
                    fits=excluded.fits, rubric=excluded.rubric""",
               (url, r.get("scenic_score"), r.get("subject"), 1 if r.get("shows_road") else 0, r.get("issue"),
                (r.get("reason") or "")[:120], model, t_in, t_out, error, datetime.now().isoformat(timespec="seconds"),
                json.dumps(r.get("fits") or {}, ensure_ascii=False), RUBRIC))
    db.commit()


def report(db: sqlite3.Connection, path: str) -> dict:
    rows = db.execute("""
        select p.*, min(s.name) as name, min(s.kind) as kind, min(s.photo_source) as photo_source,
               min(s.photo_credit) as credit, min(r.name) as road, count(*) as uses
        from photo_reviews p join spots s on s.photo_url = p.photo_url join roads r on r.id = s.road_id
        where p.error is null and coalesce(p.rubric, '') = ?
        group by p.photo_url
        order by p.score desc, r.mentions desc""", (RUBRIC,)).fetchall()
    misfit = sum(1 for r in rows if "no" in (json.loads(r["fits"] or "{}")).values())
    dist = {k: 0 for k in (5, 4, 3, 2, 1)}
    subj: dict[str, int] = {}
    for r in rows:
        dist[r["score"]] = dist.get(r["score"], 0) + 1
        key = r["subject"] or "other"   # 差し替えで入った写真は、被写体の記録が無いことがある
        subj[key] = subj.get(key, 0) + 1
    n = len(rows) or 1
    e = html.escape
    out = ["<!doctype html><html lang='ja'><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>",
           "<title>写真の審査結果</title><style>",
           "body{font-family:-apple-system,'Hiragino Sans',sans-serif;margin:0;padding:20px;background:#f4f5f6;color:#1b1f23}",
           "h1{font-size:20px;margin:0 0 4px}h2{font-size:16px;margin:28px 0 10px;position:sticky;top:0;background:#f4f5f6;padding:8px 0}",
           ".sum{font-size:13px;color:#555;margin-bottom:6px}.bar{display:flex;gap:6px;flex-wrap:wrap;margin:10px 0 0}",
           ".pill{background:#fff;border:1px solid #d9dde1;border-radius:14px;padding:3px 10px;font-size:12px}",
           ".grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(230px,1fr));gap:12px}",
           ".c{background:#fff;border-radius:8px;overflow:hidden;border:1px solid #e1e4e8}",
           ".c img{width:100%;height:160px;object-fit:cover;display:block;background:#ddd}",
           ".t{padding:8px 10px;font-size:12px;line-height:1.5}.n{font-weight:600;font-size:13px}.n.x{color:#b3261e}",
           ".m{color:#667}.r{color:#333;margin-top:2px}.tag{display:inline-block;background:#eef1f4;border-radius:4px;padding:0 6px;margin-right:4px}",
           "</style>",
           f"<h1>写真の審査結果（{len(rows)} 枚）</h1>",
           "<div class='sum'>見栄えを 1〜5 で採点。4 以上を「表紙に使える」、2 以下を「差し替えの候補」と見ています。</div>",
           f"<div class='sum'>場所の名前との相性: ◯ その場所に見える / △ 周辺の景色として自然 / ✕ その場所には見えない。✕ を含む写真は {misfit} 枚。</div>",
           "<div class='bar'>" + "".join(f"<span class='pill'>{k} 点: {v} 枚（{v * 100 // n}%）</span>" for k, v in dist.items()) + "</div>",
           "<div class='bar'>" + "".join(f"<span class='pill'>{e(SUBJECT_JA.get(k, k))} {v}</span>"
                                         for k, v in sorted(subj.items(), key=lambda x: -x[1])) + "</div>"]
    for sc in (5, 4, 3, 2, 1):
        grp = [r for r in rows if r["score"] == sc]
        if not grp:
            continue
        out.append(f"<h2>{sc} 点（{len(grp)} 枚）</h2><div class='grid'>")
        for r in grp:
            issue = ISSUE_JA.get(r["issue"] or "none", "")
            tags = f"<span class='tag'>{e(SUBJECT_JA.get(r['subject'], r['subject'] or ''))}</span>"
            if r["shows_road"]:
                tags += "<span class='tag'>道が写る</span>"
            if issue:
                tags += f"<span class='tag'>{e(issue)}</span>"
            fits = json.loads(r["fits"] or "{}")
            names = "".join(f"<div class='n{' x' if v == 'no' else ''}'>{FIT_MARK.get(v, '')} {e(k)}</div>" for k, v in fits.items()) \
                or f"<div class='n'>{e(r['name'] or '')}</div>"
            out.append("<div class='c'>"
                       f"<a href='{e(r['photo_url'], quote=True)}' target='_blank' rel='noopener'>"
                       f"<img loading='lazy' src='{e(r['photo_url'], quote=True)}' alt=''></a>"
                       f"<div class='t'>{names}"
                       f"<div class='m'>{e(r['road'] or '')}</div>"
                       f"<div>{tags}</div><div class='r'>{e(r['reason'] or '')}</div></div></div>")
        out.append("</div>")
    out.append("</html>")
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(out))
    return {"rows": len(rows), "dist": dist, "misfit": misfit}


# ---------------------------------------------------------------------------
# 差し替え: 評価の低い写真について、より良い写真を探す
# ---------------------------------------------------------------------------
MAX_TRIES = 5                                # 1 スポットにつき審査する候補の上限
FACILITY = ("food", "onsen", "rest")        # 施設そのものが写っている写真だけを採る種類
WIDE = ("viewpoint", "pass", "onsen", "rest")
FIT_RANK = {"yes": 2, "plausible": 1, None: 1, "no": 0}
ACTION_JA = {"replace": "差し替える", "to_video": "動画のサムネイルに切り替える", "keep": "いまの写真を残す"}


def _cand(p: dict, dist: float, toks: list[str]) -> dict | None:
    ii = (p.get("imageinfo") or [None])[0]
    if not ii or not ii.get("thumburl"):
        return None
    title = p.get("title", "")
    low = title.lower()
    if not low.endswith((".jpg", ".jpeg")) or any(w in low for w in BAD_WORDS):
        return None
    w, h = ii.get("width", 0), ii.get("height", 0)
    if w < 640 or h < 400:
        return None
    matched = sum(1 for t in toks if t.lower() in low)
    md = ii.get("extmetadata", {})
    artist = _strip_html(md.get("Artist", {}).get("value", ""))[:80]
    lic = md.get("LicenseShortName", {}).get("value", "")
    return {"url": ii["thumburl"].split("?")[0], "title": title, "dist": dist, "matched": matched,
            "credit": " / ".join(x for x in (artist, lic, "Wikimedia Commons") if x),
            "rank": 3.0 * matched + (1.0 if w > h else -0.5) + min(w, 3000) / 3000 - dist / 1000}


def commons_candidates(lat: float, lng: float, name: str, kind: str) -> list[dict]:
    """差し替えの候補。地点の周辺の写真と、名前で探した写真（位置が 5 km 以内と分かるものだけ）を、それらしい順に"""
    wide = kind in WIDE
    radius, near = (3000, 1000) if wide else (1500, 400)
    toks = _tokens(name)
    iiargs = {"iiprop": "url|extmetadata|size", "iiurlwidth": 960, "iiextmetadatafilter": "LicenseShortName|Artist"}
    found: dict[str, dict] = {}
    _pace()
    res = request(COMMONS, params={"action": "query", "format": "json", "list": "geosearch", "gscoord": f"{lat}|{lng}",
                                   "gsradius": radius, "gsnamespace": 6, "gslimit": 50}, headers={"User-Agent": UA}, timeout=30)
    hits = res.get("query", {}).get("geosearch", [])
    if hits:
        dist = {str(h["pageid"]): h.get("dist", 0) for h in hits}
        _pace()
        info = request(COMMONS, params={"action": "query", "format": "json", "prop": "imageinfo",
                                        "pageids": "|".join(dist), **iiargs}, headers={"User-Agent": UA}, timeout=30)
        for pid, pg in info.get("query", {}).get("pages", {}).items():
            c = _cand(pg, dist.get(pid, 0), toks)
            if c and (c["matched"] or c["dist"] <= near):
                found[c["url"]] = c
    if len(name) >= 3:
        _pace()
        res = request(COMMONS, params={"action": "query", "format": "json", "generator": "search", "gsrsearch": name,
                                       "gsrnamespace": 6, "gsrlimit": 10, "prop": "imageinfo|coordinates", **iiargs},
                      headers={"User-Agent": UA}, timeout=30)
        for pg in res.get("query", {}).get("pages", {}).values():
            co = (pg.get("coordinates") or [None])[0]
            if not co:
                continue   # 位置が分からない写真は、同名の別の場所かもしれないので採らない
            d = haversine_m((lng, lat), (co["lon"], co["lat"]))
            if d > 5000:
                continue
            c = _cand(pg, d, toks)
            if c and c["url"] not in found:
                c["rank"] += 2.0   # 名前で見つかり、位置も近い
                found[c["url"]] = c
    return sorted(found.values(), key=lambda c: -c["rank"])


def swap_targets(db: sqlite3.Connection, limit: int) -> tuple[list[dict], int]:
    """差し替えを検討するスポット: 場所の写真に見えない（✕）か、見栄えが 2 点以下。よく見られる道から"""
    rows = db.execute("""
        select s.road_id, s.name, s.kind, s.lat, s.lng, s.video_id, s.photo_url, s.photo_credit, s.photo_source,
               p.score, p.fits, r.name as road, r.mentions
        from spots s join roads r on r.id = s.road_id
        join photo_reviews p on p.photo_url = s.photo_url and p.error is null and coalesce(p.rubric, '') = ?
        where s.photo_source in ('commons', 'wikipedia') and r.geo_status = 'ok'
          and not exists (select 1 from photo_swaps w where w.road_id = s.road_id and w.name = s.name)
        order by r.mentions desc, r.scenery_hint desc""", (RUBRIC,)).fetchall()
    out = []
    for r in rows:
        fit = json.loads(r["fits"] or "{}").get(r["name"])
        if fit == "no" or (r["score"] or 0) <= 2:
            d = dict(r); d["fit"] = fit
            out.append(d)
    return out[:limit], len(out)


def decide(t: dict, tried: list[dict]) -> tuple[str, dict | None]:
    """候補の審査結果から結論を出す。施設（飲食店・温泉・道の駅）は、その施設が写っている写真だけを採る"""
    ok = [c for c in tried if c.get("score") and c["score"] >= 3 and c.get("fit") != "no"
          and (c.get("fit") == "yes" or t["kind"] not in FACILITY)]
    if ok:
        best = max(ok, key=lambda c: (FIT_RANK.get(c.get("fit"), 1), c["score"], c["rank"]))
        if t["fit"] == "no" or best["score"] > (t["score"] or 0):
            return "replace", best
    if t["fit"] == "no" and t.get("video_id"):
        return "to_video", {"url": f"https://i.ytimg.com/vi/{t['video_id']}/hqdefault.jpg", "credit": "YouTube",
                            "source": "youtube", "score": None, "fit": None, "reason": "紹介動画のサムネイル"}
    return "keep", None


def find_swaps(db: sqlite3.Connection, key: str, model: str, limit: int) -> dict:
    todo, total = swap_targets(db, limit)
    print(f"差し替えを検討するスポット: 残り {total:,} か所。今回 {len(todo):,} か所を調べます（モデル {model}）")
    used_in = used_out = calls = 0
    tally = {"replace": 0, "to_video": 0, "keep": 0}
    t0 = time.time()
    for i, t in enumerate(todo, 1):
        try:
            cands = [c for c in commons_candidates(t["lat"], t["lng"], t["name"], t["kind"]) if c["url"] != t["photo_url"]]
        except HTTPError as e:
            if e.status == 429:
                print("\nWikimedia の呼び出し制限に達しました。ここで中断します（続きは同じコマンドで再開できます）。")
                break
            print(f"  候補を探せず: {t['name']} ({str(e)[:80]})")
            continue
        tried, stop = [], False
        for c in cands:
            if len(tried) >= MAX_TRIES:
                break
            seen = db.execute("select score, fits from photo_reviews where photo_url = ? and error is null and coalesce(rubric, '') = ?",
                              (c["url"], RUBRIC)).fetchone()
            if seen and (seen["score"] or 0) <= 2:
                continue   # 別のスポットで審査済みの、見栄えの低い写真
            prev = db.execute("select score, fit, subject, reason from photo_candidates where road_id = ? and name = ? and photo_url = ? and error is null and score is not null",
                              (t["road_id"], t["name"], c["url"])).fetchone()
            if prev:   # 前回の実行が途中で止まったときに審査済みの候補。もう一度は見ない
                c.update(score=prev["score"], fit=prev["fit"], subject=prev["subject"], reason=prev["reason"] or "")
                tried.append(c)
                if c["fit"] == "yes" and c["score"] >= 4:
                    break
                continue
            try:
                img, mime = fetch_image(review_url(c["url"]))
                if not mime.startswith("image/"):
                    raise ValueError(f"画像ではありません（{mime}）")
                res, t_in, t_out = review(key, model, img, mime, [(t["name"], t["kind"])])
                used_in += t_in; used_out += t_out; calls += 1
                c.update(score=res["scenic_score"], fit=res["fits"].get(t["name"]), subject=res["subject"], reason=res.get("reason") or "")
                err = None
            except RateLimited:
                print("\nWikimedia の呼び出し制限に達しました。ここで中断します（続きは同じコマンドで再開できます）。")
                stop = True; break
            except HTTPError as e:
                if e.status in (401, 402, 403, 429):
                    print(f"\nGemini から拒否されました（HTTP {e.status}）。ここで中断します（続きは同じコマンドで再開できます）。\n  {str(e)[:200]}")
                    stop = True; break
                err = str(e)[:200]
            except Exception as e:  # 1 枚の失敗で止めない
                err = repr(e)[:200]
            db.execute("""insert or replace into photo_candidates(road_id, name, photo_url, credit, title, dist, matched, score, fit, subject, reason, error, reviewed_at)
                          values (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                       (t["road_id"], t["name"], c["url"], c["credit"], c["title"], c["dist"], c["matched"], c.get("score"), c.get("fit"),
                        c.get("subject"), (c.get("reason") or "")[:120], err, datetime.now().isoformat(timespec="seconds")))
            db.commit()   # 1 枚ごとに確定する。書き込み中の状態を長く持つと、同じ時間に動く取り込みを待たせてしまう
            tried.append(c)
            time.sleep(PACE_S)
            if not err and c.get("fit") == "yes" and (c.get("score") or 0) >= 4:
                break   # 十分に良い写真が見つかった
        if stop:
            db.commit()
            break
        action, best = decide(t, tried)
        b = best or {}
        db.execute("""insert or replace into photo_swaps(road_id, name, kind, old_url, old_credit, old_source, old_score, old_fit,
                        new_url, new_credit, new_source, new_score, new_fit, new_reason, action, tried, status, searched_at)
                      values (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'proposed',?)""",
                   (t["road_id"], t["name"], t["kind"], t["photo_url"], t["photo_credit"], t["photo_source"], t["score"], t["fit"],
                    b.get("url"), b.get("credit"), b.get("source", "commons") if best else None, b.get("score"), b.get("fit"),
                    (b.get("reason") or "")[:120], action, len(tried), datetime.now().isoformat(timespec="seconds")))
        db.commit()
        tally[action] += 1
        if i % 10 == 0:
            left_min = (time.time() - t0) / i * (len(todo) - i) / 60
            print(f"  … {i:,} / {len(todo):,} か所（差し替え {tally['replace']}・動画 {tally['to_video']}・残す {tally['keep']}・残り 約 {left_min:,.0f} 分）", flush=True)
    return {"tally": tally, "calls": calls, "in": used_in, "out": used_out, "left": max(total - sum(tally.values()), 0)}


def swaps_report(db: sqlite3.Connection, path: str) -> dict:
    rows = db.execute("""select w.*, r.name as road from photo_swaps w join roads r on r.id = w.road_id
                         order by case w.action when 'replace' then 0 when 'to_video' then 1 else 2 end, r.mentions desc""").fetchall()
    cnt = {k: sum(1 for r in rows if r["action"] == k) for k in ("replace", "to_video", "keep")}
    e = html.escape

    def pic(url, score, fit, label):
        if not url:
            return "<div class='p none'>候補なし</div>"
        meta = " ".join(x for x in (f"{score} 点" if score else "", FIT_MARK.get(fit, "")) if x)
        return (f"<div class='p'><a href='{e(url, quote=True)}' target='_blank' rel='noopener'>"
                f"<img loading='lazy' src='{e(review_url(url), quote=True)}' alt=''></a><div class='cap'>{label} {e(meta)}</div></div>")

    out = ["<!doctype html><html lang='ja'><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>",
           "<title>写真の差し替え案</title><style>",
           "body{font-family:-apple-system,'Hiragino Sans',sans-serif;margin:0;padding:20px;background:#f4f5f6;color:#1b1f23}",
           "h1{font-size:20px;margin:0 0 4px}h2{font-size:16px;margin:28px 0 10px;position:sticky;top:0;background:#f4f5f6;padding:8px 0}",
           ".sum{font-size:13px;color:#555;margin-bottom:6px}",
           ".grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(420px,1fr));gap:12px}",
           ".c{background:#fff;border-radius:8px;border:1px solid #e1e4e8;padding:10px}",
           ".n{font-weight:600;font-size:13px}.m{color:#667;font-size:12px;margin-bottom:6px}",
           ".pair{display:grid;grid-template-columns:1fr 24px 1fr;align-items:center;gap:4px}.ar{text-align:center;color:#889}",
           ".p img{width:100%;height:140px;object-fit:cover;display:block;border-radius:4px;background:#ddd}",
           ".p.none{height:140px;display:flex;align-items:center;justify-content:center;background:#eef1f4;border-radius:4px;color:#778;font-size:12px}",
           ".cap{font-size:12px;color:#445;margin-top:2px}.r{font-size:12px;color:#333;margin-top:6px}",
           ".st{font-size:11px;color:#667;border:1px solid #d9dde1;border-radius:10px;padding:0 8px;margin-left:6px}",
           "</style>",
           f"<h1>写真の差し替え案（{len(rows):,} か所）</h1>",
           "<div class='sum'>左がいまの写真、右が差し替え案。点数は見栄え（1〜5）、記号は場所との相性（◯ その場所に見える / △ 周辺の景色として自然 / ✕ その場所には見えない）。</div>",
           f"<div class='sum'>差し替える {cnt['replace']:,} ／ 動画のサムネイルに切り替える {cnt['to_video']:,} ／ いまの写真を残す {cnt['keep']:,}</div>"]
    for act in ("replace", "to_video", "keep"):
        grp = [r for r in rows if r["action"] == act]
        if not grp:
            continue
        shown = grp if act != "keep" else grp[:60]
        more = f"（先頭 {len(shown)} か所を表示）" if len(shown) < len(grp) else ""
        out.append(f"<h2>{ACTION_JA[act]}（{len(grp):,} か所）{more}</h2><div class='grid'>")
        for r in shown:
            st = {"applied": "反映済み", "undone": "取り消し済み"}.get(r["status"], "")
            out.append("<div class='c'>"
                       f"<div class='n'>{e(r['name'] or '')}{f'<span class=st>{st}</span>' if st else ''}</div>"
                       f"<div class='m'>{e(r['road'] or '')}・{e(KIND_JA.get(r['kind'], r['kind'] or ''))}・候補 {r['tried'] or 0} 枚を審査</div>"
                       f"<div class='pair'>{pic(r['old_url'], r['old_score'], r['old_fit'], 'いま')}<div class='ar'>→</div>"
                       f"{pic(r['new_url'], r['new_score'], r['new_fit'], '案')}</div>"
                       f"<div class='r'>{e(r['new_reason'] or '')}</div></div>")
        out.append("</div>")
    out.append("</html>")
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(out))
    return cnt


def apply_swaps(db: sqlite3.Connection) -> tuple[int, int]:
    """差し替え案を手元のデータベースに反映する。いまの写真が案を作った時点のままのスポットだけを書き換える"""
    rows = db.execute("select * from photo_swaps where status = 'proposed' and action in ('replace', 'to_video') and new_url is not null").fetchall()
    done = skipped = 0
    now = datetime.now().isoformat(timespec="seconds")
    try:
        for r in rows:
            cur = db.execute("update spots set photo_url = ?, photo_credit = ?, photo_source = ? where road_id = ? and name = ? and photo_url = ?",
                             (r["new_url"], r["new_credit"], r["new_source"], r["road_id"], r["name"], r["old_url"]))
            if cur.rowcount != 1:
                skipped += 1   # 案を作ったあとに写真が変わっている。触らない
                continue
            db.execute("update photo_swaps set status = 'applied', applied_at = ? where road_id = ? and name = ?", (now, r["road_id"], r["name"]))
            if r["action"] == "replace":   # 新しい写真は審査済みとして記録し、次回の審査で二重に見ないようにする
                cand = db.execute("select subject from photo_candidates where road_id = ? and name = ? and photo_url = ?",
                                  (r["road_id"], r["name"], r["new_url"])).fetchone()
                db.execute("""insert or ignore into photo_reviews(photo_url, score, subject, reason, fits, rubric, reviewed_at)
                              values (?,?,?,?,?,?,?)""",
                           (r["new_url"], r["new_score"], (cand["subject"] if cand else None) or "other", r["new_reason"],
                            json.dumps({r["name"]: r["new_fit"]}, ensure_ascii=False), RUBRIC, now))
            done += 1
        db.commit()
    except Exception:
        db.rollback()   # 途中で失敗したら、何も書き換えなかった状態に戻す
        raise
    return done, skipped


def undo_swaps(db: sqlite3.Connection) -> tuple[int, int]:
    """反映した差し替えを取り消し、元の写真に戻す"""
    rows = db.execute("select * from photo_swaps where status = 'applied'").fetchall()
    done = skipped = 0
    try:
        for r in rows:
            cur = db.execute("update spots set photo_url = ?, photo_credit = ?, photo_source = ? where road_id = ? and name = ? and photo_url = ?",
                             (r["old_url"], r["old_credit"], r["old_source"], r["road_id"], r["name"], r["new_url"]))
            if cur.rowcount != 1:
                skipped += 1
                continue
            db.execute("update photo_swaps set status = 'undone' where road_id = ? and name = ?", (r["road_id"], r["name"]))
            done += 1
        db.commit()
    except Exception:
        db.rollback()
        raise
    return done, skipped


def swaps_main(db: sqlite3.Connection, a) -> int:
    nxt = ("\nアプリへの反映（いつもの手順）:\n"
           "  python3 20260904_seed_pipeline.py export\n"
           "  cd ../supabase && python3 20260905_db_admin.py seed")
    if a.apply_swaps:
        done, skipped = apply_swaps(db)
        print(f"反映 {done:,} か所" + (f"（案の作成後に写真が変わっていた {skipped:,} か所は触っていません）" if skipped else ""))
        swaps_report(db, a.swaps_html)
        print("元に戻すとき:  python3 20261211_photo_review.py --undo-swaps" + nxt)
        return 0
    if a.undo_swaps:
        done, skipped = undo_swaps(db)
        print(f"取り消し {done:,} か所" + (f"（その後に写真が変わっていた {skipped:,} か所は触っていません）" if skipped else ""))
        swaps_report(db, a.swaps_html)
        print(nxt)
        return 0
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not key:
        sys.exit("環境変数 GEMINI_API_KEY が未設定です。先に  source ~/.zekkei_keys  を実行してください。")
    info = find_swaps(db, key, a.model, a.limit)
    cnt = swaps_report(db, a.swaps_html)
    print(f"\nこれまでの案: 差し替える {cnt['replace']:,} ／ 動画のサムネイルに切り替える {cnt['to_video']:,} ／ いまの写真を残す {cnt['keep']:,}")
    if info["calls"]:
        n = sum(info["tally"].values()) or 1
        print(f"今回の利用: 審査 {info['calls']:,} 枚・入力 {info['in']:,} / 出力 {info['out']:,} トークン（1 か所あたり 審査 {info['calls'] / n:.1f} 枚）")
        print(f"残り {info['left']:,} か所の見込み: 入力 {info['left'] * info['in'] / n:,.0f} / 出力 {info['left'] * info['out'] / n:,.0f} トークン")
    print(f"\n一覧 → {a.swaps_html}\n  open {a.swaps_html}")
    print("この段階では何も書き換えていません。反映するとき:  python3 20261211_photo_review.py --apply-swaps")
    return 0



def main() -> int:
    ap = argparse.ArgumentParser(description="スポット写真が景色の写真かどうかを審査する")
    ap.add_argument("--db", default=os.environ.get("SEED_DB", "out/seedpipeline.sqlite"))
    ap.add_argument("--limit", type=int, default=200, help="今回審査する枚数")
    ap.add_argument("--order", choices=("mentions", "random"), default="mentions")
    ap.add_argument("--html", default="out/20261211_photo_review.html")
    ap.add_argument("--report-only", action="store_true", help="審査は行わず、一覧だけ作り直す")
    ap.add_argument("--redo", action="store_true", help="以前の基準で審査した写真を、いまの基準でやり直す")
    ap.add_argument("--model", default=os.environ.get("GEMINI_MODEL", "gemini-3.6-flash"))
    ap.add_argument("--price-in", type=float, help="入力 100 万トークンあたりの料金（USD）。指定すると見込み額を出す")
    ap.add_argument("--price-out", type=float, help="出力 100 万トークンあたりの料金（USD）")
    ap.add_argument("--find-swaps", action="store_true", help="評価の低い写真の差し替え先を探し、案を作る（書き換えはしない）")
    ap.add_argument("--apply-swaps", action="store_true", help="差し替え案を手元のデータベースに反映する")
    ap.add_argument("--undo-swaps", action="store_true", help="反映した差し替えを取り消す")
    ap.add_argument("--swaps-html", default="out/20261211_photo_swaps.html")
    a = ap.parse_args()

    db = open_db(a.db)
    if a.find_swaps or a.apply_swaps or a.undo_swaps:
        return swaps_main(db, a)
    total, done0 = pending_total(db)
    print(f"審査の対象になる写真: {total:,} 枚（審査済み {done0:,}）")

    used_in = used_out = ok = ng = 0
    if not a.report_only:
        key = os.environ.get("GEMINI_API_KEY", "").strip()
        if not key:
            sys.exit("環境変数 GEMINI_API_KEY が未設定です。先に  source ~/.zekkei_keys  を実行してください。")
        todo = candidates(db, a.limit, a.order, a.redo)
        print(f"今回 {len(todo)} 枚を{'やり直します' if a.redo else '審査します'}（モデル {a.model} / 採点基準 {RUBRIC}）")
        t0 = time.time()
        for i, c in enumerate(todo, 1):
            url = c["photo_url"]
            try:
                img, mime = fetch_image(review_url(url))
                if not mime.startswith("image/"):
                    raise ValueError(f"画像ではありません（{mime}）")
                res, t_in, t_out = review(key, a.model, img, mime, places(db, url))
                save(db, url, a.model, res, t_in, t_out)
                used_in += t_in; used_out += t_out; ok += 1
            except RateLimited:
                print("\nWikimedia の呼び出し制限に達しました。ここで中断します（続きは同じコマンドで再開できます）。")
                break
            except HTTPError as e:
                if e.status in (401, 402, 403):
                    print(f"\nGemini から拒否されました（HTTP {e.status}）。残高またはキーをご確認ください。ここで中断します。")
                    print(f"  {str(e)[:200]}")
                    break
                if e.status == 429:
                    print("\nGemini の呼び出し制限に達しました。ここで中断します（続きは同じコマンドで再開できます）。")
                    break
                save(db, url, a.model, error=str(e)[:200]); ng += 1
            except Exception as e:  # 1 枚の失敗で止めない
                save(db, url, a.model, error=repr(e)[:200]); ng += 1
            if i % 20 == 0:
                left_min = (time.time() - t0) / i * (len(todo) - i) / 60
                print(f"  … {i:,} / {len(todo):,} 枚（失敗 {ng}・残り 約 {left_min:,.0f} 分）", flush=True)
            time.sleep(PACE_S)

    info = report(db, a.html)
    total, done = pending_total(db)
    print(f"\n審査済み {done:,} / {total:,} 枚")
    for k in (5, 4, 3, 2, 1):
        v = info["dist"].get(k, 0)
        print(f"  {k} 点: {v:>5} 枚  {v * 100 // max(info['rows'], 1):>3}%")
    print(f"  場所の名前と合わない写真（✕ を含む）: {info['misfit']} 枚")
    if ok:
        print(f"\n考える量の指定: {THINKING_MODES[_thinking['i']][0]}")
        avg_in, avg_out = used_in / ok, used_out / ok
        rest = max(total - done, 0)
        print(f"今回の利用: 入力 {used_in:,} / 出力 {used_out:,} トークン（1 枚あたり 入力 {avg_in:,.0f} / 出力 {avg_out:,.0f}）")
        print(f"残り {rest:,} 枚の見込み: 入力 {rest * avg_in:,.0f} / 出力 {rest * avg_out:,.0f} トークン")
        if a.price_in is not None and a.price_out is not None:
            now = used_in / 1e6 * a.price_in + used_out / 1e6 * a.price_out
            more = rest * avg_in / 1e6 * a.price_in + rest * avg_out / 1e6 * a.price_out
            print(f"料金の見込み: 今回 約 ${now:,.2f} / 残り 約 ${more:,.2f}")
    if ng:
        print(f"失敗 {ng} 枚（次回の実行で再度試みます）")
    print(f"\n一覧 → {a.html}")
    print("  open " + a.html)
    return 0


if __name__ == "__main__":
    sys.exit(main())
