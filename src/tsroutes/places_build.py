"""Build the per-region places database (gazetteer + POI index) from an OSM extract.

Build-time only: needs the `osmium` package, which is not installed in the Lambda image.
The output is a read-only SQLite file with an FTS5 name index and an R*Tree spatial index.
"""

from __future__ import annotations

import json
import math
import sqlite3
from pathlib import Path

SCHEMA = """
CREATE TABLE place (
    id INTEGER PRIMARY KEY,
    osm TEXT NOT NULL,
    name TEXT,
    alt TEXT,
    kind TEXT NOT NULL,
    category TEXT,
    rank INTEGER NOT NULL,
    lat REAL NOT NULL,
    lon REAL NOT NULL,
    context TEXT,
    tags TEXT
);
CREATE VIRTUAL TABLE place_fts USING fts5(
    name, alt, context,
    content='place', content_rowid='id',
    tokenize="unicode61 remove_diacritics 2"
);
CREATE VIRTUAL TABLE place_rtree USING rtree(id, min_lon, max_lon, min_lat, max_lat);
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);
"""

SETTLEMENT_RANK = {
    "city": 90,
    "town": 78,
    "suburb": 62,
    "village": 58,
    "quarter": 50,
    "neighbourhood": 46,
    "hamlet": 42,
    "isolated_dwelling": 30,
    "locality": 30,
}
CONTEXT_PLACES = {"city", "town", "village", "suburb"}

AMENITY_CATEGORY = {
    "cafe": "cafe",
    "restaurant": "restaurant",
    "fast_food": "restaurant",
    "toilets": "toilets",
    "pharmacy": "pharmacy",
    "fuel": "fuel",
    "charging_station": "ev_charging",
    "bicycle_parking": "bicycle_parking",
    "bicycle_rental": "bike_share",
    "taxi": "taxi_rank",
    "parking": "parking",
    "bus_station": "transit_station",
    "ferry_terminal": "transit_station",
}
TOURISM_CATEGORY = {
    "hotel": "hotel",
    "hostel": "hotel",
    "motel": "hotel",
    "guest_house": "hotel",
    "attraction": "attraction",
    "museum": "attraction",
    "gallery": "attraction",
    "theme_park": "attraction",
    "zoo": "attraction",
    "viewpoint": "viewpoint",
}
KEPT_TAGS = (
    "wheelchair",
    "opening_hours",
    "capacity",
    "fee",
    "access",
    "park_ride",
    "operator",
    "network",
    "iata",
    "website",
    "phone",
    "cuisine",
    "socket:type2",
    "socket:chademo",
    "socket:type2_combo",
    "bicycle_parking",
    "covered",
    "population",
)
FILTER_KEYS = (
    "name",
    "amenity",
    "tourism",
    "leisure",
    "railway",
    "public_transport",
    "highway",
    "aeroway",
    "place",
    "addr:housenumber",
)
POI_KEYS = ("amenity", "shop", "tourism", "leisure", "office", "historic", "craft", "healthcare")


def classify(tags: dict[str, str]) -> tuple[str, str | None, int] | None:
    """Map OSM tags to (kind, category, rank). None means the object is not indexed."""
    name = tags.get("name")
    place = tags.get("place")
    if place in SETTLEMENT_RANK and name:
        return "city", None, SETTLEMENT_RANK[place]

    aeroway = tags.get("aeroway")
    if aeroway == "aerodrome" and name:
        return "airport", None, 82 if tags.get("iata") else 60
    if aeroway == "terminal":
        return "airport", "airport_terminal", 70

    railway = tags.get("railway")
    if railway in ("station", "halt") or tags.get("public_transport") == "station":
        return "station", "transit_station", 72
    if railway == "tram_stop":
        return "station", "transit_station", 50

    amenity = tags.get("amenity")
    highway = tags.get("highway")
    if highway == "bus_stop":
        return "station", "bus_stop", 32
    if amenity in AMENITY_CATEGORY:
        category = AMENITY_CATEGORY[amenity]
        if category == "parking" and tags.get("park_ride") not in (None, "no"):
            category = "park_and_ride"
        if category == "transit_station":
            return "station", category, 68
        return "poi", category, 40 if name else 20

    tourism = tags.get("tourism")
    if tourism in TOURISM_CATEGORY:
        category = TOURISM_CATEGORY[tourism]
        return "poi", category, 52 if category == "attraction" else 40
    if tags.get("leisure") == "playground":
        return "poi", "playground", 30 if name else 20

    if name and any(key in tags for key in POI_KEYS):
        return "poi", None, 36
    if highway and name:
        return "street", None, 30
    if "addr:housenumber" in tags and "addr:street" in tags:
        return "address", None, 26
    return None


def _alt_names(tags: dict[str, str], name: str | None) -> str:
    seen = {name} if name else set()
    parts = []
    for key, value in tags.items():
        if key in ("alt_name", "official_name", "short_name", "loc_name", "old_name", "ref", "iata") or key.startswith("name:"):
            for item in value.split(";"):
                item = item.strip()
                if item and item not in seen:
                    seen.add(item)
                    parts.append(item)
    if "addr:housenumber" in tags and "addr:street" in tags:
        parts.append(f"{tags['addr:housenumber']} {tags['addr:street']}")
    return " | ".join(parts)


