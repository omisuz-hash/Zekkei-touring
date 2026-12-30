"""新着動画で見つかった道の紹介投稿を、PostEverywhere に予約する（自動化の第 3 段階）。

既定は承認なしの直接予約（2026-12-20 に Omi 氏の了承を得て切り替え）。
承認を挟みたいときは --draft（または環境変数 ZEKKEI_SOCIAL_MODE=draft）で、Approvals に承認待ちとして入れる。
止めたいときは out/.social_pause というファイルを置く（中身は空でよい）。
X と Threads を 1 つの投稿にまとめ、文面は媒体ごとに分ける。

選ぶ基準
  * いま紹介できる道（形状が確かで、冬に走りにくい記載がない）
  * 絶景度 4.0 以上、5 km 以上、抽出の確からしさ 0.8 以上
  * 過去 90 日に紹介していない（PostEverywhere の予約・公開済みの本文と、手元の記録の両方で確かめる）
  * 1 本の動画から 1 本だけ。1 回の実行で最大 2 本

リンクは「その新しい動画」にする。投稿者が自分でも宣伝している時期なので、リポストされやすい。
"""
import glob
import json
import os
import re
import sqlite3
import time
import unicodedata
from datetime import datetime, timedelta, timezone

from .http import HTTPError, request

PE_API = "https://app.posteverywhere.ai/api/v1"
GEMINI_API = "https://generativelanguage.googleapis.com/v1beta"
JST = timezone(timedelta(hours=9))
ACCOUNTS = {"x": 12667, "threads": 12824, "instagram": 12821}
APP_URL = "https://apps.apple.com/jp/app/id6822182725"
X_FIRST_COMMENT = ("この道の詳細は「絶景道」で見られます。\n立ち寄りスポット、Googleマップへの書き出し、他のライダーの評価。\n"
                   f"全国3,000本以上。iPhone・無料。\n{APP_URL}")
THREADS_TAIL = ("立ち寄りスポット、Googleマップへの書き出し、他のライダーの評価は「絶景道」で。\n"
                "全国3,000本以上を、ライダーの皆さんのツーリング動画から一本ずつ集めました。iPhone・無料。")
X_LIMIT = 280
THREADS_LIMIT = 500
MIN_SCENERY = 4.0
MIN_KM = 5.0
MIN_CONFIDENCE = 0.8
REPOST_DAYS = 90
MAX_PER_RUN = 2
POST_HOUR = 12          # 公開の目安。毎日 20:00 のストック紹介と重ならない時間
WINTER_MONTHS = (12, 1, 2, 3)


# ---------------------------------------------------------------- 文字数と表記

def x_weight(text: str) -> int:
    """X の重み付き文字数（全角 2、URL は一律 23）"""
    t = re.sub(r"https?://\S+", "\0" * 23, text)
    return sum(1 if ch == "\0" else (2 if unicodedata.east_asian_width(ch) in ("F", "W") else 1) for ch in t)


def short_pref(pref: str) -> str:
    if not pref or pref == "北海道":
        return pref or ""
    return re.sub(r"[都府県]$", "", pref)


def pref_set(pref: str) -> set[str]:
    """「群馬県・長野県」のような表記を、短い県名の集合にする"""
    return {short_pref(p.strip()) for p in re.split(r"[・/／、,\s]+", pref or "") if p.strip()}


def short_channel(name: str) -> str:
    """「LitRider | ツーリングスポット×YZF-R6」→「LitRider」。区切りが無ければそのまま"""
    head = re.split(r"\s+-|[|｜【\[（(]", name or "")[0].strip()
    return head or (name or "").strip()


def first_handle(x: str) -> str:
    """監視リストの X 欄（「a / b」のこともある）から、最初の有効なアカウント名だけ取る"""
    for part in re.split(r"[/,\s]+", x or ""):
        h = part.strip().lstrip("@")
        if re.fullmatch(r"[A-Za-z0-9_]{1,15}", h):
            return h
    return ""


