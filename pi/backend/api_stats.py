import os
from datetime import datetime, timedelta, UTC
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter

from .database import db_cursor

router = APIRouter(prefix="/api/v1/stats", tags=["stats"])

# Zeiten werden in UTC gespeichert. "Heute" und der Tagesverlauf gelten in der lokalen Zeitzone,
# sonst beginnt der Tag um 01:00 bzw. 02:00 Ortszeit und Läufe nach Mitternacht zählen zum Vortag.
try:
    LOCAL_TZ = ZoneInfo(os.getenv("WAGE_PI_TIMEZONE", "Europe/Berlin"))
except ZoneInfoNotFoundError:  # keine Zeitzonen-Daten installiert
    LOCAL_TZ = UTC

# Zeitpunkt der Messung. measured_at ist immer gesetzt (init_db traegt bei aelteren Laeufen die Eingangszeit ein);
# frueher stand hier COALESCE(measured_at, received_at) - damit konnte SQLite den Index nicht nutzen und las bei
# jeder Abfrage alle Laeufe.
MEASURED = "measured_at"


def _since_iso(period: str) -> str | None:
    """Ab wann gefiltert wird (UTC, ISO); None = gesamt."""
    now = datetime.now(LOCAL_TZ)
    if period == "today":
        start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    elif period == "week":
        start = now - timedelta(days=7)
    elif period == "month":
        start = now - timedelta(days=30)
    else:
        return None
    return start.astimezone(UTC).isoformat()


def _local_day(iso: str) -> str:
    parsed = datetime.fromisoformat(iso)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(LOCAL_TZ).date().isoformat()


@router.get("")
def get_stats(period: str = "all"):
    since = _since_iso(period)
    where = f"WHERE {MEASURED} >= ?" if since else "WHERE 1=1"
    params = (since,) if since else ()

    with db_cursor() as (_, cur):
        # Anzahl und Mittelwerte in einem Durchgang (frueher drei Abfragen). Läufe mit 0 g / 0 ms (z.B. fehlerhafte
        # Messungen) verfälschen die Mittelwerte nicht.
        total, avg_weight, avg_time = cur.execute(
            f"SELECT COUNT(*), AVG(CASE WHEN start_weight_g > 0 THEN start_weight_g END), "
            f"AVG(CASE WHEN time_ms > 0 THEN time_ms END) FROM runs {where}", params).fetchone()
        per_person = cur.execute(
            f"SELECT person_name, COUNT(*) AS cnt FROM runs {where} "
            "GROUP BY person_name ORDER BY cnt DESC LIMIT 10",
            params,
        ).fetchall()
        # Haeufigste Person mit Namen: steht in per_person spaetestens an zweiter Stelle (nur "ohne Person" kann
        # davor liegen) - frueher eine eigene Abfrage
        top_person = next(((r[0], r[1]) for r in per_person if r[0]), None)

        # Tagesverlauf: heute und die 6 Tage davor, nach lokalem Datum
        first_day = (datetime.now(LOCAL_TZ) - timedelta(days=6)).replace(hour=0, minute=0, second=0, microsecond=0)
        stamps = cur.execute(
            f"SELECT {MEASURED} FROM runs WHERE {MEASURED} >= ?", (first_day.astimezone(UTC).isoformat(),)
        ).fetchall()

    per_day: dict[str, int] = {}
    for (stamp,) in stamps:
        day = _local_day(stamp)
        per_day[day] = per_day.get(day, 0) + 1

    return {
        "period": period,
        "timezone": getattr(LOCAL_TZ, "key", "UTC"),
        "total_runs": total,
        "avg_weight_g": round(avg_weight, 3) if avg_weight else None,
        "avg_time_ms": round(avg_time) if avg_time else None,
        "top_person": {"name": top_person[0], "count": top_person[1]} if top_person else None,
        "per_person": [{"name": r[0] if r[0] is not None else "—", "count": r[1]} for r in per_person],
        "daily": [{"day": day, "count": per_day[day]} for day in sorted(per_day)],
    }
