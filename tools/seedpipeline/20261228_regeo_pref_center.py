#!/usr/bin/env python3
"""始点・終点が「県の中心（地名が見つからなかったときの結果）」になっている道を、新しいルールで引き直す（一回限り）。

  source ~/.zekkei_keys
  python3 20261228_regeo_pref_center.py --dry-run   対象の一覧だけ
  python3 20261228_regeo_pref_center.py             引き直す

新しいルール（seedpipeline/geo.py）: 県や国の中心だけの結果は使わず、ほかの県・隣の県で探し直す。
引き直しに失敗した道は、今の形のまま残して一覧に出す（アプリから消さないため）。
結果は out/20261228_regeo_report.md に書く。アプリへの反映は毎日の自動実行（書き出し → Supabase）で行われる。
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from seedpipeline.config import Config  # noqa: E402
from seedpipeline.geo import GeoError, build_geometry, coarse_address, haversine_m  # noqa: E402
from seedpipeline.http import HTTPError  # noqa: E402
from seedpipeline.pipeline import Pipeline  # noqa: E402

NEAR_M = 3000
# 地点名そのものが誤っていた道（週次レポートで判明）。名前を直してから引き直す
LABEL_FIX = {182: ("箱根峠", "湖尻峠")}   # 芦ノ湖スカイライン: 始点と終点が同じ料金所になっていた


def targets(db):
    centers = [(lng, lat) for lng, lat, addr in db.execute("select lng, lat, addr from geocache where lng is not null")
               if coarse_address(addr)]
    out = []
    for r in db.execute("select id, name, mentions, geom from roads where geo_status in ('ok','suspect') and geom is not null "
                        "order by mentions desc"):
        c = json.loads(r[3] or "[]")
        if not c:
            continue
        ends = [e for e, pt in (("始点", c[0]), ("終点", c[-1]))
                if any(haversine_m(tuple(pt), ce) < NEAR_M for ce in centers)]
        if ends or r[0] in LABEL_FIX:
            out.append((r[0], r[1], r[2], "・".join(ends) or "地点名"))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    p = Pipeline(Config())
    db = p.store.db
    ts = targets(db)
    print(f"対象 {len(ts)} 本")
    if args.dry_run:
        for t in ts[:40]:
            print(t)
        return

    for rid, (s, e) in LABEL_FIX.items():
        db.execute("update roads set start_label=?, end_label=? where id=?", (s, e, rid))
    db.commit()

    fixed, same, kept, calls = [], [], [], 0
    for rid, name, mentions, which in ts:
        r = p.store.road(rid)
        r["via_labels"] = json.loads(r["via_labels"] or "[]")
        old = json.loads(r["geom"])
        try:
            g = build_geometry(p.geo, r)
        except (GeoError, HTTPError) as ex:
            kept.append((name, mentions, which, str(ex)[:80]))
            print(f"  据え置き {name}: {ex}")
            continue
        finally:
            calls += p.geo.calls
            p.store.add_quota(geo_calls=p.geo.calls)
            p.geo.calls = 0
        moved = max(haversine_m(tuple(old[0]), tuple(g["coords"][0])), haversine_m(tuple(old[-1]), tuple(g["coords"][-1])))
        suspect, note = g.get("suspect"), ""
        if suspect and r["geo_status"] == "ok":
            # アプリに出ているのは ok の道だけ。端点が正しくなった結果、想定距離（動画から推定した概算）と
            # 合わなくなっただけなら公開を続け、一覧で確認する。それ以外は今の形のまま残す
            if suspect.startswith("距離が想定と合いません") and g["length_m"] <= 150_000 and moved > 1000:
                suspect, note = None, "想定距離と不一致（公開は継続）"
            else:
                kept.append((name, mentions, which, suspect[:80]))
                print(f"  据え置き {name}: {suspect}")
                continue
        p.store.save_geo(rid, g["coords"], g["length_m"], g["curviness"], None, suspect)
        row = (name, mentions, which, (r.get("length_m") or 0) / 1000, g["length_m"] / 1000, moved / 1000, suspect or note)
        (fixed if moved > 1000 else same).append(row)
        print(f"  {'更新' if moved > 1000 else '変化なし'} {name}: {row[3]:.1f} → {row[4]:.1f} km（端点の移動 {row[5]:.1f} km）")

    lines = ["# 県の中心になっていた始点・終点の引き直し（2026-12-28）", "",
             f"- 対象 {len(ts)} 本（始点か終点が、県や国の中心から {NEAR_M // 1000} km 以内）",
             f"- 形が変わった道: {len(fixed)} 本", f"- 変化なし（元から正しかった）: {len(same)} 本",
             f"- 引き直せず、今の形のまま残した道: {len(kept)} 本", f"- 地図サービスの呼び出し: {calls} 回", "",
             "## 形が変わった道", "", "| 道 | 言及 | 端点 | 距離（前 → 後） | 端点の移動 | 要確認 |", "|---|---|---|---|---|---|"]
    lines += [f"| {n} | {m} | {w} | {a:.1f} → {b:.1f} km | {mv:.1f} km | {s} |" for n, m, w, a, b, mv, s in fixed]
    lines += ["", "## 引き直せなかった道（今の形のまま）", "", "| 道 | 言及 | 端点 | 理由 |", "|---|---|---|---|"]
    lines += [f"| {n} | {m} | {w} | {e} |" for n, m, w, e in kept]
    out = os.path.join(HERE, "out", "20261228_regeo_report.md")
    open(out, "w", encoding="utf-8").write("\n".join(lines) + "\n")
    print(f"更新 {len(fixed)}・変化なし {len(same)}・据え置き {len(kept)}・呼び出し {calls} 回 → {out}")


if __name__ == "__main__":
    main()