def core_name(name: str) -> str:
    """重複確認用。括弧書きと空白を除いた道の名前"""
    return re.sub(r"（.*?）|\(.*?\)|\s|　", "", name or "")


def first_sentence(text: str) -> str:
    m = re.match(r"(.+?。)", text or "")
    return (m.group(1) if m else (text or "")).strip()


# ---------------------------------------------------------------- 候補選び

def pick(news: dict, posted: set[str], drafted: set[int], max_n: int = MAX_PER_RUN,
         reserved: dict | None = None) -> list[tuple[dict, dict]]:
    """紹介する（動画, 道）の組を、絶景度の高い順に最大 max_n 件。
    reserved: 同じ日の 20:00 の主投稿（Muse 案）が使う道と都道府県。重ねない（2026-12-28 の指示書）"""
    reserved = reserved or {}
    r_ids, r_prefs = set(reserved.get("roads", [])), set(reserved.get("prefs", []))

    def already(road) -> bool:
        if road["id"] in drafted or road["id"] in r_ids:
            return True
        if r_prefs and any(p and p in (road.get("prefecture") or "") for p in r_prefs):
            return True
        c = core_name(road["name"])
        return any(p and (p in c or c in p) for p in posted if len(p) >= 3)

    out, seen = [], set()
    for v in news.get("videos", []):
        ok = [r for r in v.get("roads", [])
              if r.get("postable_now") and r.get("geo_status") == "ok"
              and (r.get("scenery") or 0) >= MIN_SCENERY and (r.get("length_km") or 0) >= MIN_KM
              and (r.get("confidence") or 0) >= MIN_CONFIDENCE
              and r["id"] not in seen and not already(r)]
        if not ok:
            continue
        best = max(ok, key=lambda r: ((r.get("scenery") or 0), r.get("mentions") or 0))
        seen.add(best["id"])
        out.append((v, best))
    out.sort(key=lambda vr: ((vr[1].get("scenery") or 0), vr[1].get("mentions") or 0), reverse=True)
    # 同じ実行で選ぶ道どうしも、都道府県を重ねない（12:00 と 13:00 が同じ県になるのを避ける）
    chosen, used = [], set()
    for v, r in out:
        prefs = pref_set(r.get("prefecture"))
        if prefs & used:
            continue
        chosen.append((v, r))
        used |= prefs
        if len(chosen) >= max_n:
            break
    return chosen


# ---------------------------------------------------------------- 文面

LINE_SCHEMA = {
    "type": "object",
    "properties": {"x_line": {"type": "string"}, "threads_line": {"type": "string"}},
    "required": ["x_line", "threads_line"],
}


def _caution_hint(road: dict, month: int) -> str:
    c = road.get("cautions") or ""
    if month in WINTER_MONTHS and re.search(r"凍結|積雪|雪", c):
        return "冬は路面の凍結に注意"
    for key in ("強風", "狭", "落石", "有料", "通行不可", "混雑", "動物"):
        if key in c:
            return f"注意点の例: {c.split(' / ')[0][:40]}"
    return ""


