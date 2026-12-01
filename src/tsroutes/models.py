"""Request models. These are the single source of truth for validation and for the OpenAPI document."""

from __future__ import annotations

from typing import Annotated, Literal

import datetime as dt

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .handles import LOCATION_PATTERN, ROUTE_PATTERN
from .places import CATEGORIES, KINDS

StreetMode = Literal["walk", "bicycle", "car", "taxi"]
ModeLabel = Literal["walk", "bicycle", "car", "taxi", "transit"]
Avoid = Literal["tolls", "ferries", "motorways", "unpaved", "stairs"]
Priority = Literal["fastest", "cheapest", "least_walking", "fewest_transfers", "scenic", "public_transport_preferred", "cycling_preferred"]
Category = Literal[CATEGORIES]  # type: ignore[valid-type]
Kind = Literal[KINDS]  # type: ignore[valid-type]
RouteId = Annotated[str, Field(pattern=ROUTE_PATTERN, description="Route handle from a previous response.")]


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Location(Model):
    """A place, given either as a handle from this API or as raw WGS84 coordinates."""

    location_id: str | None = Field(None, pattern=LOCATION_PATTERN, description="Handle from resolve_location or get_nearby_places.")
    lat: float | None = Field(None, ge=-90, le=90)
    lon: float | None = Field(None, ge=-180, le=180)

    @model_validator(mode="after")
    def _one_form(self):
        has_point = self.lat is not None and self.lon is not None
        if (self.location_id is None) == (not has_point) or (self.location_id and (self.lat is not None or self.lon is not None)):
            raise ValueError("give either location_id or both lat and lon")
        return self


class TimeSpec(Model):
    """Wall-clock time without an offset; the server applies the time zone of the origin."""

    type: Literal["depart_at", "arrive_by"]
    local_datetime: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$", examples=["2026-11-16T08:30"])

    @field_validator("local_datetime")
    @classmethod
    def _real_datetime(cls, value: str) -> str:
        try:
            dt.datetime.strptime(value, "%Y-%m-%dT%H:%M")
        except ValueError:
            raise ValueError("not a real calendar date and time") from None
        return value


class Limits(Model):
    max_walk_m: int | None = Field(None, ge=0, le=100_000, description="Most walking allowed, in metres.")
    max_transfers: int | None = Field(None, ge=0, le=6, description="Most changes of vehicle allowed.")
    max_duration_min: int | None = Field(None, ge=1, le=2880, description="Longest trip allowed, in minutes.")
    max_cost: float | None = Field(None, ge=0, description="In the region's currency.")


class Traveller(Model):
    adults: int = Field(1, ge=1, le=9)
    children: int = Field(0, ge=0, le=9)
    wheelchair: bool = Field(False, description="Avoid stairs where mapped; ask transit for accessible trips. Best effort.")
    with_children: bool = Field(False, description="Family preset: slower walking, walking and transfers count for more.")
    heavy_luggage: bool = Field(False, description="Walking and transfers count for more.")
    walking_speed: Literal["slow", "normal", "fast"] | None = Field(None, description="3.6, 5.1 or 6.2 km/h.")
    bicycle_type: Literal["road", "hybrid", "cross", "mountain"] | None = Field(None, description="Changes speed and which surfaces are acceptable.")


class Vehicle(Model):
    fuel_type: Literal["petrol", "diesel", "hybrid", "electric"] | None = Field(None, description="Default petrol.")
    consumption_per_100km: float | None = Field(None, gt=0, le=60, description="Litres, or kWh for electric. Default from the region config.")
    ev_range_km: float | None = Field(None, ge=20, le=1000, description="For electric cars: routes longer than 80% of this are removed.")


