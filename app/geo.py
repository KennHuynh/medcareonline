"""US ZIP code coordinates (bundled with the `zipcodes` package, no network needed)."""

import math
import re
from dataclasses import dataclass
from functools import cache

ZIP_RE = re.compile(r"^\s*(\d{5})(?:-\d{4})?\s*$")
CITY_STATE_RE = re.compile(r"^\s*([A-Za-z .'-]+?)\s*,\s*([A-Za-z]{2})\s*$")


@dataclass(frozen=True)
class Place:
    zip: str
    lat: float
    lon: float
    label: str


@cache
def _index() -> tuple[dict[str, Place], dict[tuple[str, str], list[Place]]]:
    import zipcodes

    by_zip: dict[str, Place] = {}
    by_city: dict[tuple[str, str], list[Place]] = {}
    for z in zipcodes.list_all():
        try:
            lat, lon = float(z["lat"]), float(z["long"])
        except (TypeError, ValueError):
            continue
        place = Place(z["zip_code"], lat, lon, f"{z['city']}, {z['state']} {z['zip_code']}")
        by_zip[place.zip] = place
        if z.get("active", True):
            by_city.setdefault((z["city"].lower(), z["state"].upper()), []).append(place)
    return by_zip, by_city


def miles_between(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 3958.8  # Earth radius in miles
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def zip_place(zip_code: str) -> Place | None:
    return _index()[0].get(zip_code[:5])


def nearest_zip(lat: float, lon: float) -> Place | None:
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return None
    best = min(_index()[0].values(), key=lambda p: miles_between(lat, lon, p.lat, p.lon))
    return best if miles_between(lat, lon, best.lat, best.lon) < 60 else None  # US only


def resolve(text: str) -> Place | None:
    """A 5-digit ZIP or "City, ST" -> a point to search around."""
    if m := ZIP_RE.match(text):
        return zip_place(m.group(1))
    if m := CITY_STATE_RE.match(text):
        city, state = m.group(1).strip().lower(), m.group(2).upper()
        places = _index()[1].get((city, state))
        if places:
            lat = sum(p.lat for p in places) / len(places)
            lon = sum(p.lon for p in places) / len(places)
            center = min(places, key=lambda p: miles_between(lat, lon, p.lat, p.lon))
            return Place(center.zip, lat, lon, f"{m.group(1).strip().title()}, {state}")
    return None


def zip3_prefixes_near(place: Place, radius: float, limit: int = 4) -> list[str]:
    """3-digit ZIP prefixes with any ZIP inside the radius, nearest first."""
    nearest: dict[str, float] = {}
    for p in _index()[0].values():
        d = miles_between(place.lat, place.lon, p.lat, p.lon)
        if d <= radius and d < nearest.get(p.zip[:3], math.inf):
            nearest[p.zip[:3]] = d
    nearest.setdefault(place.zip[:3], 0.0)
    return sorted(nearest, key=nearest.get)[:limit]


def zips_near(place: Place, radius: float, limit: int = 8) -> list[str]:
    """The `limit` ZIP codes closest to the place, within the radius."""
    scored = [
        (d, p.zip) for p in _index()[0].values()
        if (d := miles_between(place.lat, place.lon, p.lat, p.lon)) <= radius
    ]
    return [z for _, z in sorted(scored)[:limit]] or [place.zip]