def gemini_lines(api_key: str, model: str, road: dict, month: int, x_chars: int = 40) -> tuple[str, str] | None:
    """紹介文の 1 行（X 用・Threads 用）。失敗したら None（呼び出し側が要約から作る）"""
    prompt = (
        "バイクで走って気持ちのいい道を紹介する SNS 投稿の、説明の一文を書いてください。\n"
        "使ってよい事実は、下の「要約」と「注意点」に書かれていることだけです。誇張や断定（最高、必見など）は避けてください。\n"
        "絵文字、ハッシュタグ、URL、@ は入れないでください。道の名前と区間は別の行に出すので、繰り返さなくて構いません。\n"
        f"x_line: 全角 {x_chars} 字以内（厳守）。1〜2 文。体言止めを使ってよい。景色や走りの魅力に、必要なら注意を一言。\n"
        "threads_line: 全角 100 字以内。です・ます調。景色や走りの魅力と、必要なら注意を一言（「〜にご注意を」で結んでよい）。\n\n"
        f"道: {road['name']}（{road.get('prefecture', '')}）\n"
        f"要約: {road.get('summary', '')}\n"
        f"注意点: {(road.get('cautions') or '')[:300]}\n"
        f"季節の注意: {_caution_hint(road, month) or 'なし'}\n"
    )
    body = {"contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": 0.4, "maxOutputTokens": 1024,
                                 "response_mime_type": "application/json", "response_schema": LINE_SCHEMA,
                                 "thinkingConfig": {"thinkingLevel": "minimal"}}}
    try:
        data = request(f"{GEMINI_API}/models/{model}:generateContent", method="POST", body=body,
                       headers={"x-goog-api-key": api_key}, retries=2, timeout=120)
        text = "".join(p.get("text", "") for p in data["candidates"][0]["content"]["parts"])
        d = json.loads(text)
    except Exception:
        return None
    xl, tl = d.get("x_line", "").strip(), d.get("threads_line", "").strip()
    bad = re.compile(r"https?://|#|＃|@|＠")
    if not xl or not tl or bad.search(xl + tl) or len(xl) > x_chars + 10 or len(tl) > 130:
        return None
    return xl, tl


POINTS_SCHEMA = {"type": "object", "properties": {"points": {"type": "array", "items": {"type": "string"}}},
                 "required": ["points"]}


def gemini_points(api_key: str, model: str, road: dict) -> list[str]:
    """動画のルートの場面に重ねる、道の魅力の短い語句（全角 10 字以内を 2 つ）。失敗したら空"""
    prompt = ("バイクで走って気持ちのいい道を紹介する短い動画に重ねる、道の魅力の見出しを 2 つ作ってください。\n"
              "必ず 2 つ。それぞれ全角 4〜9 字の体言止めで、違う切り口にする（景色と走りなど）。"
              "例: 「迫力の岩肌」「妙義山を一望」「海沿いの快走路」「連続ワインディング」。\n"
              "使ってよい事実は下の要約に書かれていることだけ。誇張（最高、必見など）、絵文字、記号は入れない。\n\n"
              f"道: {road['name']}（{road.get('prefecture', '')}）\n要約: {road.get('summary', '')}\n")
    body = {"contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": 0.4, "maxOutputTokens": 256, "response_mime_type": "application/json",
                                 "response_schema": POINTS_SCHEMA, "thinkingConfig": {"thinkingLevel": "minimal"}}}
    try:
        data = request(f"{GEMINI_API}/models/{model}:generateContent", method="POST", body=body,
                       headers={"x-goog-api-key": api_key}, retries=2, timeout=60)
        pts = json.loads("".join(p.get("text", "") for p in data["candidates"][0]["content"]["parts"])).get("points", [])
    except Exception:
        return []
    return [p.strip() for p in pts if p and len(p.strip()) <= 12 and not re.search(r"[#＃@＠!！]|http", p)][:2]


def fallback_lines(road: dict) -> tuple[str, str]:
    s = first_sentence(road.get("summary", ""))
    return s, s


def display_name(name: str) -> str:
    """見出し用。「国道257号（恵那メロディーライン）」→「国道257号・恵那メロディーライン」（県名の括弧と重ねない）"""
    m = re.fullmatch(r"(.+?)（(.+?)）", name or "")
    if not m:
        return name or ""
    base, alias = m.group(1).strip(), m.group(2).strip()
    if "/" in alias or "／" in alias or len(alias) > 15:
        return base
    return f"{base}・{alias}"


def shorten(line: str) -> str:
    """説明の一文を一段短くする。読点があればそこで切る"""
    if len(line) <= 8:
        return ""
    first = first_sentence(line)
    if first and first != line and not line.endswith("…"):
        return first
    body = line.rstrip("…。")
    cut = body.rfind("、", 0, len(body) - 1)
    return (body[:cut] if cut >= 6 else body[:-2]) + "…"


