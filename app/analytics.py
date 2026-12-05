"""Numbers and chart geometry for the admin analytics page.

Everything is aggregate: the page shows counts, never a patient's name, notes, or messages.
Days are clinic-local (CLINIC_TZ); stored timestamps are UTC.
"""

import math
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import CLINIC_TZ
from app.models import Appointment, Event, Message, User, utcnow

RANGES = (7, 30, 90)

PAGE_NAMES = {
    "/": "Home / dashboard",
    "/doctors": "MedCare doctors",
    "/doctors/nearby": "Doctors near me",
    "/doctors/{doctor_id}": "Doctor profile",
    "/appointments": "Appointments",
    "/appointments/new": "Book appointment",
    "/appointments/{appointment_id}/reschedule": "Reschedule",
    "/messages": "Messages",
    "/messages/{doctor_id}": "Message thread",
    "/account": "Account",
    "/login": "Log in",
    "/register": "Sign up",
}


def local_day(utc: datetime) -> date:
    return utc.replace(tzinfo=timezone.utc).astimezone(CLINIC_TZ).date()


# --- chart geometry ---------------------------------------------------------------------

@dataclass
class Bar:
    label: str  # e.g. "Nov 3"
    value: int
    x: float  # left edge of the painted bar
    w: float
    y: float  # top of the bar
    h: float
    slot_x: float  # the full-height hover/focus column
    slot_w: float
    path: str  # 4px rounded data-end, square at the baseline


@dataclass
class ColumnChart:
    width: int
    height: int
    plot_left: int
    plot_top: int
    plot_bottom: int
    bars: list[Bar]
    ticks: list[tuple[float, str]]  # (y, label)
    x_labels: list[tuple[float, str, str]]  # (x, label, text-anchor)
    total: int
    peak: int


def _nice_step(peak: int, max_ticks: int = 4) -> int:
    if peak <= 0:
        return 1
    raw = peak / max_ticks
    magnitude = 10 ** math.floor(math.log10(raw)) if raw >= 1 else 1
    for m in (1, 2, 5, 10):
        if m * magnitude >= raw:
            return max(1, int(m * magnitude))
    return int(10 * magnitude)


def _bar_path(x: float, y: float, w: float, h: float) -> str:
    r = min(4.0, w / 2, h)
    return (f"M{x:.1f},{y + h:.1f}V{y + r:.1f}Q{x:.1f},{y:.1f} {x + r:.1f},{y:.1f}"
            f"H{x + w - r:.1f}Q{x + w:.1f},{y:.1f} {x + w:.1f},{y + r:.1f}V{y + h:.1f}Z")


