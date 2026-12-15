#!/usr/bin/env python3
"""建立儀表板的股票與 ETF 對照表：dashboard/data/securities.json。

資料來源都是金管會證期局／證交所公開資料（政府資料開放平臺）：
  - 上市公司基本資料  t187ap03_L.csv（公司代號、公司名稱、公司簡稱）
  - 上櫃公司基本資料  t187ap03_O.csv（同上）
  - 上市 ETF 基金基本資料彙總表  t187ap47_L.csv（基金代號、基金簡稱、基金中文名稱、經理公司總機）

ETF 的投信名稱：公開資料沒有「經理公司名稱」欄位，所以用「經理公司總機」把同一家投信的 ETF
分成一組，再取這組基金簡稱的共同開頭（例如「元大台灣50」「元大高股息」→「元大」）當投信簡稱。
開頭若多帶到「台灣」「美國」這類市場或主題字會去掉；只有一檔的投信取基金簡稱前兩字。
推得的名稱都標成 issuer_src = "derived"，可以用 dashboard/aliases.json 的 issuers 覆寫。

用法：
  python3 tools/build_securities.py               # 從網路下載三個 CSV
  python3 tools/build_securities.py --from-dir D  # 改讀 D 目錄下同名的 CSV（離線或測試用）
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import os
import sys
import urllib.request
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "dashboard" / "data" / "securities.json"
ALIASES = ROOT / "dashboard" / "aliases.json"
BASE = "https://mopsfin.twse.com.tw/opendata/"
SOURCES = {
    "listed": "t187ap03_L.csv",
    "otc": "t187ap03_O.csv",
    "etf_listed": "t187ap47_L.csv",
}
MARKET = {"listed": "上市", "otc": "上櫃"}


def decode(raw: bytes) -> str:
    for enc in ("utf-8-sig", "cp950", "big5"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    raise ValueError("無法判斷 CSV 編碼")


def load_rows(name: str, from_dir: Path | None) -> list[dict]:
    if from_dir:
        raw = (from_dir / name).read_bytes()
    else:
        req = urllib.request.Request(BASE + name, headers={"User-Agent": "ctee-dashboard/1.0"})
        with urllib.request.urlopen(req, timeout=60) as res:
            raw = res.read()
    rows = list(csv.DictReader(io.StringIO(decode(raw))))
    # 欄名去掉空白與 BOM，值去掉前後空白
    return [{(k or "").strip().lstrip("﻿"): (v or "").strip() for k, v in r.items()} for r in rows]


def common_prefix(names: list[str]) -> str:
    if not names:
        return ""
    p = os.path.commonprefix(names)
    # 不要把數字或英文代號的一半當成投信名稱
    while p and not ("一" <= p[-1] <= "鿿"):
        p = p[:-1]
    return p


# 共同開頭常會多帶到市場或主題字（例如「群益台灣精選高息」「群益台灣ESG低碳」→「群益台灣」），逐一去掉
TRAILING = ("台灣", "臺灣", "美國", "全球", "中國", "日本", "歐洲", "印度", "亞洲", "越南",
            "永續", "高股息", "科技", "半導體", "ESG", "精選", "優息", "智能")


def trim_label(label: str) -> str:
    changed = True
    while changed:
        changed = False
        for w in TRAILING:
            if label.endswith(w) and len(label) - len(w) >= 2:
                label, changed = label[: -len(w)], True
    return label


def build(from_dir: Path | None) -> dict:
    stocks, seen = [], set()
    counts = {}
    for key in ("listed", "otc"):
        rows = load_rows(SOURCES[key], from_dir)
        counts[key] = len(rows)
        for r in rows:
            code = r.get("公司代號", "")
            if not code or code in seen:
                continue
            seen.add(code)
            stocks.append({"c": code, "n": r.get("公司簡稱", ""), "f": r.get("公司名稱", ""), "m": MARKET[key]})

    rows = load_rows(SOURCES["etf_listed"], from_dir)
    counts["etf_listed"] = len(rows)
    etfs = []
    for r in rows:
        code = r.get("基金代號", "")
        if not code:
            continue
        etfs.append({"c": code, "n": r.get("基金簡稱", ""), "f": r.get("基金中文名稱", ""),
                     "_g": r.get("經理公司總機", "") or r.get("經理公司地址", "") or code})

    groups = defaultdict(list)
    for e in etfs:
        groups[e["_g"]].append(e)
    for members in groups.values():
        label = trim_label(common_prefix([e["n"] for e in members])) if len(members) > 1 else ""
        if len(label) < 2:
            label = members[0]["n"][:2]   # 只有一檔或沒有共同開頭：取基金簡稱前兩字
        for e in members:
            e["i"] = label

    overrides = {}
    if ALIASES.exists():
        overrides = json.loads(ALIASES.read_text(encoding="utf-8")).get("issuers", {})
    for e in etfs:
        e["i"] = overrides.get(e["c"], e["i"])
        e["is"] = "alias" if e["c"] in overrides else "derived"
        del e["_g"]

    stocks.sort(key=lambda s: s["c"])
    etfs.sort(key=lambda e: e["c"])
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "sources": [BASE + n for n in SOURCES.values()],
        "counts": {**counts, "stocks": len(stocks), "etfs": len(etfs)},
        "stocks": stocks,
        "etfs": etfs,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--from-dir", type=Path, help="改讀這個目錄下的 CSV，不連網路")
    args = ap.parse_args()
    data = build(args.from_dir)
    if data["counts"]["stocks"] == 0:
        print(json.dumps({"ok": False, "error": "沒有讀到任何股票"}, ensure_ascii=False))
        return 1
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(json.dumps({"ok": True, **data["counts"], "out": str(OUT.relative_to(ROOT))}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