def x_budget(video: dict, road: dict) -> int:
    """X の本文に、説明の一文として入れられる全角の文字数"""
    xt, _ = compose(video, road, "", "")
    return max(10, (X_LIMIT - x_weight(xt) - 1) // 2)


def compose(video: dict, road: dict, x_line: str, th_line: str) -> tuple[str, str]:
    name, pref = display_name(road["name"]), road.get("prefecture", "")
    head = f"【{name}（{pref}）】" if pref else f"【{name}】"
    span = f"{road.get('start_label', '')} 〜 {road.get('end_label', '')} {road.get('length_km')}km"
    score = f"絶景度 {float(road.get('scenery') or 0):.1f} ／ ワインディング {float(road.get('winding') or 0):.1f}"
    handle = first_handle(video.get("x", ""))
    who_x = f"@{handle}" if handle else short_channel(video.get("channel", ""))
    sp = short_pref(pref)
    tag_x = f"#絶景道 #ツーリング #{sp}ツーリング" if sp else "#絶景道 #ツーリング"
    tag_th = f"#絶景道 #{sp}ツーリング" if sp else "#絶景道 #ツーリング"

    def x_text(line: str) -> str:
        body = [head] + ([line] if line else []) + [span, "", score, "",
                f"{who_x} さんの新しい動画を参考に。", video["url"], "", tag_x]
        return "\n".join(body)

    # 長すぎたら説明の一文を詰め、それでも入らなければ説明を外す
    line = x_line
    while line and x_weight(x_text(line)) > X_LIMIT:
        line = shorten(line)
    xt = x_text(line)

    tt = "\n".join([head, th_line, span, "", score,
                    f"{short_channel(video.get('channel', ''))} さんの新しい動画を参考にしました。", video["url"], "",
                    THREADS_TAIL, "", tag_th])
    if len(tt) > THREADS_LIMIT:
        tt = tt.replace(th_line + "\n", "", 1)
    return xt, tt


MUSE_RESERVED = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "out", "muse", "reserved.json")


def muse_reserved(when: datetime) -> dict:
    """その日の 20:00 の主投稿（Muse 案）が使う道と都道府県（out/muse/reserved.json）"""
    try:
        with open(MUSE_RESERVED, encoding="utf-8") as f:
            return json.load(f).get(when.astimezone(JST).strftime("%Y-%m-%d"), {})
    except (OSError, ValueError):
        return {}


def post_time(now: datetime, index: int) -> datetime:
    """朝の実行なら当日 12:00、昼以降なら翌日 12:00。2 本目以降は 1 時間ずつずらす"""
    now = now.astimezone(JST)
    day = now.date() if now.hour < POST_HOUR - 1 else now.date() + timedelta(days=1)
    return datetime(day.year, day.month, day.day, POST_HOUR, 0, tzinfo=JST) + timedelta(hours=index)


# ---------------------------------------------------------------- PostEverywhere

def pe_get(key: str, path: str, params: dict | None = None) -> dict:
    return request(f"{PE_API}{path}", params=params, headers={"Authorization": f"Bearer {key}"}, retries=2, timeout=30)


def pe_post(key: str, path: str, body: dict) -> dict:
    # 作成は再試行しない（同じ下書きが二重にできるのを避ける）
    return request(f"{PE_API}{path}", method="POST", body=body,
                   headers={"Authorization": f"Bearer {key}"}, retries=0, timeout=60)


def posted_names(key: str) -> set[str] | None:
    """予約・公開済みの投稿の見出し（【道の名前（県）】）から、紹介済みの道の名前を集める"""
    names, ok = set(), False
    for status in ("scheduled", "published", "draft"):
        try:
            d = pe_get(key, "/posts", {"status": status, "limit": 100})
        except HTTPError:
            continue
        ok = True
        data = d.get("data", d)
        items = data.get("posts", data) if isinstance(data, dict) else data
        for p in items or []:
            if not isinstance(p, dict):
                continue
            for m in re.finditer(r"【(.+?)】", p.get("content") or ""):
                names.add(core_name(re.sub(r"[・（(].*$", "", m.group(1))))
                names.add(core_name(m.group(1).split("（")[0]))
    return names if ok else None


