from datetime import timedelta

from conftest import PASSWORD, register, slot
from sqlalchemy import select

from app import analytics
from app.admin import list_admins, set_admin
from app.database import SessionLocal
from app.models import Event, User, utcnow

BROWSER = {"user-agent": "Mozilla/5.0 (Windows NT 10.0) Firefox/140.0"}


def make_admin(client):
    email, _ = register(client, name="Ada Admin")
    assert "is now an admin" in set_admin(email, True)
    return email


def events(kind=None):
    with SessionLocal() as db:
        stmt = select(Event).order_by(Event.id)
        if kind:
            stmt = stmt.where(Event.kind == kind)
        return db.scalars(stmt).all()


# --- access ------------------------------------------------------------------------------

def test_admin_page_is_hidden_from_everyone_else(client):
    assert client.get("/admin", follow_redirects=False).headers["location"] == "/login"
    register(client)
    page = client.get("/admin")
    assert page.status_code == 404  # signed-in non-admins can't tell it exists
    assert 'href="/admin"' not in client.get("/").text


def test_admin_sees_the_dashboard_and_nav_link(client):
    make_admin(client)
    page = client.get("/admin")
    assert page.status_code == 200 and "<h1>Analytics</h1>" in page.text
    assert 'href="/admin"' in client.get("/").text


def test_grant_and_revoke_from_the_command_line(client):
    email, _ = register(client)
    assert "No account for nobody@example.com" in set_admin("nobody@example.com", True)
    set_admin(email.upper(), True)
    assert list_admins() == [email]
    set_admin(email, False)
    assert list_admins() == []
    assert client.get("/admin").status_code == 404


def test_unknown_range_falls_back_to_30_days(client):
    make_admin(client)
    assert "Last 30 days" in client.get("/admin?days=12345").text
    assert "Last 30 days" in client.get("/admin?days=abc").text


# --- tracking ----------------------------------------------------------------------------

def test_page_views_store_route_templates_not_urls(client):
    client.get("/doctors/3", headers=BROWSER)
    client.get("/doctors/nearby?specialty=psychiatry&describe=I+feel+anxious", headers=BROWSER)
    paths = [e.path for e in events("page_view")]
    assert paths == ["/doctors/{doctor_id}", "/doctors/nearby"]
    stored = " ".join(str(vars(e)) for e in events())
    assert "anxious" not in stored and "testclient" not in stored  # no query text, no UA
    assert all(len(e.visitor) == 32 and "." not in e.visitor for e in events("page_view"))


def test_not_tracked_static_health_admin_bots_errors_posts(client):
    make_admin(client)
    before = len(events("page_view"))
    client.get("/static/style.css", headers=BROWSER)
    client.get("/health", headers=BROWSER)
    client.get("/admin", headers=BROWSER)
    client.get("/doctors/9999", headers=BROWSER)  # 404
    client.get("/doctors", headers={"user-agent": "Googlebot/2.1"})
    client.get("/doctors", headers={"user-agent": ""})
    assert len(events("page_view")) == before


def test_same_visitor_same_day_shares_a_code_and_signed_in_views_are_attributed(client):
    client.get("/doctors", headers=BROWSER)
    client.get("/login", headers=BROWSER)
    anon = events("page_view")
    assert anon[0].visitor == anon[1].visitor and anon[0].user_id is None

    other = {"user-agent": "Mozilla/5.0 (Macintosh) Safari/605.1"}
    client.get("/doctors", headers=other)
    assert events("page_view")[-1].visitor != anon[0].visitor

    email, _ = register(client)
    client.get("/appointments", headers=BROWSER)
    with SessionLocal() as db:
        uid = db.scalar(select(User.id).where(User.email == email))
    assert events("page_view")[-1].user_id == uid


def test_logins_are_recorded_with_method(client):
    email, _ = register(client)
    client.post("/logout")
    client.post("/login", data={"email": email, "password": "wrong-password"})
    client.post("/login", data={"email": email, "password": PASSWORD})
    assert [e.detail for e in events("login")] == ["password", "password"]  # sign-up + login


def test_deleting_an_account_unlinks_its_activity(client):
    email, _ = register(client)
    client.get("/appointments", headers=BROWSER)
    client.post("/account/delete", data={"password": PASSWORD})
    assert events() and all(e.user_id is None for e in events())


# --- numbers -----------------------------------------------------------------------------

def add_event(db, days_ago, kind="page_view", path="/doctors", visitor="v1", user_id=None,
              detail=None):
    db.add(Event(created_at=utcnow() - timedelta(days=days_ago, hours=1), kind=kind,
                 path=path, visitor=visitor, user_id=user_id, detail=detail))


def test_report_counts(client):
    register(client)
    client.post("/appointments", data={"doctor_id": 1, "starts_at": slot(7), "reason": "x"})
    with SessionLocal() as db:
        db.query(Event).delete()
        uid = db.scalar(select(User.id))
        # this period: 3 visitors on one day (one visits twice), 2 on another
        for v in ("a", "b", "c", "a"):
            add_event(db, 2, visitor=v)
        add_event(db, 5, path="/doctors/{doctor_id}", visitor="a", user_id=uid)
        add_event(db, 5, path="/doctors/{doctor_id}", visitor="d")
        add_event(db, 5, kind="login", path=None, user_id=uid, detail="google")
        # previous period: 1 page view, 1 visitor
        add_event(db, 40, visitor="old")
        db.commit()
        report = analytics.build_report(db, 30)

    tiles = {t.label: t for t in report.tiles}
    assert tiles["Page views"].value == "6" and tiles["Page views"].delta == "+500%"
    assert tiles["Visitor-days"].value == "5"  # 3 + 2, not 4 unique codes
    assert tiles["Active users"].value == "1"
    assert tiles["New sign-ups"].value == "1"
    assert tiles["Sign-ins"].value == "1"
    assert report.hero_value == "0.2"  # 5 visitor-days / 30 days
    assert [(r.label, r.value) for r in report.top_pages] == [
        ("MedCare doctors", 4), ("Doctor profile", 2)]
    assert [(r.label, r.value) for r in report.sign_in_methods] == [("Google", 1)]
    care = {t.label: t for t in report.care_tiles}
    assert care["Appointments booked"].value == "1" and care["Cancellation rate"].value == "0%"

    title, unit, visitors, narrow = report.charts[0]
    assert len(visitors.bars) == 30 and visitors.total == 5 and visitors.peak == 3
    assert narrow.width < visitors.width and narrow.total == visitors.total


def test_empty_report_renders(client):
    make_admin(client)
    with SessionLocal() as db:
        db.query(Event).delete()
        db.commit()
    page = client.get("/admin?days=7")
    assert page.status_code == 200 and "No page views in this period yet" in page.text


def test_column_chart_geometry():
    days = [(utcnow().date() - timedelta(days=i), v) for i, v in enumerate([0, 3, 7, 10])]
    c = analytics.column_chart(days)
    assert c.bars[0].path == ""  # zero draws nothing
    assert all(b.w <= 24 for b in c.bars)  # bar thickness cap
    assert max(b.h for b in c.bars) <= c.plot_bottom - c.plot_top
    assert [label for _, label in c.ticks][-1] in {"10", "12"}  # clean tick values