class Preferences(Model):
    """Soft priorities change ranking weights; avoid, exclude_modes and limits are hard constraints."""

    priorities: list[Priority] = Field(default_factory=list, max_length=3, description="Most important first.")
    avoid: list[Avoid] = Field(default_factory=list, description="Things no option may use.")
    exclude_modes: list[ModeLabel] = Field(default_factory=list, description="Modes the traveller will not use.")
    limits: Limits = Field(default_factory=Limits, description="Hard limits. Options that break one are removed.")
    traveller: Traveller = Field(default_factory=Traveller, description="Who is travelling.")
    vehicle: Vehicle = Field(default_factory=Vehicle, description="The car, for cost and range checks.")


class ResolveLocationRequest(Model):
    query: str | None = Field(None, min_length=2, max_length=200, description="Place name or address.")
    point: Location | None = Field(None, description="Reverse lookup: describe this point and return a handle for it.")
    near: Location | None = Field(None, description="Bias text results towards this location.")
    kinds: list[Kind] | None = Field(None, description="Only return these kinds of place.")
    limit: int = Field(3, ge=1, le=10, description="How many candidates to return.")

    @model_validator(mode="after")
    def _query_or_point(self):
        if (self.query is None) == (self.point is None):
            raise ValueError("give exactly one of query or point")
        return self


class RouteOptions(Model):
    avoid: list[Avoid] = Field(default_factory=list, description="Things the route must not use.")
    wheelchair: bool = Field(False, description="Walking routes avoid stairs where mapped. Best effort.")
    walking_speed: Literal["slow", "normal", "fast"] | None = Field(None, description="3.6, 5.1 or 6.2 km/h.")
    bicycle_type: Literal["road", "hybrid", "cross", "mountain"] | None = Field(None, description="Changes speed and which surfaces are acceptable.")
    hill_tolerance: Literal["low", "medium", "high"] | None = Field(None, description="How willing the walker or cyclist is to climb.")
    quiet_roads: bool = Field(False, description="Prefer minor roads, paths and tracks. A proxy for 'scenic'.")


class GetRouteRequest(RouteOptions):
    origin: Location = Field(description="Where the trip starts.")
    destination: Location = Field(description="Where the trip ends.")
    via: list[Location] = Field(default_factory=list, max_length=10, description="Intermediate stops, in order.")
    mode: StreetMode = Field(description="How to travel.")
    time: TimeSpec | None = Field(None, description="When to leave or arrive. Leave out to depart now.")
    alternatives: int = Field(0, ge=0, le=2, description="How many extra alternative routes to ask the engine for.")
    language: str | None = Field(None, pattern=r"^[a-z]{2}(-[A-Z]{2})?$", description="Language of turn instructions, e.g. en-US.")
    include: list[Literal["maneuvers", "geometry"]] = Field(default_factory=list, description="Return the legs of each route with this detail, as get_route_details does, so no second call is needed. Geometry is an encoded polyline with precision 6.")


class MultiModalRequest(Model):
    origin: Location = Field(description="Where the trip starts.")
    destination: Location = Field(description="Where the trip ends.")
    time: TimeSpec | None = Field(None, description="When to leave or arrive. Leave out to depart now.")
    max_transfers: int | None = Field(None, ge=0, le=6, description="Most changes of vehicle allowed.")
    max_walk_m: int | None = Field(None, ge=0, le=100_000, description="Most walking allowed in total.")
    wheelchair: bool = Field(False, description="Ask the provider for wheelchair-accessible connections.")
    num_itineraries: int = Field(3, ge=1, le=5, description="How many itineraries to ask for.")


class MatrixRequest(Model):
    origins: list[Location] = Field(min_length=1, max_length=10, description="Start points (rows of the result).")
    destinations: list[Location] = Field(min_length=1, max_length=25, description="End points (columns of the result).")
    mode: Literal["walk", "bicycle", "car"] = Field(description="How to travel.")


