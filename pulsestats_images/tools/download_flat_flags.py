#!/usr/bin/env python3
"""
Optional: download FLAT rectangular flags (the bundled ones are the 'waving' emoji style).
Needs internet access; run it on your own machine:   python tools/download_flat_flags.py
PNG (160px wide) comes from flagcdn.com, SVG from the MIT-licensed flag-icons project (via jsDelivr).
A few special codes (ac, cp, dg, ea, ic, ta) don't exist there; they are listed at the end and you can keep the bundled ones.
NOTE: written without being able to test it (the sandbox I built it in has no internet).
"""
import json, pathlib, time, urllib.request, urllib.error

ROOT = pathlib.Path(__file__).resolve().parent.parent
SOURCES = [("png", "https://flagcdn.com/w160/{code}.png"),
           ("svg", "https://cdn.jsdelivr.net/gh/lipis/flag-icons/flags/4x3/{code}.svg")]

def fetch(url):
    request = urllib.request.Request(url, headers={"User-Agent": "pulsestats-flag-downloader"})
    with urllib.request.urlopen(request, timeout=20) as response:
        return response.read()

def main():
    countries = json.loads((ROOT / "countries.json").read_text(encoding="utf-8"))
    failed = []
    for kind, template in SOURCES:
        folder = ROOT / "flags_flat" / kind
        folder.mkdir(parents=True, exist_ok=True)
        for country in countries:
            code = country["code"]
            target = folder / f"{code}.{kind}"
            if target.exists():
                continue
            try:
                target.write_bytes(fetch(template.format(code=code)))
            except (urllib.error.URLError, OSError) as error:
                failed.append(f"{kind}/{code}: {error}")
            time.sleep(0.05)
    print("done.", len(failed), "failed")
    for line in failed:
        print("  ", line)

if __name__ == "__main__":
    main()
