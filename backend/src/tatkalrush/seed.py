"""Sample timetable: real station names, invented trains and timings (clearly labelled in the UI).

`python -m tatkalrush.seed` creates stations, trains and runs for the next SEED_DAYS days.
Running it again only adds runs that are missing, so it is safe to call on every start.
"""

from __future__ import annotations

import asyncio
from datetime import date, datetime, time, timedelta

import asyncpg

from tatkalrush.domain import CLASSES, IST, berth_type, tatkal_seats

STATIONS = [
    ("RNC", "Ranchi Junction", "Ranchi", "Jharkhand"),
    ("BKSC", "Bokaro Steel City", "Bokaro", "Jharkhand"),
    ("DHN", "Dhanbad Junction", "Dhanbad", "Jharkhand"),
    ("TATA", "Tatanagar Junction", "Jamshedpur", "Jharkhand"),
    ("GAYA", "Gaya Junction", "Gaya", "Bihar"),
    ("PNBE", "Patna Junction", "Patna", "Bihar"),
    ("DDU", "Pt. Deen Dayal Upadhyaya Jn", "Chandauli", "Uttar Pradesh"),
    ("BSB", "Varanasi Junction", "Varanasi", "Uttar Pradesh"),
    ("PRYJ", "Prayagraj Junction", "Prayagraj", "Uttar Pradesh"),
    ("CNB", "Kanpur Central", "Kanpur", "Uttar Pradesh"),
    ("LKO", "Lucknow Charbagh", "Lucknow", "Uttar Pradesh"),
    ("AGC", "Agra Cantt", "Agra", "Uttar Pradesh"),
    ("NDLS", "New Delhi", "New Delhi", "Delhi"),
    ("HWH", "Howrah Junction", "Kolkata", "West Bengal"),
    ("ASN", "Asansol Junction", "Asansol", "West Bengal"),
    ("KGP", "Kharagpur Junction", "Kharagpur", "West Bengal"),
    ("BBS", "Bhubaneswar", "Bhubaneswar", "Odisha"),
    ("R", "Raipur Junction", "Raipur", "Chhattisgarh"),
    ("NGP", "Nagpur Junction", "Nagpur", "Maharashtra"),
    ("BSL", "Bhusaval Junction", "Bhusaval", "Maharashtra"),
    ("CSMT", "Mumbai CSMT", "Mumbai", "Maharashtra"),
    ("MMCT", "Mumbai Central", "Mumbai", "Maharashtra"),
    ("ST", "Surat", "Surat", "Gujarat"),
    ("BRC", "Vadodara Junction", "Vadodara", "Gujarat"),
    ("ADI", "Ahmedabad Junction", "Ahmedabad", "Gujarat"),
    ("JP", "Jaipur Junction", "Jaipur", "Rajasthan"),
    ("GWL", "Gwalior Junction", "Gwalior", "Madhya Pradesh"),
    ("BPL", "Bhopal Junction", "Bhopal", "Madhya Pradesh"),
    ("SC", "Secunderabad Junction", "Hyderabad", "Telangana"),
    ("MAS", "Chennai Central", "Chennai", "Tamil Nadu"),
    ("KPD", "Katpadi Junction", "Vellore", "Tamil Nadu"),
    ("SBC", "KSR Bengaluru", "Bengaluru", "Karnataka"),
]

