"""Runtime access to the places database: text search, reverse lookup and radius/corridor search.

The database is a read-only SQLite file shipped with the function. Queries use the FTS5 and
R*Tree indexes; SQLite does the searching, this module only ranks and shapes results.
"""

from __future__ import annotations

import json
import math
import re
import sqlite3
import unicodedata
from pathlib import Path

from .errors import ApiError
from .geo import haversine_m
from .handles import make_location_id

CATEGORIES = (
    "transit_station",
    "bus_stop",
    "park_and_ride",
    "parking",
    "ev_charging",
    "bicycle_parking",
    "bike_share",
    "taxi_rank",
    "fuel",
    "airport_terminal",
    "cafe",
    "restaurant",
    "toilets",
    "pharmacy",
    "hotel",
    "attraction",
    "viewpoint",
    "playground",
)
KINDS = ("address", "poi", "station", "airport", "city", "street")
_TOKEN = re.compile(r"\w+", re.UNICODE)


def _fold(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text.lower())
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def _tokens(text: str | None) -> list[str]:
    return _TOKEN.findall(_fold(text)) if text else []


class Places:
    def __init__(self, db_path: Path, region: str, countries: list[str], secret: str):
        self._path = Path(db_path)
        self._region = region
        self._country = countries[0] if len(countries) == 1 else None
        self._secret = secret
        self._db: sqlite3.Connection | None = None

    def _conn(self) -> sqlite3.Connection:
        if self._db is None:
            if not self._path.exists():
                raise ApiError("MODE_NOT_AVAILABLE", "This deployment has no places database.")
            self._db = sqlite3.connect(f"file:{self._path}?mode=ro&immutable=1", uri=True, check_same_thread=False)
            self._db.row_factory = sqlite3.Row
        return self._db

    def _label(self, name: str | None, context: str | None) -> str:
        parts = [name or "Unnamed place"]
        if context and _fold(context) != _fold(name or ""):
            parts.append(context)
        if self._country:
            parts.append(self._country)
        return ", ".join(parts)

    def _candidate(self, row: sqlite3.Row, confidence: float) -> dict:
        item = {
            "location_id": make_location_id(self._region, row["lat"], row["lon"], self._secret),
            "label": self._label(row["name"], row["context"]),
            "name": row["name"],
            "kind": row["kind"],
            "confidence": confidence,
            "lat": round(row["lat"], 6),
            "lon": round(row["lon"], 6),
            "osm_id": row["osm"],
        }
        if row["category"]:
            item["category"] = row["category"]
        if self._country:
            item["country_code"] = self._country
        return item

    def _match(self, expression: str) -> list[sqlite3.Row]:
        """Candidates for an FTS expression: best name matches first, then matches through locality."""
        db = self._conn()
        by_name = db.execute(
            "SELECT p.* FROM place_fts JOIN place p ON p.id = place_fts.rowid "
            "WHERE place_fts MATCH ? ORDER BY p.rank DESC, p.id LIMIT 200",
            (f"{{name alt}} : ({expression})",),
        ).fetchall()
        any_column = db.execute(
            "SELECT p.* FROM place_fts JOIN place p ON p.id = place_fts.rowid "
            "WHERE place_fts MATCH ? ORDER BY bm25(place_fts, 10.0, 4.0, 2.0), p.rank DESC LIMIT 200",
            (expression,),
        ).fetchall()
        seen = {row["id"] for row in by_name}
        return by_name + [row for row in any_column if row["id"] not in seen]

    def search(self, query: str, near: tuple[float, float] | None = None, kinds: list[str] | None = None, limit: int = 3) -> tuple[list[dict], bool]:
        query_tokens = _tokens(query)
        if not query_tokens:
            raise ApiError("INVALID_INPUT", "The query contains no searchable text.", {"fields": ["query"]})
        quoted = [f'"{token}"' for token in query_tokens]
        rows = self._match(" AND ".join(quoted[:-1] + [quoted[-1] + "*"]))
        strict = bool(rows)
        if not rows and len(query_tokens) > 1:
            rows = self._match(" OR ".join(quoted))

        scored: list[tuple[float, sqlite3.Row]] = []
        for row in rows:
            if kinds and row["kind"] not in kinds:
                continue
            name_tokens, alt_tokens, context_tokens = _tokens(row["name"]), set(_tokens(row["alt"])), set(_tokens(row["context"]))
            name_hits = other_hits = 0
            for index, token in enumerate(query_tokens):
                is_last = index == len(query_tokens) - 1
                if token in name_tokens or (is_last and any(t.startswith(token) for t in name_tokens)):
                    name_hits += 1
                elif token in alt_tokens or token in context_tokens or (is_last and any(t.startswith(token) for t in alt_tokens | context_tokens)):
                    other_hits += 1
            query_cover = (name_hits + other_hits) / len(query_tokens)
            if not strict and query_cover < 0.5:
                continue
            name_cover = name_hits / len(name_tokens) if name_tokens else 0.0
            if not name_hits and other_hits:
                # Matched only through an alternative name or the locality.
                name_cover = 0.6 * other_hits / len(query_tokens)
            confidence = 0.75 * (0.6 * query_cover + 0.4 * name_cover) + 0.25 * row["rank"] / 100
            if near is not None:
                confidence += 0.1 * math.exp(-haversine_m(near[0], near[1], row["lat"], row["lon"]) / 20_000)
            scored.append((round(min(confidence, 1.0), 2), row))

        scored.sort(key=lambda item: (-item[0], -item[1]["rank"], item[1]["id"]))
        results: list[dict] = []
        kept: list[sqlite3.Row] = []
        for confidence, row in scored:
            duplicate = any(_fold(row["name"]) == _fold(other["name"]) and haversine_m(row["lat"], row["lon"], other["lat"], other["lon"]) < 300 for other in kept)
            if duplicate:
                continue
            kept.append(row)
            results.append(self._candidate(row, confidence))
            if len(results) >= limit:
                break

        ambiguous = False
        if len(results) >= 2 and results[0]["confidence"] - results[1]["confidence"] < 0.08:
            ambiguous = haversine_m(results[0]["lat"], results[0]["lon"], results[1]["lat"], results[1]["lon"]) > 1000
        return results, ambiguous

    def _box(self, lat: float, lon: float, radius_m: float) -> tuple[float, float, float, float]:
        d_lat = radius_m / 111_200
        d_lon = radius_m / (111_200 * max(0.05, math.cos(math.radians(lat))))
        return lon - d_lon, lon + d_lon, lat - d_lat, lat + d_lat

    def reverse(self, lat: float, lon: float) -> dict:
        """Describe a point by the nearest named place. The handle is for the point itself."""
        best: tuple[float, sqlite3.Row] | None = None
        for radius in (150, 600, 5000):
            min_lon, max_lon, min_lat, max_lat = self._box(lat, lon, radius)
            rows = self._conn().execute(
                "SELECT p.* FROM place_rtree r JOIN place p ON p.id = r.id "
                "WHERE r.min_lon >= ? AND r.max_lon <= ? AND r.min_lat >= ? AND r.max_lat <= ? AND p.name IS NOT NULL",
                (min_lon, max_lon, min_lat, max_lat),
            ).fetchall()
            for row in rows:
                distance = haversine_m(lat, lon, row["lat"], row["lon"])
                if distance <= radius and (best is None or distance < best[0]):
                    best = (distance, row)
            if best:
                break
        item = {
            "location_id": make_location_id(self._region, lat, lon, self._secret),
            "kind": "point",
            "confidence": 1.0,
            "lat": round(lat, 6),
            "lon": round(lon, 6),
        }
        if best:
            distance, row = best
            label = self._label(row["name"], row["context"])
            item["label"] = label if distance < 30 else f"Near {label}"
            item["nearest"] = {"name": row["name"], "kind": row["kind"], "distance_m": round(distance), "osm_id": row["osm"]}
        else:
            item["label"] = f"{lat:.5f}, {lon:.5f}"
        if self._country:
            item["country_code"] = self._country
        return item

    def _rows_in_box(self, box: tuple[float, float, float, float], categories: list[str]) -> list[sqlite3.Row]:
        marks = ",".join("?" * len(categories))
        return self._conn().execute(
            "SELECT p.* FROM place_rtree r JOIN place p ON p.id = r.id "
            f"WHERE r.min_lon >= ? AND r.max_lon <= ? AND r.min_lat >= ? AND r.max_lat <= ? AND p.category IN ({marks})",
            (*box, *categories),
        ).fetchall()

    def _place(self, row: sqlite3.Row, distance_m: float) -> dict:
        item = {
            "location_id": make_location_id(self._region, row["lat"], row["lon"], self._secret),
            "name": row["name"],
            "category": row["category"],
            "distance_m": round(distance_m),
            "lat": round(row["lat"], 6),
            "lon": round(row["lon"], 6),
            "tags": json.loads(row["tags"]) if row["tags"] else {},
            "osm_id": row["osm"],
        }
        return item

    @staticmethod
    def _keep(row: sqlite3.Row, wheelchair_only: bool) -> bool:
        if not wheelchair_only:
            return True
        return bool(row["tags"]) and json.loads(row["tags"]).get("wheelchair") == "yes"

    def nearby(self, lat: float, lon: float, categories: list[str], radius_m: int, limit: int, wheelchair_only: bool = False) -> list[dict]:
        found = []
        for row in self._rows_in_box(self._box(lat, lon, radius_m), categories):
            distance = haversine_m(lat, lon, row["lat"], row["lon"])
            if distance <= radius_m and self._keep(row, wheelchair_only):
                found.append(self._place(row, distance))
        found.sort(key=lambda item: (item["distance_m"], item["osm_id"]))
        return found[:limit]

    def along(self, line: list[tuple[float, float, float]], categories: list[str], radius_m: int, limit: int, wheelchair_only: bool = False) -> list[dict]:
        """Places within radius_m of a densified route line of (lat, lon, metres_from_start)."""
        if not line:
            return []
        lats = [p[0] for p in line]
        lons = [p[1] for p in line]
        mid_lat = (min(lats) + max(lats)) / 2
        d_lat = radius_m / 111_200
        d_lon = radius_m / (111_200 * max(0.05, math.cos(math.radians(mid_lat))))
        cells: dict[tuple[int, int], list[tuple[float, float, float]]] = {}
        for point in line:
            cells.setdefault((int(point[0] // d_lat), int(point[1] // d_lon)), []).append(point)
        box = (min(lons) - d_lon, max(lons) + d_lon, min(lats) - d_lat, max(lats) + d_lat)
        found = []
        for row in self._rows_in_box(box, categories):
            if not self._keep(row, wheelchair_only):
                continue
            cy, cx = int(row["lat"] // d_lat), int(row["lon"] // d_lon)
            best: tuple[float, float] | None = None
            for dy in (-1, 0, 1):
                for dx in (-1, 0, 1):
                    for p_lat, p_lon, along_m in cells.get((cy + dy, cx + dx), ()):
                        distance = haversine_m(row["lat"], row["lon"], p_lat, p_lon)
                        if best is None or distance < best[0]:
                            best = (distance, along_m)
            if best and best[0] <= radius_m:
                item = self._place(row, best[0])
                item["along_m"] = round(best[1])
                found.append(item)
        found.sort(key=lambda item: (item["along_m"], item["distance_m"]))
        if len(found) > limit:
            # Keep an even spread along the route rather than only its first stretch.
            step = len(found) / limit
            found = [found[int(i * step)] for i in range(limit)]
        return found

    def stats(self) -> dict:
        rows = self._conn().execute("SELECT category, COUNT(*) AS n FROM place WHERE category IS NOT NULL GROUP BY category").fetchall()
        return {row["category"]: row["n"] for row in rows}