def booked_prefs(key: str, when: datetime) -> set[str]:
    """when と同じ日（日本時間）に Instagram・Threads で予約済みの紹介投稿の都道府県。見出し【道の名前（県）】から取る"""
    try:
        d = pe_get(key, "/posts", {"status": "scheduled", "limit": 100})
    except HTTPError:
        return set()
    data = d.get("data", d)
    items = data.get("posts", data) if isinstance(data, dict) else data
    day, out = when.astimezone(JST).date(), set()
    for p in items or []:
        if not isinstance(p, dict) or not {ACCOUNTS["threads"], ACCOUNTS["instagram"]} & set(p.get("account_ids") or []):
            continue
        try:
            at = datetime.fromisoformat((p.get("scheduled_for") or "").replace("Z", "+00:00"))
        except ValueError:
            continue
        if at.tzinfo is None or at.astimezone(JST).date() != day:
            continue
        m = re.match(r"【.*（([^（）]+)）】", p.get("content") or "")
        if m:
            out |= pref_set(m.group(1))
    return out


def pe_upload(key: str, path: str, content_type: str, wait_s: int = 300) -> str:
    """ファイルを PostEverywhere に上げて media_id を返す（受け付け → 送信 → 完了 → 準備完了まで待つ）"""
    import urllib.request
    import uuid
    size = os.path.getsize(path)
    d = pe_post(key, "/media/upload", {"filename": os.path.basename(path), "content_type": content_type, "size": size})
    data = d.get("data") or d
    mid, url = data.get("media_id") or data.get("id"), data.get("upload_url")
    um = data.get("upload_method") or {}
    method = (um.get("method") or "PUT").upper() if isinstance(um, dict) else str(um).upper()
    headers = dict(um.get("headers") or {}) if isinstance(um, dict) else {}
    with open(path, "rb") as f:
        raw = f.read()
    if method == "POST":   # 画像: multipart の file 欄で送る
        bd = uuid.uuid4().hex
        body = (f"--{bd}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{os.path.basename(path)}\"\r\n"
                f"Content-Type: {content_type}\r\n\r\n").encode() + raw + f"\r\n--{bd}--\r\n".encode()
        headers = {k: v for k, v in headers.items() if k.lower() != "content-type"}
        headers["Content-Type"] = f"multipart/form-data; boundary={bd}"
    else:
        body = raw
        headers.setdefault("Content-Type", content_type)
    headers.setdefault("User-Agent", "zekkeido-seedpipeline/1.0")   # 送信先は Python 標準の名乗りを拒否する
    req = urllib.request.Request(url, data=body, method=method, headers=headers)
    urllib.request.urlopen(req, timeout=300).read()
    pe_post(key, f"/media/{mid}/complete", {})
    t0 = time.time()
    while time.time() - t0 < wait_s:
        st = (pe_get(key, f"/media/{mid}").get("data") or {})
        if (st.get("media_status") or st.get("status")) == "ready":
            return str(mid)
        if (st.get("media_status") or "") == "failed":
            raise HTTPError(0, f"メディアの処理に失敗しました: {json.dumps(st, ensure_ascii=False)[:200]}")
        time.sleep(5)
    raise HTTPError(0, "メディアの準備が時間内に終わりませんでした")