ALL_DAYS = 127
# number, name, kind, runs_on, classes, depart "HH:MM", stops [(code, km, minutes_from_origin, halt_min)]
TRAINS = [
    (
        "90401",
        "Ranchi Rajdhani Express",
        "Rajdhani",
        ALL_DAYS,
        ["1A", "2A", "3A"],
        "17:55",
        [
            ("RNC", 0, 0, 0),
            ("BKSC", 112, 125, 5),
            ("DHN", 160, 190, 5),
            ("GAYA", 357, 400, 5),
            ("DDU", 560, 615, 10),
            ("PRYJ", 713, 770, 5),
            ("CNB", 906, 960, 5),
            ("NDLS", 1347, 1460, 0),
        ],
    ),
    (
        "90461",
        "Jharkhand Swarna Jayanti Superfast",
        "Superfast",
        ALL_DAYS,
        ["2A", "3A", "SL"],
        "11:30",
        [
            ("RNC", 0, 0, 0),
            ("BKSC", 112, 130, 5),
            ("DHN", 160, 200, 5),
            ("GAYA", 357, 420, 10),
            ("PNBE", 449, 560, 15),
            ("DDU", 661, 790, 10),
            ("PRYJ", 814, 950, 10),
            ("CNB", 1007, 1160, 10),
            ("NDLS", 1448, 1600, 0),
        ],
    ),
    (
        "90121",
        "Howrah Mumbai Duronto Mail",
        "Superfast",
        ALL_DAYS,
        ["2A", "3A", "SL"],
        "20:00",
        [
            ("HWH", 0, 0, 0),
            ("KGP", 116, 105, 5),
            ("TATA", 250, 245, 10),
            ("R", 813, 780, 10),
            ("NGP", 1100, 1080, 15),
            ("BSL", 1490, 1440, 10),
            ("CSMT", 1968, 1990, 0),
        ],
    ),
    (
        "90011",
        "Lucknow Shatabdi Express",
        "Shatabdi",
        ALL_DAYS,
        ["CC"],
        "06:10",
        [("NDLS", 0, 0, 0), ("AGC", 195, 130, 5), ("CNB", 440, 290, 5), ("LKO", 512, 380, 0)],
    ),
    (
        "90611",
        "Gujarat Shatabdi Express",
        "Shatabdi",
        ALL_DAYS,
        ["CC"],
        "06:25",
        [("MMCT", 0, 0, 0), ("ST", 263, 175, 3), ("BRC", 392, 270, 3), ("ADI", 491, 375, 0)],
    ),
    (
        "90701",
        "Bengaluru Shatabdi Express",
        "Shatabdi",
        ALL_DAYS,
        ["CC"],
        "06:00",
        [("MAS", 0, 0, 0), ("KPD", 130, 95, 2), ("SBC", 362, 300, 0)],
    ),
    (
        "90901",
        "Kashi Vishwanath Superfast",
        "Superfast",
        ALL_DAYS,
        ["1A", "2A", "3A", "SL"],
        "14:20",
        [("BSB", 0, 0, 0), ("PRYJ", 128, 150, 10), ("CNB", 322, 360, 10), ("AGC", 567, 620, 10), ("NDLS", 762, 800, 0)],
    ),
    (
        "90501",
        "Patna Ranchi Jan Express",
        "Express",
        ALL_DAYS,
        ["3A", "SL", "CC"],
        "06:00",
        [("PNBE", 0, 0, 0), ("GAYA", 92, 130, 5), ("DHN", 290, 340, 5), ("BKSC", 338, 400, 5), ("RNC", 450, 540, 0)],
    ),
    (
        "90801",
        "Howrah Ranchi Intercity",
        "Express",
        ALL_DAYS,
        ["3A", "SL", "CC"],
        "06:05",
        [("HWH", 0, 0, 0), ("KGP", 116, 110, 5), ("TATA", 250, 250, 10), ("RNC", 418, 455, 0)],
    ),
    (
        "90301",
        "Deccan Superfast Express",
        "Superfast",
        ALL_DAYS,
        ["2A", "3A", "SL"],
        "22:15",
        [
            ("NDLS", 0, 0, 0),
            ("AGC", 195, 160, 5),
            ("GWL", 313, 260, 5),
            ("BPL", 701, 620, 10),
            ("NGP", 1092, 1010, 15),
            ("SC", 1667, 1630, 15),
            ("SBC", 2367, 2430, 0),
        ],
    ),
    (
        "90221",
        "Pink City Express",
        "Express",
        ALL_DAYS,
        ["3A", "SL", "CC"],
        "05:50",
        [("NDLS", 0, 0, 0), ("JP", 309, 290, 0)],
    ),
    (
        "90631",
        "Utkal Coast Express",
        "Express",
        ALL_DAYS,
        ["2A", "3A", "SL"],
        "21:40",
        [("HWH", 0, 0, 0), ("KGP", 116, 110, 5), ("BBS", 441, 420, 0)],
    ),
    (
        "90451",
        "Bihar Sampark Superfast",
        "Superfast",
        ALL_DAYS,
        ["2A", "3A", "SL"],
        "15:30",
        [
            ("PNBE", 0, 0, 0),
            ("DDU", 212, 230, 10),
            ("PRYJ", 365, 380, 10),
            ("CNB", 558, 590, 10),
            ("NDLS", 999, 1050, 0),
        ],
    ),
]

