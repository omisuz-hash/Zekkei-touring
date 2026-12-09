#!/usr/bin/env python3
"""YouTube の概要欄から SNS アカウントとメールを拾う（標準ライブラリのみ）。

  source ~/.zekkei_keys
  python3 20261209_sns_contacts.py 20261209_sns_targets.txt out/20261209_sns_contacts.csv

対象の一覧は「チャンネルID<TAB>順位<TAB>チャンネル名」のタブ区切り。
API は channels.list を 50 件ずつ呼ぶ（60 件で 2 ユニット）。
概要欄の本文もそのまま CSV に残す。正規表現で拾えなかった分を後から人が読めるようにするため。
"""
import csv
import json
import os
import re
import sys
import urllib.parse
import urllib.request

API = "https://www.googleapis.com/youtube/v3/channels"


def fetch(ids: list[str], key: str) -> dict:
    url = API + "?" + urllib.parse.urlencode({
        "part": "snippet,brandingSettings,statistics",
        "id": ",".join(ids),
        "key": key,
    })
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read().decode("utf-8", "ignore"))


PAT = {
    "X": [r"(?:x|twitter)\.com/(?:#!/)?@?([A-Za-z0-9_]{1,15})",
          r"(?:^|[\s（(【])(?:X|Twitter|ツイッター)\s*[:：]?\s*@([A-Za-z0-9_]{1,15})"],
    "Threads": [r"threads\.(?:net|com)/@?([A-Za-z0-9_.]{1,30})"],
    "Instagram": [r"instagram\.com/([A-Za-z0-9_.]{1,30})",
                  r"(?:^|[\s（(【])(?:Instagram|インスタ(?:グラム)?|IG)\s*[:：]?\s*@([A-Za-z0-9_.]{2,30})"],
}
MAIL = r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"
SKIP = {"share", "intent", "home", "explore", "p", "reel", "reels", "stories", "accounts", "i", "privacy"}


def grab(text: str) -> dict:
    out = {}
    for name, pats in PAT.items():
        seen = []
        for p in pats:
            for m in re.finditer(p, text, re.IGNORECASE | re.MULTILINE):
                v = m.group(1).strip(" ._/")
                if v and v.lower() not in SKIP and v not in seen:
                    seen.append(v)
        out[name] = " / ".join(seen[:3])
    mails = []
    for m in re.finditer(MAIL, text):
        if m.group(0) not in mails:
            mails.append(m.group(0))
    out["メール"] = " / ".join(mails[:2])
    return out


def main() -> int:
    key = os.environ.get("YOUTUBE_API_KEY", "").strip()
    if not key:
        sys.exit("環境変数 YOUTUBE_API_KEY が未設定です。先に  source ~/.zekkei_keys  を実行してください。")
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    targets = []
    with open(sys.argv[1], encoding="utf-8") as f:
        for line in f:
            parts = line.rstrip("\n").split("\t")
            if parts and parts[0].startswith("UC"):
                targets.append(parts)
    if not targets:
        sys.exit("対象が読み取れませんでした")

    info = {}
    for i in range(0, len(targets), 50):
        chunk = [t[0] for t in targets[i:i + 50]]
        data = fetch(chunk, key)
        for it in data.get("items", []):
            info[it["id"]] = it
        print(f"取得 {min(i + 50, len(targets))}/{len(targets)} 件")

    os.makedirs(os.path.dirname(sys.argv[2]) or ".", exist_ok=True)
    hit = 0
    with open(sys.argv[2], "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["順位", "チャンネル名", "チャンネルID", "X", "Threads", "Instagram", "メール", "概要欄"])
        for t in targets:
            cid = t[0]
            rank = t[1] if len(t) > 1 else ""
            name = t[2] if len(t) > 2 else ""
            it = info.get(cid)
            if not it:
                w.writerow([rank, name, cid, "", "", "", "", "(API が返さず)"])
                continue
            sn = it.get("snippet", {})
            bs = it.get("brandingSettings", {}).get("channel", {})
            desc = "\n".join(x for x in [sn.get("description", ""), bs.get("description", "")] if x)
            # 同じ本文が二重に入ることがあるので畳む
            half = len(desc) // 2
            if half and desc[:half] == desc[half + 1:]:
                desc = desc[:half]
            g = grab(desc)
            if g["X"] or g["Threads"] or g["Instagram"] or g["メール"]:
                hit += 1
            w.writerow([rank, name or sn.get("title", ""), cid,
                        g["X"], g["Threads"], g["Instagram"], g["メール"],
                        desc.replace("\r", " ").replace("\n", " ⏎ ")])
    print(f"\n{len(targets)} 件中 {hit} 件から何らかの連絡先を抽出")
    print(f"CSV → {sys.argv[2]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
