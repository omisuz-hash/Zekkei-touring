"""始点・終点が県の中心点に飛んだ道の引き直し（redraw）。

地図 API は、県境の先の地名を「大分県 阿蘇市一の宮」のように違う県で探すと、県の中心点を返すことがある。
2026-12-28 の修正より前に形を付けた道には、それが始点・終点として残っている。

- 対象は、過去の問い合わせの控え（geocache）から探す。費用はかからない
- 誤っていた側だけを、県を付けずに → 隣の県の順で探し直す
- 正しい側からの距離と経路の長さが想定に合うときだけ差し替える。合わなければ今の形のまま残す
- 直した座標は「留めた座標」として保存し、後の形状づけで元に戻らないようにする
"""
import json
import re
from .geo import (GeoError, build_geometry, clean_label, haversine_m, is_prefecture_only, _pref_core)
from .http import HTTPError

NEIGHBORS = {
    "北海道": "青森県", "青森県": "岩手県 秋田県 北海道", "岩手県": "青森県 秋田県 宮城県",
    "宮城県": "岩手県 秋田県 山形県 福島県", "秋田県": "青森県 岩手県 宮城県 山形県",
    "山形県": "秋田県 宮城県 福島県 新潟県", "福島県": "宮城県 山形県 新潟県 群馬県 栃木県 茨城県",
    "茨城県": "福島県 栃木県 埼玉県 千葉県", "栃木県": "福島県 群馬県 埼玉県 茨城県",
    "群馬県": "福島県 新潟県 長野県 埼玉県 栃木県", "埼玉県": "群馬県 栃木県 茨城県 千葉県 東京都 山梨県 長野県",
    "千葉県": "茨城県 埼玉県 東京都", "東京都": "埼玉県 千葉県 神奈川県 山梨県",
    "神奈川県": "東京都 山梨県 静岡県", "新潟県": "山形県 福島県 群馬県 長野県 富山県",
    "富山県": "新潟県 長野県 岐阜県 石川県", "石川県": "富山県 岐阜県 福井県",
    "福井県": "石川県 岐阜県 滋賀県 京都府", "山梨県": "東京都 神奈川県 静岡県 長野県 埼玉県",
    "長野県": "新潟県 群馬県 埼玉県 山梨県 静岡県 愛知県 岐阜県 富山県",
    "岐阜県": "富山県 石川県 福井県 滋賀県 三重県 愛知県 長野県", "静岡県": "神奈川県 山梨県 長野県 愛知県",
    "愛知県": "静岡県 長野県 岐阜県 三重県", "三重県": "愛知県 岐阜県 滋賀県 京都府 奈良県 和歌山県",
    "滋賀県": "福井県 岐阜県 三重県 京都府", "京都府": "福井県 滋賀県 三重県 奈良県 大阪府 兵庫県",
    "大阪府": "京都府 奈良県 和歌山県 兵庫県", "兵庫県": "京都府 大阪府 岡山県 鳥取県",
    "奈良県": "京都府 大阪府 和歌山県 三重県", "和歌山県": "大阪府 奈良県 三重県",
    "鳥取県": "兵庫県 岡山県 広島県 島根県", "島根県": "鳥取県 広島県 山口県",
    "岡山県": "兵庫県 鳥取県 広島県", "広島県": "岡山県 鳥取県 島根県 山口県 愛媛県", "山口県": "島根県 広島県 福岡県",
    "徳島県": "香川県 愛媛県 高知県", "香川県": "徳島県 愛媛県", "愛媛県": "香川県 徳島県 高知県 広島県",
    "高知県": "徳島県 愛媛県", "福岡県": "佐賀県 熊本県 大分県 山口県", "佐賀県": "福岡県 長崎県",
    "長崎県": "佐賀県", "熊本県": "福岡県 大分県 宮崎県 鹿児島県", "大分県": "福岡県 熊本県 宮崎県",
    "宮崎県": "大分県 熊本県 鹿児島県", "鹿児島県": "熊本県 宮崎県", "沖縄県": "",
}
MAX_KM_UNKNOWN = 100      # 想定距離が分からない道で許す、反対側の端からの直線距離
RATIO_MIN, RATIO_MAX = 0.5, 2.0  # 想定距離に対する経路の長さ。通常の要確認（0.4〜2.5）より厳しく見る