def instagram_caption(video: dict, road: dict, th_line: str) -> str:
    name, pref = display_name(road["name"]), road.get("prefecture", "")
    sp = short_pref(pref)
    ch = short_channel(video.get("channel", ""))
    tags = ["#絶景道", "#バイク", "#ツーリング", f"#{sp}ツーリング" if sp else "", "#ツーリングスポット", "#バイク好きと繋がりたい"]
    return "\n".join([
        f"【{name}（{pref}）】" if pref else f"【{name}】", th_line,
        f"{road.get('start_label', '')} 〜 {road.get('end_label', '')} {road.get('length_km')}km", "",
        f"絶景度 {float(road.get('scenery') or 0):.1f} ／ ワインディング {float(road.get('winding') or 0):.1f}",
        f"{ch} さんの YouTube 動画を参考にしました。", "",
        "立ち寄りスポット、Googleマップへの書き出し、他のライダーの評価は「絶景道」で。",
        "全国3,000本以上。iPhone・無料。アプリはプロフィールのリンクから。", "",
        " ".join(t for t in tags if t)])


def create_reel(key: str, caption: str, media_id: str, when: datetime) -> str:
    body = {"content": caption, "account_ids": [ACCOUNTS["instagram"]], "media_ids": [media_id],
            "scheduled_for": when.isoformat(), "timezone": "Asia/Tokyo",
            "platform_content": {"instagram": {"content": caption, "contentType": "Reels"}}}
    d = pe_post(key, "/posts", body)
    data = d.get("data") or d
    pid = data.get("id") or data.get("post_id") or (data.get("post") or {}).get("id")
    if not pid:
        raise HTTPError(0, f"投稿の ID が応答にありません: {json.dumps(d, ensure_ascii=False)[:300]}")
    return str(pid)


def create_post(key: str, x_text: str, th_text: str, when: datetime, draft: bool = False,
                media_ids: list[str] | None = None) -> str:
    """予約投稿を作る。draft=True なら承認待ちの下書き（承認すると、その時刻で予約に変わる）"""
    body = {
        "content": x_text,
        "account_ids": [ACCOUNTS["x"], ACCOUNTS["threads"]],
        "scheduled_for": when.isoformat(),
        "timezone": "Asia/Tokyo",
        "platform_content": {
            "x": {"content": x_text, "settings": {"firstComment": X_FIRST_COMMENT}},
            "threads": {"content": th_text, "settings": {"topicTag": "ツーリング", "linkAttachment": APP_URL}},
        },
    }
    if media_ids:
        body["media_ids"] = media_ids
        # 画像を付けるとリンクカードは使えない（文字だけの投稿のための設定）ので、App Store の URL を本文に入れる
        body["platform_content"]["threads"]["settings"].pop("linkAttachment", None)
        th = body["platform_content"]["threads"]["content"]
        if APP_URL not in th:
            body["platform_content"]["threads"]["content"] = th.replace(THREADS_TAIL, THREADS_TAIL + "\n" + APP_URL)
    if draft:
        body.update({"draft": True, "request_approval": True})
    d = pe_post(key, "/posts", body)
    data = d.get("data") or d
    pid = data.get("id") or data.get("post_id") or (data.get("post") or {}).get("id")
    if not pid:
        raise HTTPError(0, f"投稿の ID が応答にありません: {json.dumps(d, ensure_ascii=False)[:300]}")
    return str(pid)


# ---------------------------------------------------------------- 記録

def ledger(db: sqlite3.Connection) -> None:
    db.execute("""create table if not exists social_drafts (
        road_id integer, video_id text, pe_post_id text, scheduled_for text,
        x_text text, threads_text text, created_at text default (datetime('now')),
        primary key (road_id, video_id))""")
    cols = {r[1] for r in db.execute("pragma table_info(social_drafts)")}
    for c in ("layout", "reel_variant", "ig_post_id", "card_path", "reel_path"):
        if c not in cols:
            db.execute(f"alter table social_drafts add column {c} text")


def drafted_roads(db: sqlite3.Connection, days: int = REPOST_DAYS) -> set[int]:
    return {r[0] for r in db.execute(
        "select road_id from social_drafts where created_at >= datetime('now', ?)", (f"-{days} days",))}


