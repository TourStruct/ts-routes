"""Optional weather adapter (Open-Meteo forecast API). Values are copied from the provider."""

from __future__ import annotations

import datetime as dt

from .errors import ApiError
from .http import get_json

OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"
HORIZON_DAYS = 15
WET_PROBABILITY_PCT = 50
WET_MM = 0.2

# WMO weather interpretation codes, grouped.
CONDITIONS = [
    ((0,), "clear"),
    ((1, 2), "partly_cloudy"),
    ((3,), "overcast"),
    ((45, 48), "fog"),
    ((51, 53, 55, 56, 57), "drizzle"),
    ((61, 63, 65, 66, 67), "rain"),
    ((71, 73, 75, 77), "snow"),
    ((80, 81, 82), "rain_showers"),
    ((85, 86), "snow_showers"),
    ((95, 96, 99), "thunderstorm"),
]


def condition(code: int | None) -> str | None:
    for codes, name in CONDITIONS:
        if code in codes:
            return name
    return None


class WeatherProvider:
    def __init__(self, store, contact: str = "", timeout_s: float = 4.0):
        self._store = store
        self._contact = contact
        self._timeout = timeout_s

    def _hourly(self, lat: float, lon: float, day: dt.date) -> dict | None:
        """Hourly forecast for one 0.1-degree cell and one UTC day, cached for an hour."""
        cell_lat, cell_lon = round(lat, 1), round(lon, 1)
        key = f"wx_{cell_lat}_{cell_lon}_{day.isoformat()}"
        cached = self._store.get(key)
        if cached is not None:
            return cached
        response = get_json(
            OPEN_METEO_URL,
            {
                "latitude": cell_lat,
                "longitude": cell_lon,
                "hourly": "temperature_2m,precipitation_probability,precipitation,wind_speed_10m,weather_code",
                "timezone": "UTC",
                "start_date": day.isoformat(),
                "end_date": day.isoformat(),
            },
            self._timeout,
            self._contact,
        )
        hourly = response.get("hourly")
        if not hourly or not hourly.get("time"):
            return None
        self._store.put(key, hourly, 3600)
        return hourly

    def sample(self, lat: float, lon: float, moment: dt.datetime) -> dict | None:
        utc = moment.astimezone(dt.timezone.utc)
        if not (dt.timedelta(hours=-1) <= utc - dt.datetime.now(dt.timezone.utc) <= dt.timedelta(days=HORIZON_DAYS)):
            return None
        try:
            hourly = self._hourly(lat, lon, utc.date())
        except ApiError:
            return None
        if hourly is None:
            return None
        stamp = utc.strftime("%Y-%m-%dT%H:00")
        if stamp not in hourly["time"]:
            return None
        index = hourly["time"].index(stamp)

        def value(name):
            series = hourly.get(name) or []
            return series[index] if index < len(series) else None

        probability, millimetres = value("precipitation_probability"), value("precipitation")
        return {
            "at": moment.isoformat(timespec="seconds"),
            "temp_c": value("temperature_2m"),
            "precip_probability_pct": probability,
            "precip_mm": millimetres,
            "wind_kmh": value("wind_speed_10m"),
            "condition": condition(value("weather_code")),
            "wet": bool((probability or 0) >= WET_PROBABILITY_PCT or (millimetres or 0) >= WET_MM),
        }