def column_chart(points: list[tuple[date, int]], width: int = 720,
                 height: int = 200) -> ColumnChart:
    left, right, top, bottom = (40 if width >= 480 else 32), 8, 10, 24
    plot_w, plot_h = width - left - right, height - top - bottom
    peak = max((v for _, v in points), default=0)
    step = _nice_step(peak)
    axis_max = max(step, math.ceil(peak / step) * step)
    base = top + plot_h
    slot = plot_w / max(len(points), 1)
    bar_w = max(1.0, min(24.0, slot - 2))  # <= 24px, 2px surface gap between neighbors

    bars = []
    for i, (d, v) in enumerate(points):
        slot_x = left + i * slot
        h = plot_h * v / axis_max
        x = slot_x + (slot - bar_w) / 2
        bars.append(Bar(f"{d:%b} {d.day}", v, x, bar_w, base - h, h, slot_x, slot,
                        _bar_path(x, base - h, bar_w, h) if v else ""))
    ticks = [(base - plot_h * t / axis_max, f"{t:,}") for t in range(0, axis_max + 1, step)]
    x_labels = []
    if points:
        picks = sorted({0, len(points) // 2, len(points) - 1})
        for i in picks:
            anchor = "start" if i == 0 else "end" if i == len(points) - 1 else "middle"
            x = left + i * slot + (0 if anchor == "start" else slot if anchor == "end"
                                   else slot / 2)
            x_labels.append((x, bars[i].label, anchor))
    return ColumnChart(width, height, left, top, base, bars, ticks, x_labels,
                       sum(v for _, v in points), peak)


# --- metrics ----------------------------------------------------------------------------

@dataclass
class Tile:
    label: str
    value: str
    delta: str = ""  # "+12% vs previous 30 days"
    direction: str = ""  # up | down | flat
    note: str = ""


@dataclass
class Ranked:
    label: str
    value: int
    share: float  # 0..1 of the largest, for the bar width


@dataclass
class Report:
    days: int
    start: date
    end: date
    hero_label: str
    hero_value: str
    hero_note: str
    tiles: list[Tile]
    care_tiles: list[Tile]
    # (title, unit, wide chart, narrow chart): the page shows whichever fits the screen, so
    # axis text stays readable on phones instead of shrinking with a scaled-down drawing.
    charts: list[tuple[str, str, ColumnChart, ColumnChart]] = field(default_factory=list)
    top_pages: list[Ranked] = field(default_factory=list)
    sign_in_methods: list[Ranked] = field(default_factory=list)


def _pct_change(now: int, before: int) -> tuple[str, str]:
    if before == 0:
        return ("New this period", "up") if now else ("", "")
    change = (now - before) / before * 100
    if abs(change) < 0.5:
        return "No change", "flat"
    return f"{change:+.0f}%", "up" if change > 0 else "down"


def _tile(label: str, now: int, before: int, days: int, note: str = "") -> Tile:
    delta, direction = _pct_change(now, before)  # the page says what it compares with
    return Tile(label, f"{now:,}", delta, direction, note)


def _ranked(counter: Counter, names: dict | None = None, limit: int = 8) -> list[Ranked]:
    top = counter.most_common(limit)
    peak = top[0][1] if top else 1
    return [Ranked((names or {}).get(k, k), v, v / peak) for k, v in top]


def build_report(db: Session, days: int = 30) -> Report:
    days = days if days in RANGES else 30
    now = utcnow()
    start, prev_start = now - timedelta(days=days), now - timedelta(days=2 * days)
    end_day = local_day(now)
    day_list = [end_day - timedelta(days=i) for i in range(days - 1, -1, -1)]

    events = db.execute(
        select(Event.created_at, Event.kind, Event.path, Event.visitor, Event.user_id,
               Event.detail).where(Event.created_at >= prev_start)
    ).all()
    cur = [e for e in events if e.created_at >= start]
    prev = [e for e in events if e.created_at < start]
    views = [e for e in cur if e.kind == "page_view"]
    prev_views = [e for e in prev if e.kind == "page_view"]

    def daily_visitors(evts) -> dict[date, int]:
        seen = {(local_day(e.created_at), e.visitor) for e in evts if e.visitor}
        return Counter(d for d, _ in seen)

    def active(evts) -> set[int]:
        return {e.user_id for e in evts if e.user_id is not None}

    visitors_by_day = daily_visitors(views)  # page views only: a login is also a page view
    # Visitor codes change daily, so "unique visitors" over a range is the sum of daily
    # uniques; label it honestly as visitor-days and lead with the daily average.
    visitor_days, prev_visitor_days = sum(visitors_by_day.values()), sum(
        daily_visitors(prev_views).values())
    active_now, active_prev = active(cur), active(prev)
    active_by_day = Counter(d for d, _ in {(local_day(e.created_at), e.user_id)
                                           for e in cur if e.user_id is not None})

    users = db.execute(select(User.id, User.created_at)).all()
    signups = [u for u in users if u.created_at >= start]
    prev_signups = [u for u in users if prev_start <= u.created_at < start]
    signup_days = Counter(local_day(u.created_at) for u in signups)
    returning = {u.id for u in users if u.created_at < start} & active_now

    logins = [e for e in cur if e.kind == "login"]
    prev_logins = [e for e in prev if e.kind == "login"]

    appts = db.execute(select(Appointment.created_at, Appointment.status)
                       .where(Appointment.created_at >= prev_start)).all()
    booked = [a for a in appts if a.created_at >= start]
    prev_booked = [a for a in appts if a.created_at < start]
    cancelled = sum(a.status == "cancelled" for a in booked)
    patient_msgs = db.execute(select(Message.created_at).where(
        Message.created_at >= prev_start, Message.sender == "patient")).scalars().all()

    avg_visitors = visitor_days / days
    tiles = [
        _tile("Active users", len(active_now), len(active_prev), days,
              "Signed-in people who used the app"),
        _tile("New sign-ups", len(signups), len(prev_signups), days),
        _tile("Visitor-days", visitor_days, prev_visitor_days, days,
              "Unique visitors per day, added up"),
        _tile("Page views", len(views), len(prev_views), days),
        _tile("Sign-ins", len(logins), len(prev_logins), days),
        Tile("Returning users", f"{len(returning):,}",
             note=f"of {len(active_now):,} active users signed up before this period"),
    ]
    care_tiles = [
        _tile("Appointments booked", len(booked), len(prev_booked), days),
        Tile("Cancellation rate",
             f"{cancelled / len(booked) * 100:.0f}%" if booked else "–",
             note=f"{cancelled:,} of {len(booked):,} booked this period"),
        _tile("Messages from patients", sum(m >= start for m in patient_msgs),
              sum(m < start for m in patient_msgs), days),
        Tile("Total patients", f"{len(users):,}", note="All accounts, all time"),
    ]
    def series(counter: Counter) -> list[tuple[date, int]]:
        return [(d, counter.get(d, 0)) for d in day_list]

    def chart(title: str, unit: str, counter: Counter):
        points = series(counter)
        return (title, unit, column_chart(points), column_chart(points, width=340, height=190))

    return Report(
        days=days, start=day_list[0], end=end_day,
        hero_label="Average daily visitors",
        hero_value=f"{avg_visitors:,.1f}" if avg_visitors < 10 else f"{avg_visitors:,.0f}",
        hero_note=f"Unique visitors per day over the last {days} days",
        tiles=tiles, care_tiles=care_tiles,
        charts=[
            chart("Unique visitors per day", "visitors", visitors_by_day),
            chart("Active users per day", "active users", active_by_day),
            chart("New sign-ups per day", "sign-ups", signup_days),
        ],
        top_pages=_ranked(Counter(e.path for e in views), PAGE_NAMES),
        sign_in_methods=_ranked(Counter(e.detail or "password" for e in logins),
                                {"password": "Email & password", "google": "Google"}),
    )
