#!/usr/bin/env python3
"""建立儀表板的股票與 ETF 對照表：dashboard/data/securities.json。

資料來源都是金管會證期局／證交所公開資料（政府資料開放平臺）：
  - 上市公司基本資料  t187ap03_L.csv（公司代號、公司名稱、公司簡稱）
  - 上櫃公司基本資料  t187ap03_O.csv（同上）
  - 上市 ETF 基金基本資料彙總表  t187ap47_L.csv（基金代號、基金簡稱、基金中文名稱）

ETF 的投信名稱：公開資料沒有「經理公司名稱」欄位，所以從基金簡稱的開頭推得（見 derive_issuers）。
推得的名稱都標成 issuer_src = "derived"，可以用 dashboard/aliases.json 的 issuers 覆寫。

公開資料偶爾仍列著已終止上市的代號（例如 008201 已於 2022-08-11 終止上市）。
dashboard/aliases.json 的 delisted 列出這些代號，建表時會排除。

用法：
  python3 tools/build_securities.py               # 從網路下載三個 CSV
  python3 tools/build_securities.py --from-dir D  # 改讀 D 目錄下同名的 CSV（離線或測試用）
  python3 tools/build_securities.py --relabel     # 不下載，只用現有 securities.json 重算投信名稱
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import sys
import urllib.request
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


# 基金簡稱開頭的類型字，不是投信名稱：「主動國泰動能高息」「期元大S&P原油」「平衡凱基雙核收息」
LEADING = ("主動", "期", "平衡")

# 推得的開頭不是投信全名時，換成全名。每一項都可從同檔的基金中文名稱看出：
# 「FT潔淨能源」→ 富蘭克林華美…、「FH香港」→ 復華…、「FB臺灣加權正2」→ 富邦…、
# 「主動施羅德AI台股」被截成「施羅」、「大華元宇宙」→ 大華銀…、「恒中國」「恒香港」→ 恒生…
BRANDS = {
    "FT": "富蘭克林華美",
    "FH": "復華",
    "FB": "富邦",
    "施羅": "施羅德",
    "大華": "大華銀",
    "恒中": "恒生",
    "恒香": "恒生",
}


def strip_leading(name: str) -> str:
    for w in LEADING:
        if name.startswith(w) and len(name) > len(w) + 1:
            return name[len(w):]
    return name


def derive_issuers(etfs: list[dict]) -> None:
    """用基金簡稱推投信名稱。

    公開資料沒有經理公司名稱，各家 ETF 簡稱都以投信品牌開頭（元大、富邦、第一金、華南永昌…）。
    做法：去掉「主動」「期」這類開頭後，取前兩字為起點，只要再多一個字時符合的檔數不變，就繼續加長；
    例如以「第一」開頭的都是「第一金」，就用「第一金」；「富邦」之後接什麼字都有，就停在「富邦」。
    """
    names = [strip_leading(e["n"]) for e in etfs]

    def count(prefix: str) -> int:
        return sum(1 for n in names if n.startswith(prefix))

    for e, n in zip(etfs, names):
        label = n[:2]
        base = count(label)
        while base > 1 and len(label) < len(n) and len(label) < 6:
            longer = n[: len(label) + 1]
            if not ("\u4e00" <= longer[-1] <= "\u9fff") or count(longer) != base:
                break
            label = longer
        e["i"] = BRANDS.get(label, label)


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
        etfs.append({"c": code, "n": r.get("基金簡稱", ""), "f": r.get("基金中文名稱", "")})

    stocks = drop_delisted(stocks, counts)
    etfs = drop_delisted(etfs, counts)
    derive_issuers(etfs)

    apply_overrides(etfs)

    stocks.sort(key=lambda s: s["c"])
    etfs.sort(key=lambda e: e["c"])
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "sources": [BASE + n for n in SOURCES.values()],
        "counts": {**counts, "stocks": len(stocks), "etfs": len(etfs)},
        "stocks": stocks,
        "etfs": etfs,
    }


def apply_overrides(etfs: list[dict]) -> None:
    overrides = {}
    if ALIASES.exists():
        overrides = json.loads(ALIASES.read_text(encoding="utf-8")).get("issuers", {})
    for e in etfs:
        e["i"] = overrides.get(e["c"], e["i"])
        e["is"] = "alias" if e["c"] in overrides else "derived"


def load_delisted() -> dict:
    if not ALIASES.exists():
        return {}
    return json.loads(ALIASES.read_text(encoding="utf-8")).get("delisted", {})


def drop_delisted(items: list[dict], counts: dict) -> list[dict]:
    gone = load_delisted()
    kept = [x for x in items if x["c"] not in gone]
    counts["delisted_removed"] = counts.get("delisted_removed", 0) + len(items) - len(kept)
    return kept


def relabel() -> dict:
    data = json.loads(OUT.read_text(encoding="utf-8"))
    counts = data["counts"]
    counts.pop("delisted_removed", None)
    data["stocks"] = drop_delisted(data["stocks"], counts)
    data["etfs"] = drop_delisted(data["etfs"], counts)
    counts["stocks"], counts["etfs"] = len(data["stocks"]), len(data["etfs"])
    derive_issuers(data["etfs"])
    apply_overrides(data["etfs"])
    return data


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--from-dir", type=Path, help="改讀這個目錄下的 CSV，不連網路")
    ap.add_argument("--relabel", action="store_true", help="不下載，只用現有 securities.json 重算投信名稱")
    args = ap.parse_args()
    data = relabel() if args.relabel else build(args.from_dir)
    if data["counts"]["stocks"] == 0:
        print(json.dumps({"ok": False, "error": "沒有讀到任何股票"}, ensure_ascii=False))
        return 1
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(json.dumps({"ok": True, **data["counts"], "out": str(OUT.relative_to(ROOT))}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