class NearbyPlacesRequest(Model):
    near: Location | None = Field(None, description="Search centre.")
    along_route_id: RouteId | None = Field(None, description="Search a corridor around this route instead.")
    categories: list[Category] = Field(min_length=1, max_length=5, description="Kinds of place to look for.")
    radius_m: int = Field(1000, ge=50, le=5000, description="Search radius, or distance either side of the route.")
    limit: int = Field(5, ge=1, le=20, description="How many places to return.")
    sort_by: Literal["distance", "travel_time"] = Field("distance", description="travel_time asks the engine for real travel times.")
    travel_mode: Literal["walk", "bicycle", "car"] = Field("walk", description="Mode for travel_time sorting.")
    wheelchair_only: bool = Field(False, description="Keep only places tagged wheelchair=yes in OpenStreetMap.")

    @model_validator(mode="after")
    def _one_anchor(self):
        if (self.near is None) == (self.along_route_id is None):
            raise ValueError("give exactly one of near or along_route_id")
        return self


class ElevationProfileRequest(Model):
    route_id: RouteId
    max_points: int = Field(0, ge=0, le=200, description="Profile samples to return; 0 for the summary only.")


class EstimateCostRequest(Model):
    route_ids: list[RouteId] = Field(min_length=1, max_length=10, description="Routes to price.")
    adults: int = Field(1, ge=1, le=9, description="Used for per-person transit fares.")
    children: int = Field(0, ge=0, le=9)
    fuel_type: Literal["petrol", "diesel", "hybrid", "electric"] | None = Field(None, description="For car routes. Default petrol.")
    consumption_per_100km: float | None = Field(None, gt=0, le=60, description="Litres, or kWh for electric, if the traveller knows it.")


class RankRoutesRequest(Model):
    route_ids: list[RouteId] = Field(min_length=1, max_length=10, description="Routes to compare.")
    preferences: Preferences = Field(default_factory=Preferences, description="What the traveller wants. See the shared objects above.")
    use_weather: bool = Field(True, description="Add a penalty for rain on walking and cycling options, when a weather provider is configured.")


class ValidateRouteRequest(Model):
    route_id: RouteId
    preferences: Preferences = Field(default_factory=Preferences, description="What the traveller wants. See the shared objects above.")


class TransportOptionsRequest(Model):
    origin: Location = Field(description="Where the trip starts.")
    destination: Location = Field(description="Where the trip ends.")
    time: TimeSpec | None = Field(None, description="When to leave or arrive. Leave out to depart now.")
    modes: list[ModeLabel] | None = Field(None, description="Default: every mode the region offers.")
    wheelchair: bool = Field(False, description="Walking routes avoid stairs where mapped. Best effort.")


class OptimizeRouteRequest(Model):
    origin: Location = Field(description="Where the trip starts.")
    destination: Location = Field(description="Where the trip ends.")
    time: TimeSpec | None = Field(None, description="When to leave or arrive. Leave out to depart now.")
    modes: list[StreetMode] = Field(min_length=1, max_length=4, description="Modes to tune.")
    preferences: Preferences = Field(description="What the traveller wants. See the shared objects above.")


class PlanJourneyRequest(Model):
    origin: Location = Field(description="Where the trip starts.")
    destination: Location = Field(description="Where the trip ends.")
    time: TimeSpec | None = Field(None, description="When to leave or arrive. Leave out to depart now.")
    preferences: Preferences = Field(default_factory=Preferences, description="What the traveller wants. See the shared objects above.")
    max_options: int = Field(3, ge=1, le=5, description="How many ranked options to return.")
    include: list[Literal["cost", "weather"]] = Field(default_factory=lambda: ["cost", "weather"], description="Extras to return. Default: both. Costs always count towards ranking and limits; weather is used only when a provider is configured.")


class WeatherRequest(Model):
    route_ids: list[RouteId] = Field(min_length=1, max_length=5, description="Routes to get the forecast for.")


class RouteDetailsRequest(Model):
    route_id: RouteId
    include: list[Literal["maneuvers", "geometry", "stops"]] = Field(default_factory=list, description="Extra detail per leg. Geometry is an encoded polyline with precision 6.")
