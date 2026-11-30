import httpx
import pytest
from conftest import register

from app import gemini, geo, npi
from app.security import gemini_limiter


def record(npi_number, first, last, desc, zip_code, purpose="LOCATION", status="A",
           credential="M.D.", phone="626-555-0100"):
    return {
        "number": npi_number,
        "basic": {"first_name": first, "last_name": last, "credential": credential,
                  "status": status},
        "taxonomies": [{"desc": desc, "primary": True}],
        "addresses": [{"address_purpose": purpose, "address_1": "100 MAIN ST STE 2",
                       "city": "PASADENA", "state": "CA", "postal_code": zip_code + "1234",
                       "country_code": "US", "telephone_number": phone}],
        "practiceLocations": [],
    }


REGISTRY = [
    record("1", "MAYA", "LEE", "Psychiatry & Neurology, Psychiatry", "91101"),
    record("2", "OMAR", "DIAZ", "Psychiatry & Neurology, Neurology", "91101"),  # wrong specialty
    # inactive
    record("3", "ANA", "KIM", "Psychiatry & Neurology, Psychiatry", "91106", status="D"),
    record("4", "LIV", "PARK", "Psychiatry & Neurology, Psychiatry", "91106", purpose="MAILING"),
    record("5", "RAJ", "SHAH", "Psychiatry & Neurology, Child & Adolescent Psychiatry", "91106"),
    record("6", "TOM", "FAR", "Psychiatry & Neurology, Psychiatry", "92101"),  # San Diego
    record("1", "MAYA", "LEE", "Psychiatry & Neurology, Psychiatry", "91101"),  # duplicate
    {"number": "7", "basic": {}, "taxonomies": [{"desc": None, "primary": True}],
     "addresses": []},  # sparse record, as the real registry sometimes returns
]


@pytest.fixture()
def registry(monkeypatch):
    calls = []

    def fake_fetch(params):
        calls.append(params)
        return REGISTRY

    monkeypatch.setattr(npi, "_fetch", fake_fetch)
    return calls


@pytest.fixture()
def fake_gemini(monkeypatch):
    """Point the app at a fake Gemini that answers with `fake_gemini.reply`."""
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    state = {"reply": {}, "requests": [], "fail": False, "busy": set(), "slow": set()}

    def fake_post(url, headers, json, timeout):
        state["requests"].append({"url": url, "headers": headers, "json": json})
        request = httpx.Request("POST", url)
        if state["fail"]:
            raise httpx.ConnectError("down", request=request)
        if json["model"] in state["slow"]:
            raise httpx.ReadTimeout("slow", request=request)
        if json["model"] in state["busy"]:
            return httpx.Response(503, request=request, json={"error": {"message": "busy"}})
        content = state["reply"] if isinstance(state["reply"], str) else __import__(
            "json").dumps(state["reply"])
        return httpx.Response(200, request=request,
                              json={"choices": [{"message": {"content": content}}]})

    monkeypatch.setattr(gemini.httpx, "post", fake_post)
    return state


# --- geo -------------------------------------------------------------------------------

def test_resolve_locations():
    assert geo.resolve("91101").zip == "91101"
    assert geo.resolve(" 91101-1234 ").zip == "91101"
    assert geo.resolve("pasadena, ca").label == "Pasadena, CA"
    assert geo.resolve("00000") is None
    assert geo.resolve("Atlantis, ZZ") is None
    assert geo.nearest_zip(34.15, -118.14).zip.startswith("911")
    assert geo.nearest_zip(51.5, -0.12) is None  # London is not in the US


def test_distance_is_sensible():
    pasadena, downtown_la = geo.resolve("91101"), geo.resolve("90012")
    d = geo.miles_between(pasadena.lat, pasadena.lon, downtown_la.lat, downtown_la.lon)
    assert 7 < d < 12


# --- registry filtering ------------------------------------------------------------------

def test_search_filters_sorts_and_dedupes(registry):
    results = npi.search("psychiatry", geo.resolve("91101"), 10)
    assert [p.npi for p in results] == ["1", "5"]  # nearest first, one each
    first = results[0]
    assert first.name == "Maya Lee, MD"
    assert first.specialty == "Psychiatry"
    assert first.address == "100 Main St Ste 2"
    assert first.tel == "6265550100"
    assert "google.com/maps" in first.maps_url and "100+Main+St" in first.maps_url
    assert results[1].specialty == "Child & Adolescent Psychiatry"
    # nearest exact ZIPs plus wider 3-digit areas were queried
    areas = {c["postal_code"] for c in registry}
    assert "91101" in areas and "911*" in areas


