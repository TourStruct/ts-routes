#!/usr/bin/env python3
"""Create config/regions/<id>.json for a new country or area.

    python scripts/new_region.py nz --country "New Zealand" --timezone Pacific/Auckland --currency NZD
    python scripts/new_region.py --search zealand

The download address of the map file is looked up in the public index of download.geofabrik.de,
so you do not have to find it by hand. Nothing is downloaded or deployed by this tool.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.request
import zoneinfo
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
INDEX_URL = "https://download.geofabrik.de/index-v1-nogeom.json"
USER_AGENT = "tourstruct-routes-new-region/1.0"
RESERVED = {"platform", "front", "admin"}
# The image of one Lambda function may be 10 GB. On Ireland, the built data was about 1.7 times the download.
LARGE_MB, TOO_LARGE_MB = 1500, 5000

TARIFFS = {
    "value_of_time_per_hour": None,
    "fuel": {"petrol_per_litre": None, "diesel_per_litre": None, "electricity_per_kwh": None},
    "consumption_per_100km": {"petrol": 7.5, "diesel": 6.0, "hybrid": 4.5, "electric": 17.0},
    "taxi": None,
}


def stop(message: str) -> None:
    sys.exit(f"ERROR: {message}")


def load_index() -> list[dict]:
    source = os.environ.get("TSROUTES_GEOFABRIK_INDEX", INDEX_URL)
    try:
        if source.startswith(("http://", "https://")):
            request = urllib.request.Request(source, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(request, timeout=60) as response:
                data = json.load(response)
        else:
            data = json.loads(Path(source).read_text())
    except Exception as error:  # noqa: BLE001 - any failure means the same thing to the user
        stop(f"The list of downloads could not be read from {source} ({error}). Check your internet connection, or give the address yourself with --pbf-url.")
    entries = []
    for feature in data["features"]:
        item = feature["properties"]
        pbf = item.get("urls", {}).get("pbf")
        if not pbf:
            continue
        codes = item.get("iso3166-1:alpha2") or sorted({code.split("-")[0] for code in item.get("iso3166-2", [])})
        name = item["name"]
        if "/" in name:  # a few entries, such as us/texas, have their id as their name
            name = name.split("/")[-1].replace("-", " ").title()
        entries.append({"id": item["id"], "name": name, "countries": codes, "pbf_url": pbf})
    return entries


def find(entries: list[dict], text: str, anywhere: bool = False) -> list[dict]:
    wanted = text.strip().lower()
    # The closest kind of match wins: the id, the full name, the last part of an id such as us/texas, then any part.
    tests = (
        lambda entry: wanted == entry["id"].lower(),
        lambda entry: wanted == entry["name"].lower(),
        lambda entry: wanted == entry["id"].lower().split("/")[-1],
        lambda entry: wanted in entry["name"].lower() or wanted in entry["id"].lower(),
    )
    for test in tests[-1:] if anywhere else tests:
        matches = [entry for entry in entries if test(entry)]
        if matches:
            return matches
    return []


def show(entries: list[dict]) -> None:
    print(f"  {'--country':<34} {'name':<38} codes")
    for entry in sorted(entries, key=lambda item: item["id"]):
        codes = ",".join(entry["countries"]) or "-"
        print(f"  {entry['id']:<34} {entry['name']:<38} {codes}")


def download_size_mb(url: str) -> float | None:
    try:
        request = urllib.request.Request(url, method="HEAD", headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(request, timeout=20) as response:
            return int(response.headers["Content-Length"]) / 1e6
    except Exception:  # noqa: BLE001 - the size is only a hint
        return None


def ask(question: str, default: str = "") -> str:
    hint = f" [{default}]" if default else ""
    try:
        answer = input(f"{question}{hint}: ").strip()
    except EOFError:
        answer = ""
    return answer or default


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("region", nargs="?", help="the new region id: 2 to 8 lowercase letters or digits, for example nz")
    parser.add_argument("--search", metavar="TEXT", help="only list the downloads whose name contains TEXT")
    parser.add_argument("--country", metavar="NAME", help="name of the country or area on download.geofabrik.de, or its id as shown by --search")
    parser.add_argument("--pbf-url", metavar="URL", help="address of an .osm.pbf file, instead of --country")
    parser.add_argument("--name", help="name shown by the API (default: the name of the download)")
    parser.add_argument("--countries", metavar="CODES", help="two-letter country codes, comma-separated, for example NZ")
    parser.add_argument("--timezone", metavar="NAME", help="main timezone, for example Pacific/Auckland")
    parser.add_argument("--currency", metavar="CODE", help="three-letter currency code, for example NZD")
    parser.add_argument("--no-elevation", action="store_true", help="skip hill data: a faster first build for a large country")
    parser.add_argument("--force", action="store_true", help="replace the region file if it already exists")
    args = parser.parse_args()

    if args.search:
        matches = find(load_index(), args.search, anywhere=True)
        if not matches:
            stop(f"No download on download.geofabrik.de matches '{args.search}'.")
        print(f"{len(matches)} download(s) match '{args.search}':\n")
        show(matches)
        print("\nCreate a region from one of them, using the value in the first column:")
        print("  scripts/new_region.sh <region-id> --country <value> --timezone <zone> --currency <code>")
        return

    if not args.region:
        parser.error("give a region id, for example nz (or use --search TEXT to look for a country)")
    region_id = args.region
    if not re.fullmatch(r"[a-z0-9]{2,8}", region_id):
        stop(f"'{region_id}' cannot be a region id. Use 2 to 8 lowercase letters or digits, for example nz.")
    if region_id in RESERVED:
        stop(f"'{region_id}' cannot be a region id: the name is used by the public side.")
    target = ROOT / "config" / "regions" / f"{region_id}.json"
    if target.exists() and not args.force:
        stop(f"config/regions/{region_id}.json already exists. Choose another id, or add --force to replace it.")

    interactive = not any([args.country, args.pbf_url, args.name, args.countries, args.timezone, args.currency])
    if interactive:
        print(f"Creating region '{region_id}'. Answer four questions; nothing is downloaded yet.\n")
        args.country = ask("Country or area, as named on download.geofabrik.de (for example New Zealand)")
    if args.country and args.pbf_url:
        stop("Give --country or --pbf-url, not both.")
    if not args.country and not args.pbf_url:
        stop("Give --country NAME (looked up on download.geofabrik.de) or --pbf-url URL. To look for a name: scripts/new_region.sh --search TEXT")

    name, codes, pbf_url = args.name, None, args.pbf_url
    if args.country:
        matches = find(load_index(), args.country)
        if not matches:
            stop(f"No download on download.geofabrik.de matches '{args.country}'. Look for it with: scripts/new_region.sh --search TEXT")
        if len(matches) > 1:
            print(f"'{args.country}' matches {len(matches)} downloads. Give --country the value in the first column of one of them:\n", file=sys.stderr)
            show(matches)
            sys.exit(1)
        entry = matches[0]
        name, codes, pbf_url = name or entry["name"], entry["countries"], entry["pbf_url"]
    elif not re.match(r"https?://.+\.osm\.pbf$", pbf_url):
        stop("--pbf-url must be an http(s) address ending in .osm.pbf")

    if args.countries:
        codes = [code.strip().upper() for code in args.countries.split(",") if code.strip()]
    if interactive:
        if not codes:
            codes = [code.strip().upper() for code in ask("Two-letter country codes, comma-separated (for example NZ)").split(",") if code.strip()]
        args.timezone = ask("Main timezone (for example Pacific/Auckland)")
        args.currency = ask("Currency code (for example NZD)")
        args.no_elevation = ask("Include hill data? It makes the first build slower (yes/no)", "yes").lower().startswith("n")

    missing = [flag for flag, value in (("--name", name), ("--countries", codes), ("--timezone", args.timezone), ("--currency", args.currency)) if not value]
    if missing:
        stop(f"Missing: {', '.join(missing)}. Example: scripts/new_region.sh nz --country \"New Zealand\" --timezone Pacific/Auckland --currency NZD")
    if not all(re.fullmatch(r"[A-Z]{2}", code) for code in codes):
        stop(f"Country codes must be two letters each, for example NZ. Got: {', '.join(codes)}")
    try:
        zoneinfo.ZoneInfo(args.timezone)
    except Exception:  # noqa: BLE001 - unknown key, bad characters and missing data all mean "not a timezone"
        stop(f"'{args.timezone}' is not a known timezone. Use a name such as Europe/Dublin or Pacific/Auckland.")
    currency = args.currency.upper()
    if not re.fullmatch(r"[A-Z]{3}", currency):
        stop(f"'{args.currency}' is not a currency code. Use three letters, for example NZD.")

    region = {
        "id": region_id,
        "name": name,
        "countries": codes,
        "pbf_url": pbf_url,
        "default_timezone": args.timezone,
        "currency": currency,
        "elevation": not args.no_elevation,
        "tariffs": TARIFFS,
    }
    target.write_text(json.dumps(region, indent=2) + "\n")

    print(f"Created config/regions/{region_id}.json")
    print(f"  name       {name}")
    print(f"  countries  {', '.join(codes)}")
    print(f"  map file   {pbf_url}")
    print(f"  timezone   {args.timezone}, currency {currency}, hill data {'on' if region['elevation'] else 'off'}")
    size = download_size_mb(pbf_url)
    if size is not None:
        print(f"  download   {size:,.0f} MB")
        if size > TOO_LARGE_MB:
            print("  WARNING    This is probably too large for one region. A Lambda function can hold 10 GB, and the built data")
            print("             is larger than the download. Use smaller areas (states or provinces) as separate regions.")
        elif size > LARGE_MB:
            print("  note       A large region: the build needs plenty of memory and time, and this size has not been measured")
            print("             by the project's author. Use --no-elevation for the first build.")
    print("\nTrip prices are empty, so costs are reported as unknown until you fill in \"tariffs\" in that file.")
    print("\nNext:")
    print(f"  scripts/run_local.sh {region_id}     build it and try it on this computer (free)")
    print(f"  scripts/add_region.sh {region_id}    add it to your deployment on AWS")


if __name__ == "__main__":
    main()
