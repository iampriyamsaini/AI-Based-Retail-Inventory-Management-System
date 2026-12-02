"""Timezone helpers for consistent local date and time handling.

Timestamps are always stored in UTC (every route writes ``datetime.utcnow()``
or ``datetime.now(timezone.utc)``). These helpers translate between the stored
UTC instants and the *business's* IANA timezone so "Today", "This Week" and
every displayed date reflect the business's local day instead of the server's.

The business timezone is authoritative: every member of a business resolves to
the same zone regardless of the device they log in from. The per-user value is
only a fallback for records created before the business-level setting existed.

The server's local timezone is never used as the business's timezone.
"""

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


# A sensible country-default fallback, used only when the device/browser
# timezone is unavailable. A country can span several timezones, so this is a
# best-effort default rather than a substitute for the real device timezone.
DEFAULT_TIMEZONE_BY_COUNTRY = {
    "IN": "Asia/Kolkata",
    "US": "America/New_York",
    "GB": "Europe/London",
    "AE": "Asia/Dubai",
    "SG": "Asia/Singapore",
    "AU": "Australia/Sydney",
    "CA": "America/Toronto",
    "DE": "Europe/Berlin",
    "FR": "Europe/Paris",
    "IT": "Europe/Rome",
    "ES": "Europe/Madrid",
    "NL": "Europe/Amsterdam",
    "JP": "Asia/Tokyo",
    "CN": "Asia/Shanghai",
    "KR": "Asia/Seoul",
    "HK": "Asia/Hong_Kong",
    "LK": "Asia/Colombo",
    "NP": "Asia/Kathmandu",
    "BD": "Asia/Dhaka",
    "PK": "Asia/Karachi",
    "SA": "Asia/Riyadh",
    "QA": "Asia/Qatar",
    "KW": "Asia/Kuwait",
    "MY": "Asia/Kuala_Lumpur",
    "ID": "Asia/Jakarta",
    "TH": "Asia/Bangkok",
    "PH": "Asia/Manila",
    "ZA": "Africa/Johannesburg",
    "NG": "Africa/Lagos",
    "KE": "Africa/Nairobi",
    "BR": "America/Sao_Paulo",
    "MX": "America/Mexico_City",
    "AR": "America/Argentina/Buenos_Aires",
    "NZ": "Pacific/Auckland",
    "RU": "Europe/Moscow",
    "TR": "Europe/Istanbul",
}

DEFAULT_TIMEZONE = "UTC"


def normalize_timezone(value):
    """Return ``value`` if it is a valid IANA timezone name, else ``None``."""
    if not value:
        return None

    try:
        ZoneInfo(str(value))
    except (ZoneInfoNotFoundError, ValueError, TypeError):
        return None

    return str(value)


def default_timezone_for_country(country_code):
    """Best-effort default timezone for a country calling-code region."""
    if not country_code:
        return None

    return DEFAULT_TIMEZONE_BY_COUNTRY.get(str(country_code).upper())


def stored_timezone_name(source):
    """Best-effort stored IANA timezone name, or ``""`` when none is set.

    The *business* timezone (``businessTimezone``) is authoritative — every
    member of a business shares it regardless of the device they log in from.
    The per-user value and the country default are only fallbacks for records
    created before the business-level setting existed.
    """
    if not source:
        return ""

    return (
        normalize_timezone(source.get("businessTimezone"))
        or normalize_timezone(source.get("timezone"))
        or default_timezone_for_country(source.get("countryCode"))
        or ""
    )


def timezone_name(user):
    """The effective IANA timezone name (never the server's).

    ``UTC`` is returned when nothing is configured so callers always receive a
    usable zone; the server's own timezone is never substituted.
    """
    return stored_timezone_name(user) or DEFAULT_TIMEZONE


def resolve_timezone(user):
    """A ``ZoneInfo`` for the user, falling back safely to UTC.

    The ``tzdata`` package supplies the IANA database on platforms that ship
    without one (e.g. Windows). If a zone still cannot be resolved, UTC is used
    rather than failing the request — the server's local timezone is never
    substituted.
    """
    try:
        return ZoneInfo(timezone_name(user))
    except (ZoneInfoNotFoundError, ValueError, TypeError):
        return timezone.utc