def latest_news(out_dir: str) -> str | None:
    files = sorted(glob.glob(os.path.join(out_dir, "*_news.json")))
    return files[-1] if files else None


# ---------------------------------------------------------------- 画像と動画

def make_media(db, video: dict, road: dict, line: str, now: datetime, log,
               points: list[str] | None = None) -> tuple[str, str, str, str]:
    """紹介カードと Reels 用の動画を作る。失敗しても投稿は止めない（文字だけで出す）"""
    try:
        from . import creative
    except Exception as e:   # 画像ライブラリが無いなど
        log(f"  画像と動画は作りません（{str(e)[:80]}）")
        return "", "", "", ""
    out_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "out", "daily", "media")
    stem = os.path.join(out_dir, f"{now.astimezone(JST):%Y%m%d}_{road['id']}")
    layout = variant = card_path = reel_path = ""
    try:
        data = creative.gather(db, road["id"])
        if not data["coords"]:
            raise ValueError("形状がありません")
        card_path = stem + "_card.jpg"
        layout = creative.card(data, line, card_path)
        n_reels = db.execute("select count(*) from social_drafts where reel_variant is not null and reel_variant != ''").fetchone()[0]
        variant = creative.REEL_VARIANTS[n_reels % len(creative.REEL_VARIANTS)]   # 版を交互にして反応を比べる
        reel_path = stem + f"_reel_{variant}.mp4"
        creative.reel(data, line, short_channel(video.get("channel", "")), reel_path, variant=variant, points=points)
        log(f"  画像（{layout}）と動画（{variant}）を作成しました" + (f"・魅力: {'／'.join(points)}" if points else ""))
    except Exception as e:
        log(f"  画像・動画の作成に失敗しました（文字だけで投稿します）: {str(e)[:160]}")
        if card_path and not os.path.exists(card_path):
            card_path, layout = "", ""
        if reel_path and not os.path.exists(reel_path):
            reel_path, variant = "", ""
    return layout, variant, card_path, reel_path


# ---------------------------------------------------------------- 本体

