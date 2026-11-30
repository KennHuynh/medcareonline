"""Search real US clinicians in the CMS NPI Registry (https://npiregistry.cms.hhs.gov)."""

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from urllib.parse import quote_plus

import httpx

from app import geo

API_URL = "https://npiregistry.cms.hhs.gov/api/"
TIMEOUT = 10.0
CACHE_SECONDS = 15 * 60
MAX_RESULTS = 50


@dataclass(frozen=True)
class Specialty:
    label: str
    queries: tuple[str, ...]  # taxonomy_description values sent to the registry
    # Accepted primary taxonomies: equal to an entry or starting with entry + ",";
    # entries written "=x" must match exactly.
    accept: tuple[str, ...]
    # NUCC taxonomy code prefixes, used when a record's description is blank (it happens).
    codes: tuple[str, ...] = ()
    # Subcategories that match `accept` but don't see patients by appointment.
    exclude: tuple[str, ...] = ()
    # Also match a secondary taxonomy, for board certifications usually held alongside
    # another specialty (most sleep doctors are pulmonologists or neurologists first).
    any_taxonomy: bool = False


SPECIALTIES: dict[str, Specialty] = {
    "primary-care": Specialty(
        "Primary care", ("Family Medicine", "Internal Medicine"),
        ("=Family Medicine", "=Internal Medicine", "=Family Medicine, Adult Medicine",
         "=General Practice")),
    "pediatrics": Specialty(
        "Pediatrics", ("Pediatrics",), ("Pediatrics",),
        exclude=("Pediatrics, Pediatric Emergency Medicine",
                 "Pediatrics, Neonatal-Perinatal Medicine",
                 "Pediatrics, Pediatric Critical Care Medicine",
                 "Pediatrics, Hospice and Palliative")),
    "cardiology": Specialty(
        "Cardiology", ("Cardiovascular Disease",),
        ("Internal Medicine, Cardiovascular Disease",
         "Internal Medicine, Interventional Cardiology",
         "Internal Medicine, Clinical Cardiac Electrophysiology",
         "Internal Medicine, Advanced Heart Failure and Transplant Cardiology")),
    "dermatology": Specialty("Dermatology", ("Dermatology",), ("Dermatology",),
                             exclude=("Dermatology, Dermatopathology",)),
    "obgyn": Specialty("OB-GYN", ("Obstetrics & Gynecology",), ("Obstetrics & Gynecology",)),
    "orthopedics": Specialty("Orthopedics", ("Orthopaedic Surgery",), ("Orthopaedic Surgery",)),
    "neurology": Specialty(
        "Neurology", ("Neurology",),
        ("Psychiatry & Neurology, Neurology",
         "Psychiatry & Neurology, Neurology with Special Qualifications in Child Neurology",
         "Psychiatry & Neurology, Epilepsy"),
        codes=("2084N040",)),
    "psychiatry": Specialty(
        "Psychiatry", ("Psychiatry",),
        ("Psychiatry & Neurology, Psychiatry",
         "Psychiatry & Neurology, Child & Adolescent Psychiatry",
         "Psychiatry & Neurology, Addiction Psychiatry",
         "Psychiatry & Neurology, Geriatric Psychiatry"),
        codes=("2084P080",)),
    "psychology": Specialty("Psychology / therapy", ("Psychologist",), ("Psychologist",)),
    "ophthalmology": Specialty("Ophthalmology (eyes)", ("Ophthalmology",), ("Ophthalmology",)),
    "ent": Specialty("Ear, nose & throat", ("Otolaryngology",), ("Otolaryngology",)),
    "endocrinology": Specialty(
        "Endocrinology", ("Endocrinology, Diabetes & Metabolism",),
        ("Internal Medicine, Endocrinology",)),
    "gastroenterology": Specialty(
        "Gastroenterology", ("Gastroenterology",),
        ("Internal Medicine, Gastroenterology", "Internal Medicine, Hepatology",
         "Internal Medicine, Transplant Hepatology", "Pediatrics, Pediatric Gastroenterology")),
    "pulmonology": Specialty(
        "Pulmonology (lungs)", ("Pulmonary Disease",), ("Internal Medicine, Pulmonary Disease",)),
    "rheumatology": Specialty(
        "Rheumatology", ("Rheumatology",), ("Internal Medicine, Rheumatology",)),
    "oncology": Specialty(
        "Oncology", ("Hematology & Oncology",),
        ("Internal Medicine, Hematology & Oncology", "Internal Medicine, Medical Oncology",
         "Internal Medicine, Hematology", "Pediatrics, Pediatric Hematology-Oncology")),
    "nephrology": Specialty(
        "Nephrology (kidneys)", ("Nephrology",), ("Internal Medicine, Nephrology",)),
    "urology": Specialty("Urology", ("Urology",), ("Urology",)),
    "sleep-medicine": Specialty(
        "Sleep medicine", ("Sleep Medicine",),
        ("Internal Medicine, Sleep Medicine", "Psychiatry & Neurology, Sleep Medicine",
         "Family Medicine, Sleep Medicine", "Pediatrics, Sleep Medicine",
         "Otolaryngology, Sleep Medicine"),
        any_taxonomy=True),
    "allergy": Specialty(
        "Allergy & immunology", ("Allergy & Immunology",),
        ("Allergy & Immunology", "Internal Medicine, Allergy & Immunology",
         "Pediatrics, Pediatric Allergy/Immunology")),
    "infectious-disease": Specialty(
        "Infectious disease", ("Infectious Disease",), ("Internal Medicine, Infectious Disease",)),
    "podiatry": Specialty("Podiatry (feet)", ("Podiatrist",), ("Podiatrist",), codes=("213E",)),
}