# ---------------------------------------------------------------------------
# Business week start
#
# The day a reporting week begins is a single business-level setting, stored on
# the business document and shared by every member. Monday (0) is the default so
# businesses that never configured it keep their historical Monday-based weeks.
# ---------------------------------------------------------------------------

# Matches datetime.weekday(): Monday == 0 ... Sunday == 6.
DEFAULT_WEEK_START = 0

WEEK_START_NAMES = (
    "Monday",
    "Tuesday",
    "Wednesday",
    "Thursday",
    "Friday",
    "Saturday",
    "Sunday",
)


def normalize_week_start(value):
    """Return ``value`` as an int 0..6 (Monday==0) if valid, else ``None``."""
    if value is None or isinstance(value, bool):
        return None

    try:
        number = int(value)
    except (TypeError, ValueError):
        return None

    if number < 0 or number > 6:
        return None

    return number


def stored_week_start(source):
    """The effective business week-start day (Monday==0 .. Sunday==6).

    The business value (``businessWeekStartsOn``) is authoritative. A missing
    or invalid value resolves to Monday, so every business always has a
    defined week without any data migration.
    """
    if not source:
        return DEFAULT_WEEK_START

    value = normalize_week_start(source.get("businessWeekStartsOn"))

    if value is None:
        value = normalize_week_start(source.get("weekStartsOn"))

    if value is None:
        return DEFAULT_WEEK_START

    return value


def resolve_week_start(user):
    """The week-start day for a user; always follows their business."""
    return stored_week_start(user)


def start_of_week(local_day, week_start=DEFAULT_WEEK_START):
    """The local date at the start of the week containing ``local_day``.

    ``local_day`` may be a ``date`` or a ``datetime`` (aware or naive); the
    same type is returned so callers can convert it to UTC in one step. The
    week begins on ``week_start`` (Monday==0 .. Sunday==6) and every other day
    follows from it, giving Monday–Sunday weeks by default and e.g.
    Sunday–Saturday when Sunday is selected.
    """
    normalized = normalize_week_start(week_start)

    if normalized is None:
        normalized = DEFAULT_WEEK_START

    return local_day - timedelta(days=(local_day.weekday() - normalized) % 7)


def local_day_start_utc(now_utc, tz):
    """Start of the user's *local* day, as a naive UTC instant.

    Stored sale/return dates are naive UTC wall-clock values, so the bounds
    returned here are naive UTC too and compare directly against them. Using
    the local day start (rather than the UTC day start) is what makes the
    Today / Weekly / Monthly / Yearly filters honour the user's timezone while
    still handling midnight boundaries and daylight-saving transitions.
    """
    aware_now = (
        now_utc if now_utc.tzinfo else now_utc.replace(tzinfo=timezone.utc)
    )
    local_now = aware_now.astimezone(tz)
    local_midnight = local_now.replace(hour=0, minute=0, second=0, microsecond=0)

    return local_midnight.astimezone(timezone.utc).replace(tzinfo=None)


def local_date(now_utc, tz):
    """The calendar date in ``tz`` for a UTC instant.

    Date-only business fields (an expiry day, a purchase-order date, a
    wastage day) must reflect the *business's* local calendar rather than the
    UTC day, otherwise an action taken between local midnight and the UTC
    boundary lands on the wrong day for zones east/west of UTC. Passing the
    stored UTC instant through the user's zone and taking ``.date()`` keeps
    the day-only value free of any timezone shift.
    """
    aware = now_utc if now_utc.tzinfo else now_utc.replace(tzinfo=timezone.utc)

    return aware.astimezone(tz).date()


def utc_now_iso():
    """Current UTC instant as an ISO-8601 string with an explicit offset."""
    return datetime.now(timezone.utc).isoformat()


def add_days(moment, days):
    return moment + timedelta(days=days)