COACHES_PER_CLASS = {"1A": 1, "2A": 2, "3A": 4, "SL": 5, "CC": 4}


def _with_returns(trains):
    out = []
    for number, name, kind, days, classes, dep, stops in trains:
        out.append((number, name, kind, days, classes, dep, stops))
        total_km, total_min = stops[-1][1], stops[-1][2]
        rev = [(c, total_km - km, total_min - m, h) for (c, km, m, h) in reversed(stops)]
        h, mnt = map(int, dep.split(":"))
        back_dep = f"{(h + 7) % 24:02d}:{mnt:02d}"
        out.append((str(int(number) + 1), name, kind, days, classes, back_dep, rev))
    return out


async def seed(pool: asyncpg.Pool, days: int = 7, today: date | None = None, coach_scale: float = 1.0) -> None:
    today = today or datetime.now(IST).date()
    async with pool.acquire() as con, con.transaction():
        # Several API replicas may start together; one seeds, the others wait and then find nothing to do.
        await con.execute("SELECT pg_advisory_xact_lock(7238001)")
        await con.executemany(
            "INSERT INTO stations(code,name,city,state) VALUES($1,$2,$3,$4) ON CONFLICT (code) DO NOTHING", STATIONS
        )
        for number, name, kind, runs_on, classes, dep, stops in _with_returns(TRAINS):
            await con.execute(
                "INSERT INTO trains(number,name,kind,runs_on,classes) VALUES($1,$2,$3,$4,$5) ON CONFLICT DO NOTHING",
                number,
                name,
                kind,
                runs_on,
                classes,
            )
            await con.executemany(
                "INSERT INTO train_stops(train_number,idx,station_code,arrive_min,depart_min,distance_km) "
                "VALUES($1,$2,$3,$4,$5,$6) ON CONFLICT DO NOTHING",
                [
                    (number, i, c, None if i == 0 else m, None if i == len(stops) - 1 else m + h, km)
                    for i, (c, km, m, h) in enumerate(stops)
                ],
            )
            hh, mm = map(int, dep.split(":"))
            for d in range(days):
                jd = today + timedelta(days=d)
                run_id = await con.fetchval(
                    "INSERT INTO train_runs(train_number,journey_date,departs_at) VALUES($1,$2,$3) "
                    "ON CONFLICT DO NOTHING RETURNING id",
                    number,
                    jd,
                    datetime.combine(jd, time(hh, mm), tzinfo=IST),
                )
                if run_id is None:
                    continue  # already seeded
                await _seed_run(con, run_id, classes, coach_scale)


async def _seed_run(con: asyncpg.Connection, run_id: int, classes: list[str], coach_scale: float) -> None:
    pos = 0
    seat_rows = []
    for cls in classes:
        info = CLASSES[cls]
        count = max(1, round(COACHES_PER_CLASS[cls] * coach_scale))
        tq = tatkal_seats(info["berths"])
        for c in range(1, count + 1):
            pos += 1
            coach_id = await con.fetchval(
                "INSERT INTO coaches(run_id,class,label,position) VALUES($1,$2,$3,$4) RETURNING id",
                run_id,
                cls,
                f"{info['prefix']}{c}",
                pos,
            )
            for n in range(1, info["berths"] + 1):
                seat_rows.append((run_id, coach_id, cls, "TQ" if n in tq else "GN", n, berth_type(info["layout"], n)))
    await con.copy_records_to_table(
        "seats", records=seat_rows, columns=["run_id", "coach_id", "class", "quota", "number", "berth"]
    )


async def _main() -> None:
    from tatkalrush.config import load
    from tatkalrush.db import create_pool, migrate

    s = load()
    pool = await create_pool(s.database_url)
    await migrate(pool)
    await seed(pool, s.seed_days)
    await pool.close()
    print("seeded")


if __name__ == "__main__":
    asyncio.run(_main())
