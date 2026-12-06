#!/usr/bin/env python3
"""Query endoflife.date (API v1) for the support state of products and versions.

Stdlib only. Subcommands:
  search <term>                     find product slugs (matches name, aliases, label)
  check  <product> [version ...]    status of specific versions (or all cycles if none given)
  check  -f FILE                    batch: one "product version" pair per line (# comments ok)

Exit codes (check): 0 all supported, 1 something security-only / EOL soon / discontinued,
2 something EOL, 3 lookup error (unknown product or version). Highest wins.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.error
import urllib.request
from datetime import date

API = "https://endoflife.date/api/v1"
UA = "eol-check-skill/1.0 (+https://endoflife.date)"

SEVERITY = {"supported": 0, "lts": 0, "security-only": 1, "eol-soon": 1,
            "discontinued": 1, "eol": 2, "unknown": 3}


def get(path: str):
    req = urllib.request.Request(f"{API}{path}", headers={"User-Agent": UA, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.load(r)["result"]
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise


_products_cache = None


def products():
    global _products_cache
    if _products_cache is None:
        _products_cache = get("/products") or []
    return _products_cache


def resolve_product(term: str):
    """Exact slug, then alias, then label (case-insensitive)."""
    t = term.strip().lower()
    for p in products():
        if p["name"] == t:
            return p["name"]
    for p in products():
        if t in [a.lower() for a in p.get("aliases", [])] or p["label"].lower() == t:
            return p["name"]
    return None


def search(term: str):
    t = term.lower()
    hits = []
    for p in products():
        hay = " ".join([p["name"], p["label"], *p.get("aliases", [])]).lower()
        if t in hay:
            hits.append(p)
    return hits


def norm_version(v: str) -> str:
    v = v.strip()
    v = re.sub(r"^(v|version\s*)", "", v, flags=re.I)
    return v.lower()


def match_cycle(releases, version: str):
    """Pick the release cycle a version belongs to: exact name/codename/label, else
    the longest cycle name that is a dotted/dashed prefix of the version."""
    v = norm_version(version)
    dashed = re.sub(r"\s+", "-", v)  # device cycles use slugs: "15 pro" -> "15-pro"
    for r in releases:
        keys = {str(r.get(k) or "").lower() for k in ("name", "codename", "label")}
        if v in keys or dashed in keys:
            return r
    best = None
    for r in releases:
        n = str(r["name"]).lower()
        if v.startswith(n) and (len(v) == len(n) or v[len(n)] in ".-+_ "):
            if best is None or len(n) > len(str(best["name"])):
                best = r
    if best is None:
        # Floating tag less specific than the cycles (redis "7" vs 7.0/7.2/7.4): it tracks the
        # newest matching cycle. Releases come newest-first from the API.
        for r in releases:
            if str(r["name"]).lower().startswith(v + "."):
                return dict(r, _floating=True)
    return best


def days_until(d: str | None):
    if not d:
        return None
    try:
        return (date.fromisoformat(d) - date.today()).days
    except ValueError:
        return None


def status_of(r, warn_days: int) -> str:
    if r.get("isEol"):
        return "eol"
    if r.get("isEoas"):
        return "security-only"
    left = days_until(r.get("eolFrom"))
    if left is not None and left <= warn_days:
        return "eol-soon"
    if r.get("isDiscontinued"):
        return "discontinued"  # hardware no longer sold, but still receiving support
    return "lts" if r.get("isLts") else "supported"


def summarise(product: str, r, version: str | None, warn_days: int, labels: dict):
    latest = (r.get("latest") or {}).get("name")
    st = status_of(r, warn_days)
    out = {
        "product": product,
        "version": version,
        "cycle": r["name"],
        "status": st,
        "releaseDate": r.get("releaseDate"),
        "isLts": r.get("isLts"),
        "eoasFrom": r.get("eoasFrom"),
        "eolFrom": r.get("eolFrom"),
        "daysUntilEol": days_until(r.get("eolFrom")),
        "discontinuedFrom": r.get("discontinuedFrom"),
        "latest": latest,
        # Only a version more specific than its cycle (3.9.18 in 3.9) can be behind a patch;
        # a bare cycle, codename or floating tag can't.
        "behindLatestPatch": bool(version and latest
                                   and norm_version(version).startswith(str(r["name"]).lower() + ".")
                                   and norm_version(version) != latest.lower()),
        "floatingTag": bool(r.get("_floating")),
        "labels": labels,
        "link": f"https://endoflife.date/{product}",
    }
    return out


def check(items, warn_days: int):
    results = []
    cache = {}
    for prod_term, version in items:
        slug = resolve_product(prod_term)
        if not slug:
            hits = [p["name"] for p in search(prod_term)][:8]
            results.append({"product": prod_term, "version": version, "status": "unknown",
                            "error": "unknown product", "suggestions": hits})
            continue
        if slug not in cache:
            cache[slug] = get(f"/products/{slug}")
        data = cache[slug]
        releases = data.get("releases", [])
        labels = data.get("labels", {})
        if version is None:
            for r in releases:
                results.append(summarise(slug, r, None, warn_days, labels))
            continue
        r = match_cycle(releases, version)
        if not r:
            results.append({"product": slug, "version": version, "status": "unknown",
                            "error": "no matching release cycle",
                            "cycles": [x["name"] for x in releases][:15]})
            continue
        results.append(summarise(slug, r, version, warn_days, labels))
    return results


def fmt_table(results):
    cols = ["product", "version", "cycle", "status", "eoasFrom", "eolFrom", "latest", "note"]
    rows = []
    for x in results:
        note = ""
        if x.get("error"):
            extra = x.get("suggestions") or x.get("cycles") or []
            note = x["error"] + (f" (try: {', '.join(extra)})" if extra else "")
        else:
            bits = []
            d = x.get("daysUntilEol")
            if d is not None:
                bits.append(f"{abs(d)}d {'ago' if d < 0 else 'left'}")
            if x.get("floatingTag"):
                bits.append(f"floating tag, assumed newest {x['cycle']}")
            if x.get("isLts"):
                bits.append("LTS")
            if x.get("discontinuedFrom"):
                bits.append(f"discontinued {x['discontinuedFrom']}")
            if x.get("behindLatestPatch"):
                bits.append("behind latest patch")
            note = ", ".join(bits)
        rows.append([str(x.get(c) if x.get(c) is not None else "-") if c != "note" else note for c in cols])
    widths = [max(len(c), *(len(r[i]) for r in rows)) for i, c in enumerate(cols)] if rows else [len(c) for c in cols]
    line = lambda r: "  ".join(v.ljust(widths[i]) for i, v in enumerate(r)).rstrip()
    print(line(cols))
    print(line(["-" * w for w in widths]))
    for r in rows:
        print(line(r))


def parse_file(path: str):
    items = []
    fh = sys.stdin if path == "-" else open(path)
    for raw in fh:
        s = raw.split("#", 1)[0].strip()
        if not s:
            continue
        parts = s.split()
        items.append((parts[0], parts[1] if len(parts) > 1 else None))
    return items


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("search")
    s.add_argument("term")
    s.add_argument("--json", action="store_true")
    c = sub.add_parser("check")
    c.add_argument("product", nargs="?")
    c.add_argument("versions", nargs="*")
    c.add_argument("-f", "--file", help='file of "product version" lines, or - for stdin')
    c.add_argument("--warn-days", type=int, default=180, help="flag EOL within N days (default 180)")
    c.add_argument("--json", action="store_true")
    a = ap.parse_args()

    try:
        if a.cmd == "search":
            hits = search(a.term)
            if a.json:
                print(json.dumps(hits, indent=2))
            else:
                for p in hits:
                    al = f" (aliases: {', '.join(p['aliases'])})" if p.get("aliases") else ""
                    print(f"{p['name']:<28} {p['category']:<12} {p['label']}{al}")
                if not hits:
                    print("no matches", file=sys.stderr)
            return 0 if hits else 3

        if a.file:
            items = parse_file(a.file)
        elif a.product:
            items = [(a.product, v) for v in a.versions] or [(a.product, None)]
        else:
            ap.error("check needs a product or -f FILE")
        results = check(items, a.warn_days)
    except urllib.error.URLError as e:
        print(f"endoflife.date request failed: {e}", file=sys.stderr)
        return 3

    if a.json:
        print(json.dumps(results, indent=2))
    else:
        fmt_table(results)
    return max((SEVERITY.get(x["status"], 3) for x in results), default=0)


if __name__ == "__main__":
    sys.exit(main())