def test_primary_care_excludes_subspecialists():
    spec = npi.SPECIALTIES["primary-care"]
    assert npi.accepts(spec, "Internal Medicine")
    assert npi.accepts(spec, "Family Medicine")
    assert not npi.accepts(spec, "Internal Medicine, Cardiovascular Disease")
    assert npi.accepts(npi.SPECIALTIES["dermatology"], "Dermatology, MOHS-Micrographic Surgery")
    # lab-only and hospital-only subspecialties don't take patient appointments
    assert not npi.accepts(npi.SPECIALTIES["dermatology"], "Dermatology, Dermatopathology")
    assert not npi.accepts(
        npi.SPECIALTIES["pediatrics"], "Pediatrics, Pediatric Emergency Medicine")
    assert not npi.accepts(npi.SPECIALTIES["psychiatry"], "Psychiatry & Neurology, Neurology")
    neuro = npi.SPECIALTIES["neurology"]
    assert npi.accepts(
        neuro, "Psychiatry & Neurology, Neurology with Special Qualifications in Child Neurology")
    # some registry records have a taxonomy code but a blank description
    assert npi.accepts(npi.SPECIALTIES["podiatry"], "", "213ES0131X")
    assert not npi.accepts(npi.SPECIALTIES["dermatology"], "", "207N00000X")


def test_registry_errors_are_reported(monkeypatch):
    def boom(url, params, timeout):
        raise httpx.ConnectError("down", request=httpx.Request("GET", url))

    monkeypatch.setattr(npi.httpx, "get", boom)
    npi._cache.clear()
    with pytest.raises(npi.RegistryError):
        npi.search("dermatology", geo.resolve("10027"), 5)


# --- page --------------------------------------------------------------------------------

def test_nearby_page_shows_results(client, registry):
    page = client.get("/doctors/nearby?specialty=psychiatry&location=91101&radius=10")
    assert page.status_code == 200
    assert "Maya Lee, MD" in page.text and "Raj Shah, MD" in page.text
    assert "Omar Diaz" not in page.text and "Tom Far" not in page.text
    assert 'href="tel:6265550100"' in page.text
    assert "within 10 miles of Pasadena, CA 91101" in page.text


def test_form_submission_with_empty_coordinates(client, registry):
    # exactly what the browser sends when "Use my location" wasn't used
    page = client.get("/doctors/nearby?specialty=psychiatry&location=91101&radius=10&lat=&lon=")
    assert page.status_code == 200 and "Maya Lee, MD" in page.text
    junk = client.get("/doctors/nearby?specialty=psychiatry&location=91101&lat=nan&lon=abc")
    assert junk.status_code == 200 and "Maya Lee, MD" in junk.text


def test_nearby_page_validation(client, registry):
    assert "Find doctors near you" in client.get("/doctors/nearby").text
    assert not registry  # no search until there's something to search for
    bad = client.get("/doctors/nearby?specialty=psychiatry&location=nowhere").text
    assert "find that location" in bad
    missing = client.get("/doctors/nearby?location=91101").text
    assert "Choose a specialty" in missing
    weird = client.get("/doctors/nearby?specialty=psychiatry&location=91101&radius=9999").text
    assert "within 10 miles" in weird  # unknown radius falls back to the default


def test_nearby_with_browser_location(client, registry):
    page = client.get("/doctors/nearby?specialty=psychiatry&lat=34.15&lon=-118.14").text
    assert "your location (near 911" in page
    abroad = client.get("/doctors/nearby?specialty=psychiatry&lat=51.5&lon=-0.12").text
    assert "doesn&#39;t look like it&#39;s in the US" in abroad


def test_nearby_reports_registry_outage(client, monkeypatch):
    def down(*a, **k):
        raise npi.RegistryError("down")

    monkeypatch.setattr(npi, "search", down)
    page = client.get("/doctors/nearby?specialty=psychiatry&location=91101").text
    assert "registry isn&#39;t responding" in page


def test_doctors_page_links_to_nearby(client):
    assert 'href="/doctors/nearby"' in client.get("/doctors").text


# --- Gemini assistant --------------------------------------------------------------------