def _prefs(road: dict) -> list[str]:
    return [p for p in (road.get("prefecture") or "").replace("・", "/").replace("、", "/").split("/") if p]


def _label(road: dict, side: str) -> tuple[str, str]:
    label, inner = clean_label(road.get(f"{side}_label") or "")
    return label, (road.get(f"{side}_municipality") or "") or inner


def bad_ends(store, road: dict, provider: str = "GoogleGeo") -> list[str]:
    """県の中心点に解決されていた端を返す（"start" / "end"）。控えだけを見るので費用はかからない。
    当時の選び方と同じ順（市区町村つき → なし）にたどり、最初に採用された答えで判定する"""
    prefs = _prefs(road)
    out = []
    for side in ("start", "end"):
        if road.get(f"{side}_point"):
            continue
        label, muni = _label(road, side)
        for m in ([muni, ""] if muni else [""]):
            hit = store.geocache_get(f"{provider}|{prefs[0] if prefs else ''}{m} {label}".strip())
            if not hit or hit[0] is None:
                continue
            _, _, got, addr = hit
            same_pref = not prefs or not got or _pref_core(got) in [_pref_core(p) for p in prefs]
            if not same_pref and not (muni and muni in (addr or "")):
                continue
            if is_prefecture_only(addr):
                out.append(side)
            break
    return out


def _names_the_place(label: str, muni: str, addr: str) -> bool:
    """市区町村までしか分からなかった答えは、その市区町村を指す地点名のときだけ信用する"""
    m = re.search(r"([^都道府県市区町村\s、,]+)(市|区|町|村)$", (addr or "").strip())
    return not m or m.group(1) in label or m.group(1) in muni


def candidates(geo, road: dict, side: str):
    """探し直した候補を順に返す: 県を付けない → 同じ県・隣の県"""
    label, muni = _label(road, side)
    prefs = _prefs(road)
    near = list(dict.fromkeys(prefs + [n for p in prefs for n in NEIGHBORS.get(p, "").split()]))
    seen = set()
    for pref in [""] + [n for n in near if n != (prefs[0] if prefs else "")]:
        for m in ([muni, ""] if muni else [""]):
            r = geo.geocode(label, pref, m)
            addr = getattr(geo, "last_address", "") or ""
            if not r or is_prefecture_only(addr) or not _names_the_place(label, muni, addr):
                continue
            lng, lat, got = r
            if near and _pref_core(got) not in [_pref_core(n) for n in near]:
                continue
            key = (round(lng, 3), round(lat, 3))
            if key not in seen:
                seen.add(key)
                yield (lng, lat), addr


