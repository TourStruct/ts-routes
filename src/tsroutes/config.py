"""Runtime settings, read once per Lambda execution environment."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path

DEV_SECRET = "dev-only-secret-change-me"


@dataclass
class Settings:
    data_dir: Path
    region: dict
    manifest: dict
    secret: str
    table: str | None = None
    route_ttl_s: int = 24 * 3600
    weather_provider: str = "off"
    transit_url: str | None = None
    contact: str = ""
    response_cache: bool = True
    walk_max_min: int = 90
    cycle_max_min: int = 120
    extra: dict = field(default_factory=dict)

    @property
    def region_id(self) -> str:
        return self.region["id"]

    @property
    def timetable(self) -> dict | None:
        """The indicative station and service file for this region, laid into region.json when the image is staged."""
        return self.region.get("timetable")

    @property
    def data_version(self) -> dict:
        return self.manifest["data_version"]

    @property
    def tariffs(self) -> dict:
        return self.region.get("tariffs") or {}


def load_settings(env: dict | None = None) -> Settings:
    env = os.environ if env is None else env
    data_dir = Path(env.get("TSROUTES_DATA_DIR", "/opt/tsroutes/data"))
    manifest = json.loads((data_dir / "manifest.json").read_text())
    region_path = Path(env.get("TSROUTES_REGION_CONFIG", data_dir / "region.json"))
    region = json.loads(region_path.read_text())
    if region["id"] != manifest["region"]:
        raise RuntimeError(f"Region config is for '{region['id']}' but the data was built for '{manifest['region']}'.")
    secret = env.get("TSROUTES_HANDLE_SECRET") or DEV_SECRET
    if secret == DEV_SECRET and env.get("AWS_LAMBDA_FUNCTION_NAME"):
        raise RuntimeError("TSROUTES_HANDLE_SECRET must be set in AWS.")
    return Settings(
        data_dir=data_dir,
        region=region,
        manifest=manifest,
        secret=secret,
        table=env.get("TSROUTES_TABLE") or None,
        route_ttl_s=int(env.get("TSROUTES_ROUTE_TTL_HOURS", "24")) * 3600,
        weather_provider=env.get("TSROUTES_WEATHER", "off"),
        transit_url=(env.get("TSROUTES_TRANSIT_URL") or "").rstrip("/") or None,
        contact=env.get("TSROUTES_CONTACT", ""),
        response_cache=env.get("TSROUTES_RESPONSE_CACHE", "on").lower() != "off",
    )
