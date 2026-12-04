"""Lay out the files that go into a region's Lambda image.

CDK builds the image from one folder. This module creates that folder,
.build/image-<region>/, with exactly what the function needs and nothing else.
"""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_FILES = ("tiles.tar", "places.sqlite", "manifest.json")
MAX_DATA_MB = 9000  # a Lambda image is limited to 10 GB


class StagingError(RuntimeError):
    pass


def _link_or_copy(source: Path, target: Path) -> None:
    try:
        os.link(source, target)
    except OSError:
        shutil.copy2(source, target)


def stage_image(region: str, root: Path = ROOT) -> Path:
    config = root / "config" / "regions" / f"{region}.json"
    data = root / "data" / region
    if not config.exists():
        raise StagingError(f"config/regions/{region}.json does not exist.")
    missing = [name for name in DATA_FILES if not (data / name).exists()]
    if missing:
        raise StagingError(f"data/{region}/ is missing {', '.join(missing)}. Build the region first: python scripts/build_region.py {region}")
    manifest = json.loads((data / "manifest.json").read_text())
    if manifest.get("region") != region:
        raise StagingError(f"data/{region}/manifest.json was built for region '{manifest.get('region')}'.")
    size_mb = sum((data / name).stat().st_size for name in DATA_FILES) / 1e6
    if size_mb > MAX_DATA_MB:
        raise StagingError(f"Region data is {size_mb:.0f} MB. A Lambda image is limited to 10 GB; split the region into smaller ones.")

    stage = root / ".build" / f"image-{region}"
    shutil.rmtree(stage, ignore_errors=True)
    (stage / "data").mkdir(parents=True)
    shutil.copy2(root / "infra" / "Dockerfile", stage / "Dockerfile")
    shutil.copy2(root / "requirements.txt", stage / "requirements.txt")
    shutil.copytree(root / "src" / "tsroutes", stage / "tsroutes", ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "places_build.py"))
    for name in DATA_FILES:
        _link_or_copy(data / name, stage / "data" / name)
    region_config = json.loads(config.read_text())
    timetable = root / "config" / "transit" / f"{region}.json"
    if timetable.exists():
        region_config["timetable"] = json.loads(timetable.read_text())
    (stage / "data" / "region.json").write_text(json.dumps(region_config, indent=2) + "\n")
    return stage


def router_config(regions: list[str], prefix: str = "tsroutes", root: Path = ROOT) -> dict:
    """Region id -> function name and bounding box, read from each region's manifest."""
    config = {}
    for region in regions:
        manifest_path = root / "data" / region / "manifest.json"
        if not manifest_path.exists():
            raise StagingError(f"data/{region}/manifest.json is missing. Build and deploy region '{region}' first.")
        config[region] = {"function": f"{prefix}-{region}", "bbox": json.loads(manifest_path.read_text())["bbox"]}
    return config