class _SettlementGrid:
    """Nearest-settlement lookup used to attach a locality name to every place."""

    CELL = 0.1

    def __init__(self) -> None:
        self.cells: dict[tuple[int, int], list[tuple[float, float, str, int]]] = {}

    def add(self, lat: float, lon: float, name: str, rank: int) -> None:
        key = (int(math.floor(lat / self.CELL)), int(math.floor(lon / self.CELL)))
        self.cells.setdefault(key, []).append((lat, lon, name, rank))

    def nearest(self, lat: float, lon: float) -> str | None:
        ky, kx = int(math.floor(lat / self.CELL)), int(math.floor(lon / self.CELL))
        best_name, best_score = None, None
        cos_lat = math.cos(math.radians(lat))
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                for s_lat, s_lon, s_name, s_rank in self.cells.get((ky + dy, kx + dx), ()):
                    d_km = 111.2 * math.hypot(s_lat - lat, (s_lon - lon) * cos_lat)
                    if d_km > 15:
                        continue
                    # Prefer close settlements; larger ones win ties within a few km.
                    score = d_km - (s_rank - 58) * 0.08
                    if best_score is None or score < best_score:
                        best_name, best_score = s_name, score
        return best_name


def build_places(pbf_path: str | Path, out_path: str | Path, meta: dict[str, str] | None = None) -> dict[str, int]:
    """Read the extract once and write the places database. Returns row counts by kind.

    Rows are streamed into SQLite so memory stays flat for large countries.
    """
    import osmium

    out_path = Path(out_path)
    if out_path.exists():
        out_path.unlink()
    db = sqlite3.connect(out_path)
    db.executescript("PRAGMA journal_mode = OFF; PRAGMA synchronous = OFF;")
    db.executescript(SCHEMA)

    insert = "INSERT INTO place (osm, name, alt, kind, category, rank, lat, lon, context, tags) VALUES (?,?,?,?,?,?,?,?,?,?)"
    batch: list[tuple] = []
    counts: dict[str, int] = {}
    seen_streets: set[tuple[str, int, int]] = set()
    grid = _SettlementGrid()

    processor = osmium.FileProcessor(str(pbf_path)).with_locations().with_filter(osmium.filter.KeyFilter(*FILTER_KEYS))
    for obj in processor:
        if obj.is_node():
            if not obj.location.valid():
                continue
            lat, lon = obj.location.lat, obj.location.lon
            osm_ref = f"node/{obj.id}"
        elif obj.is_way():
            lat_sum = lon_sum = 0.0
            count = 0
            for node in obj.nodes:
                if node.location.valid():
                    lat_sum += node.location.lat
                    lon_sum += node.location.lon
                    count += 1
            if not count:
                continue
            lat, lon = lat_sum / count, lon_sum / count
            osm_ref = f"way/{obj.id}"
        else:
            continue

        tags = {tag.k: tag.v for tag in obj.tags}
        result = classify(tags)
        if result is None:
            continue
        kind, category, rank = result
        name = tags.get("name")
        if kind == "address":
            name = f"{tags['addr:housenumber']} {tags['addr:street']}"
        if kind == "street":
            # One row per street name per ~1 km cell; OSM splits streets into many ways.
            key = (name, int(lat * 100), int(lon * 100))
            if key in seen_streets:
                continue
            seen_streets.add(key)
        if kind == "city" and tags.get("place") in CONTEXT_PLACES:
            grid.add(lat, lon, name, rank)

        kept = {key: tags[key] for key in KEPT_TAGS if key in tags}
        context = tags.get("addr:city") or tags.get("addr:suburb")
        batch.append((osm_ref, name, _alt_names(tags, name), kind, category, rank, lat, lon, context, json.dumps(kept) if kept else None))
        counts[kind] = counts.get(kind, 0) + 1
        if len(batch) >= 20_000:
            db.executemany(insert, batch)
            batch.clear()
    db.executemany(insert, batch)
    db.commit()

    # Second pass: attach the nearest settlement as locality where the tags gave none.
    updates = []
    for row_id, name, lat, lon in db.execute("SELECT id, name, lat, lon FROM place WHERE context IS NULL"):
        context = grid.nearest(lat, lon)
        if context and context != name:
            updates.append((context, row_id))
    db.executemany("UPDATE place SET context = ? WHERE id = ?", updates)
    db.execute("INSERT INTO place_rtree SELECT id, lon, lon, lat, lat FROM place")
    db.execute("INSERT INTO place_fts (rowid, name, alt, context) SELECT id, name, alt, COALESCE(context, '') FROM place WHERE name IS NOT NULL")
    for key, value in (meta or {}).items():
        db.execute("INSERT INTO meta VALUES (?, ?)", (key, value))
    db.execute("INSERT INTO place_fts (place_fts) VALUES ('optimize')")
    db.commit()
    db.execute("VACUUM")
    db.close()
    return counts