class RegistryError(Exception):
    """The registry couldn't be reached or returned an error."""


@dataclass(frozen=True)
class Provider:
    npi: str
    name: str
    specialty: str
    address: str
    city_state_zip: str
    phone: str
    miles: float

    @property
    def maps_url(self) -> str:
        return "https://www.google.com/maps/search/?api=1&query=" + quote_plus(
            f"{self.address}, {self.city_state_zip}")

    @property
    def registry_url(self) -> str:
        return f"https://npiregistry.cms.hhs.gov/provider-view/{self.npi}"

    @property
    def tel(self) -> str:
        return "".join(ch for ch in self.phone if ch.isdigit())


def accepts(spec: Specialty, desc: str, code: str = "") -> bool:
    if not desc:
        return bool(code) and code.startswith(spec.codes) if spec.codes else False
    if desc.startswith(spec.exclude) if spec.exclude else False:
        return False
    for a in spec.accept:
        if a.startswith("="):
            if desc == a[1:]:
                return True
        elif desc == a or desc.startswith(a + ","):
            return True
    return False


def _title(s: str) -> str:
    return " ".join(w.capitalize() if w.isupper() or w.islower() else w for w in s.split())


def _short_specialty(desc: str) -> str:
    # "Internal Medicine, Cardiovascular Disease" -> "Cardiovascular Disease"
    return desc.split(", ", 1)[1] if ", " in desc else desc


_cache: dict[str, tuple[float, list[dict]]] = {}
_cache_lock = threading.Lock()


def _fetch(params: dict) -> list[dict]:
    key = repr(sorted(params.items()))
    with _cache_lock:
        hit = _cache.get(key)
        if hit and time.monotonic() - hit[0] < CACHE_SECONDS:
            return hit[1]
    try:
        r = httpx.get(API_URL, params={"version": "2.1", **params}, timeout=TIMEOUT)
        r.raise_for_status()
        data = r.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise RegistryError(str(exc)) from exc
    if data.get("Errors"):
        raise RegistryError(str(data["Errors"]))
    results = data.get("results") or []
    with _cache_lock:
        if len(_cache) > 500:
            _cache.clear()
        _cache[key] = (time.monotonic(), results)
    return results


def _to_provider(rec: dict, spec: Specialty, origin: geo.Place) -> Provider | None:
    basic = rec.get("basic") or {}
    if basic.get("status", "A") != "A":
        return None
    taxonomies = rec.get("taxonomies", [])
    primary = next((t for t in taxonomies if t.get("primary")), None)
    candidates = taxonomies if spec.any_taxonomy else [primary] if primary else []
    matched = next((t for t in candidates
                    if accepts(spec, t.get("desc") or "", t.get("code") or "")), None)
    if matched is None:
        return None
    locations = [a for a in rec.get("addresses", []) if a.get("address_purpose") == "LOCATION"]
    locations += rec.get("practiceLocations") or []
    best, best_miles = None, None
    for a in locations:
        if a.get("country_code", "US") != "US":
            continue
        place = geo.zip_place(a.get("postal_code", ""))
        if place is None:
            continue
        d = geo.miles_between(origin.lat, origin.lon, place.lat, place.lon)
        if best_miles is None or d < best_miles:
            best, best_miles = a, d
    if best is None:
        return None
    name = _title(f"{basic.get('first_name', '')} {basic.get('last_name', '')}".strip())
    credential = basic.get("credential", "").replace(".", "").strip()
    if credential:
        name = f"{name}, {credential}"
    street = _title(" ".join(filter(None, [best.get("address_1"), best.get("address_2")])))
    zip5 = best.get("postal_code", "")[:5]
    return Provider(
        npi=rec.get("number", ""),
        name=name,
        specialty=_short_specialty(matched.get("desc") or spec.label),
        address=street,
        city_state_zip=f"{_title(best.get('city', ''))}, {best.get('state', '')} {zip5}",
        phone=best.get("telephone_number", ""),
        miles=round(best_miles, 1),
    )


def search(specialty_key: str, origin: geo.Place, radius: float) -> list[Provider]:
    """Active clinicians of a specialty practicing within `radius` miles, nearest first."""
    spec = SPECIALTIES[specialty_key]
    # The registry returns at most 200 matches per query, in no particular order, so a
    # wide-area query alone can miss the closest doctors in dense cities. Query the exact
    # ZIP codes nearest the patient as well as the surrounding 3-digit ZIP areas.
    areas = geo.zips_near(origin, radius)
    areas += [f"{prefix}*" for prefix in geo.zip3_prefixes_near(origin, radius)]
    jobs = [
        {"enumeration_type": "NPI-1", "taxonomy_description": q, "postal_code": area, "limit": 200}
        for q in spec.queries
        for area in areas
    ]
    with ThreadPoolExecutor(max_workers=min(8, len(jobs))) as pool:
        batches = list(pool.map(_fetch, jobs))
    found: dict[str, Provider] = {}
    for rec in (r for batch in batches for r in batch):
        p = _to_provider(rec, spec, origin)
        if p and p.miles <= radius and p.npi not in found:
            found[p.npi] = p
    return sorted(found.values(), key=lambda p: (p.miles, p.name))[:MAX_RESULTS]
