#!/usr/bin/env python3
"""Build everything a region needs from one OSM extract, on your own computer.

    python scripts/build_region.py ad

Reads   config/regions/<id>.json
Writes  data/<id>/tiles.tar       Valhalla routing graph (with elevation baked in)
        data/<id>/places.sqlite   gazetteer and POI index
        data/<id>/manifest.json   data version, bounding box, sizes

Requires the build extras:  pip install -e '.[build]'
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))


def run(tool: str, *args: str) -> None:
    import valhalla

    bundled = Path(valhalla.__file__).parent / "bin" / tool
    script = Path(sys.executable).parent / tool
    command = [str(bundled if bundled.exists() else script), *args]
    print(f"  $ {tool} {' '.join(args)}", flush=True)
    env = dict(os.environ, PATH=f"{Path(sys.executable).parent}{os.pathsep}{os.environ.get('PATH', '')}")
    subprocess.run(command, check=True, env=env, stdout=subprocess.DEVNULL)


def step(title: str):
    print(f"\n== {title}", flush=True)
    return time.time()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("region", help="region id, matching config/regions/<id>.json")
    parser.add_argument("--pbf", help="use this local .osm.pbf instead of downloading pbf_url")
    parser.add_argument("--keep-work", action="store_true", help="keep intermediate tile and elevation directories")
    parser.add_argument("--skip-graph", action="store_true", help="only rebuild places.sqlite")
    args = parser.parse_args()

    import osmium
    import valhalla

    from tsroutes.places_build import build_places

    region = json.loads((ROOT / "config" / "regions" / f"{args.region}.json").read_text())
    out = ROOT / "data" / region["id"]
    out.mkdir(parents=True, exist_ok=True)

    started = step("OSM extract")
    pbf = Path(args.pbf) if args.pbf else out / f"{region['id']}.osm.pbf"
    if not pbf.exists():
        print(f"  downloading {region['pbf_url']}")
        request = urllib.request.Request(region["pbf_url"], headers={"User-Agent": "tourstruct-routes-build/1.0"})
        with urllib.request.urlopen(request) as response, open(pbf, "wb") as handle:
            shutil.copyfileobj(response, handle)
    reader = osmium.io.Reader(str(pbf))
    header = reader.header()
    box = header.box()
    osm_timestamp = header.get("osmosis_replication_timestamp") or ""
    reader.close()
    if region.get("bbox"):
        bbox = region["bbox"]
    elif box.valid():
        bbox = [box.bottom_left.lon, box.bottom_left.lat, box.top_right.lon, box.top_right.lat]
    else:
        sys.exit("The extract has no bounding box in its header; add \"bbox\": [min_lon, min_lat, max_lon, max_lat] to the region config.")
    bbox = [round(value, 5) for value in bbox]
    osm_version = (osm_timestamp[:10] or dt.date.fromtimestamp(pbf.stat().st_mtime).isoformat())
    print(f"  {pbf.name}: {pbf.stat().st_size / 1e6:.1f} MB, bbox {bbox}, data of {osm_version}")

    timings: dict[str, float] = {}
    tiles_tar = out / "tiles.tar"
    if not args.skip_graph:
        work = out / "work"
        tiles_dir, elevation_dir = work / "tiles", work / "elevation"
        shutil.rmtree(tiles_dir, ignore_errors=True)
        tiles_dir.mkdir(parents=True)
        build_config = work / "build.json"
        config_args = [
            "--mjolnir-tile-dir", str(tiles_dir),
            "--mjolnir-tile-extract", str(tiles_tar),
            "--mjolnir-admin", str(work / "admin.sqlite"),
        ]
        if region.get("elevation", True):
            config_args += ["--additional-data-elevation", str(elevation_dir)]

        with open(build_config, "w") as handle:
            subprocess.run([sys.executable, "-m", "valhalla.valhalla_build_config", *config_args], check=True, stdout=handle)

        if region.get("elevation", True):
            started = step("Elevation tiles (downloaded once, used only at build time)")
            subprocess.run(
                [sys.executable, "-m", "valhalla.valhalla_build_elevation", "-b", ",".join(map(str, bbox)), "-c", str(build_config)],
                check=True,
            )
            timings["elevation_s"] = round(time.time() - started, 1)

        started = step("Administrative areas (drive side, country rules)")
        run("valhalla_build_admins", "-c", str(build_config), str(pbf))
        timings["admins_s"] = round(time.time() - started, 1)

        started = step("Routing graph")
        run("valhalla_build_tiles", "-c", str(build_config), str(pbf))
        timings["graph_s"] = round(time.time() - started, 1)

        started = step("Tile archive")
        tiles_tar.unlink(missing_ok=True)
        subprocess.run([sys.executable, "-m", "valhalla.valhalla_build_extract", "-c", str(build_config), "-O"], check=True)
        if not args.keep_work:
            shutil.rmtree(tiles_dir, ignore_errors=True)
            shutil.rmtree(elevation_dir, ignore_errors=True)

    started = step("Places database")
    counts = build_places(pbf, out / "places.sqlite", {"region": region["id"], "osm_version": osm_version})
    timings["places_s"] = round(time.time() - started, 1)
    print(f"  {sum(counts.values())} places: {counts}")

    manifest = {
        "region": region["id"],
        "name": region["name"],
        "countries": region["countries"],
        "bbox": bbox,
        "data_version": {"osm": osm_version},
        "built_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "valhalla_version": valhalla.__version__,
        "elevation": bool(region.get("elevation", True)),
        "sizes_mb": {
            "pbf": round(pbf.stat().st_size / 1e6, 1),
            "tiles_tar": round(tiles_tar.stat().st_size / 1e6, 1) if tiles_tar.exists() else None,
            "places_sqlite": round((out / "places.sqlite").stat().st_size / 1e6, 1),
        },
        "place_counts": counts,
        "build_seconds": timings,
    }
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(f"\nDone. {out}/manifest.json")
    print(json.dumps(manifest["sizes_mb"]))


if __name__ == "__main__":
    main()