def test_assistant_hidden_without_key(client, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    register(client)
    assert 'name="describe"' not in client.get("/doctors/nearby").text


def test_assistant_requires_login(client, fake_gemini):
    page = client.get("/doctors/nearby").text
    assert 'name="describe"' not in page and "to describe your symptoms" in page
    client.get("/doctors/nearby?describe=knee+pain&location=91101")
    assert fake_gemini["requests"] == []  # never called for guests


def test_assistant_picks_specialty_and_location(client, registry, fake_gemini):
    register(client)
    fake_gemini["reply"] = {"specialty": "psychiatry", "location": "Pasadena, CA",
                            "urgent": False, "reason": "A psychiatrist can help with this."}
    page = client.get("/doctors/nearby?describe=I+feel+anxious+all+the+time,+Pasadena").text
    assert "Suggested: Psychiatry" in page and "A psychiatrist can help" in page
    assert "Maya Lee, MD" in page
    assert "not medical advice" in page

    sent = fake_gemini["requests"][0]
    assert sent["headers"]["Authorization"] == "Bearer test-key"
    assert sent["json"]["messages"][1]["content"].startswith("I feel anxious")


def test_assistant_does_not_override_user_choices(client, registry, fake_gemini):
    register(client)
    fake_gemini["reply"] = {"specialty": "cardiology", "location": "10027", "urgent": False,
                            "reason": "x"}
    page = client.get("/doctors/nearby?describe=x&specialty=psychiatry&location=91101").text
    assert "of Pasadena, CA 91101" in page and "Psychiatry results" in page


def test_assistant_urgent_banner(client, registry, fake_gemini):
    register(client)
    fake_gemini["reply"] = {"specialty": "cardiology", "location": "", "urgent": True,
                            "reason": "Chest pain needs urgent care."}
    page = client.get("/doctors/nearby?describe=crushing+chest+pain").text
    assert "call 911 now" in page
    assert "Choose a specialty" not in page  # no nagging during an emergency


def test_assistant_bad_output_is_ignored(client, registry, fake_gemini):
    register(client)
    fake_gemini["reply"] = {"specialty": "brain-surgery-at-home", "location": 42,
                            "urgent": "yes", "reason": None}
    page = client.get("/doctors/nearby?describe=hmm&location=91101").text
    assert "No specialty suggested" in page and "call 911" not in page

    fake_gemini["reply"] = "not json at all"
    page = client.get("/doctors/nearby?describe=hmm&location=91101").text
    assert "assistant isn&#39;t available" in page


def test_assistant_outage_falls_back(client, registry, fake_gemini):
    register(client)
    fake_gemini["fail"] = True
    page = client.get("/doctors/nearby?describe=rash&specialty=dermatology&location=91101")
    assert page.status_code == 200 and "assistant isn&#39;t available" in page.text


def test_assistant_is_rate_limited(client, registry, fake_gemini):
    register(client)
    fake_gemini["reply"] = {"specialty": "psychiatry", "location": "", "urgent": False,
                            "reason": "ok"}
    for _ in range(gemini_limiter.max_events):
        client.get("/doctors/nearby?describe=x&location=91101")
    page = client.get("/doctors/nearby?describe=x&location=91101").text
    assert "used the assistant a lot" in page
    assert len(fake_gemini["requests"]) == gemini_limiter.max_events


def test_assistant_falls_back_to_backup_model(client, registry, fake_gemini):
    register(client)
    fake_gemini["reply"] = {"specialty": "psychiatry", "location": "91101", "urgent": False,
                            "reason": "ok"}
    fake_gemini["busy"] = {gemini.MODEL}
    page = client.get("/doctors/nearby?describe=anxious").text
    assert "Suggested: Psychiatry" in page
    assert [r["json"]["model"] for r in fake_gemini["requests"]] == [
        gemini.MODEL, gemini.FALLBACK_MODEL]

    fake_gemini["requests"].clear()
    fake_gemini["busy"], fake_gemini["slow"] = set(), {gemini.MODEL}
    assert "Suggested: Psychiatry" in client.get("/doctors/nearby?describe=anxious").text

    fake_gemini["busy"] = {gemini.MODEL, gemini.FALLBACK_MODEL}
    fake_gemini["slow"] = set()
    assert "assistant isn&#39;t available" in client.get("/doctors/nearby?describe=x").text


def test_assistant_does_not_retry_bad_requests(client, registry, fake_gemini, monkeypatch):
    register(client)

    def not_found(url, headers, json, timeout):
        fake_gemini["requests"].append(json)
        return httpx.Response(404, request=httpx.Request("POST", url))

    monkeypatch.setattr(gemini.httpx, "post", not_found)
    assert "assistant isn&#39;t available" in client.get("/doctors/nearby?describe=x").text
    assert len(fake_gemini["requests"]) == 1  # a retired model won't fix itself on retry


def test_sleep_medicine_matches_secondary_certifications(registry, monkeypatch):
    pulm = "Internal Medicine, Pulmonary Disease"
    pulmonologist_sleep = record("8", "SAM", "REED", pulm, "91101")
    pulmonologist_sleep["taxonomies"].append(
        {"desc": "Internal Medicine, Sleep Medicine", "primary": False})
    plain_pulmonologist = record("9", "PAT", "LOW", pulm, "91101")
    monkeypatch.setattr(npi, "_fetch", lambda params: [pulmonologist_sleep, plain_pulmonologist])
    results = npi.search("sleep-medicine", geo.resolve("91101"), 10)
    assert [(p.npi, p.specialty) for p in results] == [("8", "Sleep Medicine")]
    # other specialties still match on the primary taxonomy only
    assert {p.npi for p in npi.search("pulmonology", geo.resolve("91101"), 10)} == {"8", "9"}