def run(db_path: str, news_path: str, pe_key: str | None, gemini_key: str | None, model: str,
        max_n: int = MAX_PER_RUN, dry_run: bool = False, now: datetime | None = None,
        report_dir: str | None = None, log=print, draft: bool = False, pause_file: str | None = None,
        first_at: datetime | None = None, media: bool = True) -> int:
    now = now or datetime.now(JST)
    if pause_file and os.path.exists(pause_file):
        log(f"紹介投稿は一時停止中です（{pause_file} があります）。何もしません。")
        return 0
    kind = "承認待ちの下書き" if draft else "予約投稿"
    with open(news_path, encoding="utf-8") as f:
        news = json.load(f)
    db = sqlite3.connect(db_path, timeout=120)
    ledger(db)

    posted = posted_names(pe_key) if pe_key else None
    if posted is None:
        log("PostEverywhere の投稿一覧を確認できませんでした。手元の記録だけで重複を確かめます。")
        posted = set()
    day_at = first_at or post_time(now, 0)
    reserved = dict(muse_reserved(day_at))
    if pe_key:   # 18:00 などの予約済みの紹介とも、同じ日に同じ県を重ねない
        reserved["prefs"] = sorted(set(reserved.get("prefs", [])) | booked_prefs(pe_key, day_at))
    picks = pick(news, posted, drafted_roads(db), max_n, reserved=reserved)
    if not picks:
        log("紹介する道はありません（基準に合う新着が無い、または紹介済み）。")
        return 0

    used_slots = {r[0] for r in db.execute("select scheduled_for from social_drafts where scheduled_for >= ?",
                                           (now.astimezone(JST).isoformat(),))}
    lines_md = [f"# 紹介投稿（{kind}） {now.astimezone(JST):%Y-%m-%d %H:%M}", ""]
    made = 0
    for i, (video, road) in enumerate(picks):
        gl = gemini_lines(gemini_key, model, road, now.month, x_budget(video, road)) if gemini_key else None
        xl, tl = gl or fallback_lines(road)
        xt, tt = compose(video, road, xl, tl)
        when = (first_at.astimezone(JST) + timedelta(hours=i)) if first_at else post_time(now, i)
        while when.isoformat() in used_slots:     # 前回の実行で同じ時刻に入れた投稿と重ねない
            when += timedelta(hours=1)
        used_slots.add(when.isoformat())
        log(f"候補: {road['name']}（{road.get('prefecture', '')}）/ {short_channel(video.get('channel', ''))} / "
            f"X {x_weight(xt)}/{X_LIMIT}・Threads {len(tt)}/{THREADS_LIMIT} / 公開 {when:%m/%d %H:%M}"
            + ("" if gl else "（説明は要約から作成）"))
        pid, ig_pid, layout, variant, card_path, reel_path = "", "", "", "", "", ""
        if media:
            pts = gemini_points(gemini_key, model, road) if gemini_key else []
            layout, variant, card_path, reel_path = make_media(db, video, road, xl, now, log, pts)
        if dry_run or not pe_key:
            log("  確認のみ（PostEverywhere には登録していません）")
        else:
            mids = []
            if card_path:
                try:
                    mids = [pe_upload(pe_key, card_path, "image/jpeg")]
                except Exception as e:
                    log(f"  画像の送信に失敗しました（文字だけで投稿します）: {str(e)[:160]}")
            try:
                pid = create_post(pe_key, xt, tt, when, draft=draft, media_ids=mids)
            except HTTPError as e:
                log(f"  {kind}の作成に失敗しました: {str(e)[:200]}")
                continue
            if reel_path and not draft:
                try:
                    vid = pe_upload(pe_key, reel_path, "video/mp4")
                    ig_pid = create_reel(pe_key, instagram_caption(video, road, tl), vid, when)
                    log(f"  Instagram の Reels も予約しました（{variant}）: {ig_pid}")
                except Exception as e:
                    log(f"  Instagram の Reels の予約に失敗しました: {str(e)[:200]}")
            db.execute("insert or replace into social_drafts(road_id, video_id, pe_post_id, scheduled_for, x_text, threads_text,"
                       " layout, reel_variant, ig_post_id, card_path, reel_path) values (?,?,?,?,?,?,?,?,?,?,?)",
                       (road["id"], video["video_id"], pid, when.isoformat(), xt, tt, layout, variant, ig_pid,
                        card_path, reel_path))
            db.commit()
            made += 1
            log(f"  {kind}を作成しました（{when:%m/%d %H:%M} 公開"
                + (f"・画像 {layout}" if mids else "・文字のみ")
                + ("。PostEverywhere の Approvals で承認してください" if draft else "") + f"）: {pid}")
        lines_md += [f"## {road['name']}（{road.get('prefecture', '')}）", "",
                     f"- 動画: {video.get('title', '')}（{video.get('channel', '')}）",
                     f"- 公開: {when:%Y-%m-%d %H:%M}（{kind}）", f"- 投稿 ID: {pid or '（未登録）'}",
                     f"- 画像: {card_path or 'なし'}（{layout or '-'}）", f"- 動画: {reel_path or 'なし'}（{variant or '-'}）",
                     f"- Instagram: {ig_pid or '（未登録）'}", "",
                     "### X", "", "```", xt, "```", "", "### Threads", "", "```", tt, "```", ""]
    if report_dir:
        os.makedirs(report_dir, exist_ok=True)
        path = os.path.join(report_dir, f"{now.astimezone(JST):%Y%m%d_%H%M}_social.md")
        with open(path, "w", encoding="utf-8") as f:
            f.write("\n".join(lines_md))
        log(f"文面の控え → {path}")
    log(f"{kind} {made} 本を作成しました。" if not dry_run else f"候補 {len(picks)} 本（確認のみ）。")
    return 0