def redraw_one(geo, road: dict, bad: list[str]) -> tuple[dict | None, dict, str]:
    """(形状, 留める座標, 説明) を返す。直せなければ形状は None で、説明に理由が入る"""
    if len(bad) != 1:
        return None, {}, "始点と終点の両方が分からず、確かめる手がかりがありません"
    side = bad[0]
    other = "end" if side == "start" else "start"
    label, muni = _label(road, other)
    anchor = None
    if road.get(f"{other}_point"):
        anchor = tuple(json.loads(road[f"{other}_point"]))
    else:
        coords = json.loads(road["geom"])
        anchor = tuple(coords[-1] if other == "end" else coords[0])
    approx = float(road.get("approx_length_km") or 0)
    limit_km = approx * 1.3 if approx else MAX_KM_UNKNOWN
    why = "隣の県まで探しても地点が見つかりません"
    tried = 0
    for pt, addr in candidates(geo, road, side):
        far = haversine_m(anchor, pt) / 1000
        if far > limit_km or far < 0.3:
            why = f"見つかった地点が遠すぎるか近すぎます（{addr}・直線 {far:.0f} km）"
            continue
        if tried >= 2:  # 経路の問い合わせは 1 本の道につき 2 候補まで
            break
        tried += 1
        try:
            g = build_geometry(geo, {**road, f"{side}_point": json.dumps(pt)})
        except GeoError as e:
            why = str(e)
            continue
        km = g["length_m"] / 1000
        if g.get("suspect") or (approx and not RATIO_MIN <= km / approx <= RATIO_MAX) or (not approx and km > far * 3):
            why = f"引き直した長さが想定と合いません（経路 {km:.0f} km / 想定 {approx:.0f} km）"
            continue
        return g, {side: list(pt)}, addr
    return None, {}, why


def redraw(pipe, apply: bool = False, limit: int | None = None, log=print) -> dict:
    """公開対象（形状 ok）の道のうち、端が県の中心点に飛んだものを引き直す。apply=False なら対象の一覧だけ"""
    store = pipe.store
    targets = []
    for r in store.roads(geo_ok_only=True):
        bad = bad_ends(store, r)
        if bad:
            targets.append((r, bad))
    result = {"targets": targets, "fixed": [], "left": []}
    if not apply:
        return result
    for r, bad in targets[:limit]:
        road = {**r, "via_labels": json.loads(r["via_labels"] or "[]")}
        try:
            g, pins, note = redraw_one(pipe.geo, road, bad)
        except HTTPError as e:
            if e.status in (401, 402, 403, 429):
                log(f"!! 地図 API が使えないため中断します: {str(e)[:150]}")
                result["aborted"] = str(e)[:150]
                break
            g, pins, note = None, {}, str(e)[:150]
        finally:
            store.add_quota(geo_calls=getattr(pipe.geo, "calls", 0))
            pipe.geo.calls = 0
        if not g:
            result["left"].append((r, bad, note))
            log(f"据え置き: {r['name']}（{note}）")
            continue
        store.save_redraw(r["id"], pins.get("start"), pins.get("end"), g)
        result["fixed"].append((r, bad, note, g["length_m"]))
        log(f"引き直し: {r['name']} {(r['length_m'] or 0) / 1000:.1f} → {g['length_m'] / 1000:.1f} km（{note}）")
    return result


def report(result: dict, day: str) -> str:
    ja = {"start": "始点", "end": "終点"}
    def ends(r, bad):
        return "・".join(f"{ja[b]} {r[b + '_label']}" for b in bad)
    lines = [f"# 始点・終点の引き直し結果（{day}）", "",
             f"- 対象: {len(result['targets'])} 本", f"- 引き直した: {len(result['fixed'])} 本",
             f"- 据え置き（今の形のまま）: {len(result['left'])} 本"]
    if result.get("aborted"):
        lines.append(f"- **途中で中断**: {result['aborted']}")
    lines += ["", "## 引き直した道", "", "| id | 名前 | 言及 | 誤っていた端 | 見つかった場所 | 前 | 後 |", "|---|---|---|---|---|---|---|"]
    lines += [f"| {r['id']} | {r['name']} | {r['mentions']} | {ends(r, bad)} | {addr} | {(r['length_m'] or 0) / 1000:.1f} km | {L / 1000:.1f} km |"
              for r, bad, addr, L in result["fixed"]]
    lines += ["", "## 据え置いた道（手で直す候補）", "", "| id | 名前 | 言及 | 誤っている端 | 理由 |", "|---|---|---|---|---|"]
    lines += [f"| {r['id']} | {r['name']} | {r['mentions']} | {ends(r, bad)} | {why} |" for r, bad, why in result["left"]]
    return "\n".join(lines) + "\n"
