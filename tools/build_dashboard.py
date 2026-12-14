#!/usr/bin/env python3
"""Build the dashboard data files from the daily CTEE JSON files.

Reads  ctee-paper-daily/data/YYYY-MM-DD.json
Writes dashboard/data/latest.json       newest day: all A1 articles, first 3 of every other page
       dashboard/data/dates.json        every available date with its article counts
       dashboard/data/index/YYYY-MM.json  one search shard per month

Run from the repository root:  python3 tools/build_dashboard.py
It only reads the daily files and rewrites dashboard/data, so it is safe to run again.
Add it to the daily publish step right after the new day's JSON is written.

    python3 tools/build_dashboard.py --check
only checks that dashboard/data/latest.json is for the newest daily file that has
articles, and exits with status 1 if the dashboard is behind.
"""
from __future__ import annotations

import argparse
import json
import re
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

TOP_N = 3                 # articles per page on the home page (A1 shows all)
HEADLINE_PAGE = "A1"
SUMMARY_CHARS = 120       # summary length kept in the search index
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
# Stock or ETF codes written in brackets, e.g. 華固建設(2548), 元大台灣50(0050), 00937B
CODE_RE = re.compile(r"[（(]\s*(\d{4,6}[A-Z]?)\s*[)）]")


def page_sort_key(page: str):
    m = re.match(r"([A-Z]+)(\d+)", page or "")
    return (m.group(1), int(m.group(2))) if m else ("ZZ", 999)


def clean(text: str | None) -> str:
    text = (text or "").replace("　", " ")
    text = re.sub(r"\s+", " ", text).strip()
    return re.sub(r"\s*\.\.\.$", "", text)


def codes_in(*texts: str) -> list[str]:
    found: list[str] = []
    for t in texts:
        for c in CODE_RE.findall(t or ""):
            if c not in found:
                found.append(c)
    return found


def load_day(path: Path) -> dict:
    raw = json.loads(path.read_text(encoding="utf-8"))
    date = raw.get("date") or path.stem
    diag = raw.get("diagnostics") or {}
    inferred = {a.get("serial") for a in diag.get("inferred_page_articles") or []}

    articles = []
    seen = set()
    for page, items in (raw.get("pages") or {}).items():
        for a in items or []:
            serial = a.get("serial")
            if serial in seen:
                continue
            seen.add(serial)
            title, summary = clean(a.get("title")), clean(a.get("summary"))
            articles.append({
                "d": date,
                "p": page,
                "s": serial,
                "t": title,
                "m": summary[:SUMMARY_CHARS],
                "u": a.get("url") or "",
                "c": codes_in(title, summary),
                **({"f": "inferred"} if serial in inferred else {}),
            })
    for a in diag.get("unassigned_articles") or []:
        serial = a.get("serial")
        if serial in seen or not a.get("title"):
            continue
        seen.add(serial)
        title, summary = clean(a.get("title")), clean(a.get("summary"))
        articles.append({
            "d": date, "p": "", "s": serial, "t": title,
            "m": summary[:SUMMARY_CHARS], "u": a.get("url") or "",
            "c": codes_in(title, summary), "f": "unassigned",
        })

    articles.sort(key=lambda x: (page_sort_key(x["p"]) if x["p"] else ("ZZZ", 0), x["s"] or 0))
    return {"date": date, "articles": articles}


def build(root: Path) -> dict:
    src = root / "ctee-paper-daily" / "data"
    out = root / "dashboard" / "data"
    (out / "index").mkdir(parents=True, exist_ok=True)

    days = [load_day(p) for p in sorted(src.glob("*.json")) if DATE_RE.match(p.stem)]
    days = [d for d in days if d["articles"]]
    if not days:
        raise SystemExit(f"No daily JSON with articles found in {src}")

    months: dict[str, list] = defaultdict(list)
    dates = []
    for day in days:
        arts = day["articles"]
        months[day["date"][:7]].extend(arts)
        dates.append({
            "date": day["date"],
            "count": len(arts),
            "unassigned": sum(1 for a in arts if a.get("f") == "unassigned"),
        })

    # Month shards: remove shards whose month no longer has data
    keep = set()
    for month, arts in months.items():
        name = f"{month}.json"
        keep.add(name)
        write_json(out / "index" / name, {"month": month, "articles": arts})
    for old in (out / "index").glob("*.json"):
        if old.name not in keep:
            old.unlink()

    newest = days[-1]
    by_page: dict[str, list] = defaultdict(list)
    for a in newest["articles"]:
        by_page[a["p"] or "未分版"].append(a)
    pages = []
    for page in sorted((p for p in by_page if p != "未分版"), key=page_sort_key):
        items = by_page[page]
        pages.append({
            "page": page,
            "total": len(items),
            "articles": items if page == HEADLINE_PAGE else items[:TOP_N],
        })

    generated = datetime.now(timezone.utc).isoformat(timespec="seconds")
    write_json(out / "latest.json", {
        "date": newest["date"],
        "generated_at": generated,
        "headline_page": HEADLINE_PAGE,
        "top_n": TOP_N,
        "total": len(newest["articles"]),
        "unassigned": len(by_page.get("未分版", [])),
        "pages": pages,
    })
    write_json(out / "dates.json", {
        "generated_at": generated,
        "months": sorted(months),
        "dates": dates,
    })
    return {"days": len(days), "articles": sum(d["count"] for d in dates),
            "months": len(months), "latest": newest["date"]}


def newest_valid_date(root: Path) -> str | None:
    src = root / "ctee-paper-daily" / "data"
    for p in sorted(src.glob("*.json"), reverse=True):
        if DATE_RE.match(p.stem) and load_day(p)["articles"]:
            return p.stem
    return None


def check(root: Path) -> int:
    latest_path = root / "dashboard" / "data" / "latest.json"
    newest = newest_valid_date(root)
    shown = json.loads(latest_path.read_text(encoding="utf-8"))["date"] if latest_path.exists() else None
    ok = newest is not None and shown == newest
    print(json.dumps({"ok": ok, "latest_json_date": shown, "newest_daily_file": newest}, ensure_ascii=False))
    return 0 if ok else 1


def write_json(path: Path, data) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root", default=".", help="repository root (default: current folder)")
    ap.add_argument("--check", action="store_true",
                    help="only check that latest.json matches the newest daily file; exit 1 if not")
    args = ap.parse_args()
    root = Path(args.root).resolve()
    if args.check:
        raise SystemExit(check(root))
    result = build(root)
    print(json.dumps(result, ensure_ascii=False))
    raise SystemExit(check(root))
