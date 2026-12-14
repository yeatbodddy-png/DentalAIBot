import aiosqlite
from datetime import datetime, date, time, timedelta
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Asia/Almaty")  # часовой пояс клиники по умолчанию


class LocalScheduleEngine:
    def __init__(self, db_path: str = "bot_database.db"):
        self.db_path = db_path

    async def init_tables(self) -> None:
        """Создаёт таблицы специалистов, недельного графика и записей + чистит старые записи."""
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("PRAGMA foreign_keys = ON;")

            await db.execute("""
                CREATE TABLE IF NOT EXISTS specialists (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    role TEXT DEFAULT '',
                    is_active INTEGER DEFAULT 1
                );
            """)

            await db.execute("""
                CREATE TABLE IF NOT EXISTS specialist_schedules (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    specialist_id INTEGER NOT NULL,
                    weekday INTEGER NOT NULL CHECK(weekday BETWEEN 0 AND 6),
                    work_start TEXT NOT NULL DEFAULT '10:00',
                    work_end TEXT NOT NULL DEFAULT '20:00',
                    slot_step_min INTEGER NOT NULL DEFAULT 60,
                    is_day_off INTEGER NOT NULL DEFAULT 0,
                    UNIQUE(specialist_id, weekday),
                    FOREIGN KEY (specialist_id) REFERENCES specialists(id) ON DELETE CASCADE
                );
            """)

            await db.execute("""
                CREATE TABLE IF NOT EXISTS appointments (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    specialist_id INTEGER NOT NULL,
                    slot_start TEXT NOT NULL,          -- формат 'YYYY-MM-DD HH:MM'
                    duration_min INTEGER NOT NULL DEFAULT 60,
                    status TEXT NOT NULL DEFAULT 'booked', -- 'booked' | 'held_walkin' | 'cancelled'
                    source TEXT NOT NULL DEFAULT 'client', -- 'client' | 'admin_walkin'
                    client_chat_id INTEGER,
                    client_name TEXT DEFAULT '',
                    client_phone TEXT DEFAULT '',
                    note TEXT DEFAULT '',
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (specialist_id) REFERENCES specialists(id) ON DELETE CASCADE
                );
            """)

            await db.execute("""
                CREATE UNIQUE INDEX IF NOT EXISTS idx_unique_active_slot
                ON appointments (specialist_id, slot_start)
                WHERE status IN ('booked', 'held_walkin');
            """)

            await self.cleanup_old_records(db, keep_days=14)
            await db.commit()

    async def cleanup_old_records(self, db: aiosqlite.Connection, keep_days: int = 14) -> None:
        """Удаляет старые записи старше `keep_days` дней, чтобы база не росла бесконечно."""
        cutoff_str = (datetime.now(TZ) - timedelta(days=keep_days)).strftime("%Y-%m-%d %H:%M")
        await db.execute(
            "DELETE FROM appointments WHERE slot_start < ?",
            (cutoff_str,),
        )

    async def add_specialist_with_default_schedule(
        self,
        name: str,
        role: str = "",
        work_start: str = "10:00",
        work_end: str = "20:00",
        slot_step_min: int = 60,
        days_off: tuple[int, ...] = (),
    ) -> int:
        """Добавляет специалиста и заполняет недельный шаблон графика (Пн=0 .. Вс=6)."""
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute(
                "INSERT INTO specialists (name, role) VALUES (?, ?)",
                (name, role),
            )
            spec_id = cursor.lastrowid

            for wd in range(7):
                await db.execute(
                    """
                    INSERT INTO specialist_schedules
                        (specialist_id, weekday, work_start, work_end, slot_step_min, is_day_off)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (spec_id, wd, work_start, work_end, slot_step_min, 1 if wd in days_off else 0),
                )
            await db.commit()
            return spec_id

    async def get_specialists(self) -> list[dict]:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                "SELECT id, name, role FROM specialists WHERE is_active = 1 ORDER BY id"
            ) as cur:
                rows = await cur.fetchall()
                return [dict(r) for r in rows]

    async def get_specialist_id_by_name(self, name: str) -> int | None:
        async with aiosqlite.connect(self.db_path) as db:
            async with db.execute(
                "SELECT id FROM specialists WHERE name = ? AND is_active = 1 LIMIT 1",
                (name,),
            ) as cur:
                row = await cur.fetchone()
                return int(row[0]) if row else None

    async def get_week_slots(
        self,
        specialist_id: int,
        days: int = 7,
        min_lead_minutes: int = 30,
    ) -> dict[str, list[dict]]:
        """
        Строит скользящее расписание на `days` дней вперёд от сегодняшней даты (Вариант А).
        Каждый новый день сдвигает окно на +1 день, каждая новая неделя автоматически подтягивает новые даты.
        """
        now = datetime.now(TZ)
        today = now.date()
        end_date = today + timedelta(days=max(1, days) - 1)

        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row

            async with db.execute(
                "SELECT * FROM specialist_schedules WHERE specialist_id = ?",
                (specialist_id,),
            ) as cur:
                sched_rows = await cur.fetchall()
            schedule_by_wd = {r["weekday"]: dict(r) for r in sched_rows}

            range_start = f"{today.isoformat()} 00:00"
            range_end = f"{end_date.isoformat()} 23:59"
            async with db.execute(
                """
                SELECT id, slot_start, status, source, client_name, note
                FROM appointments
                WHERE specialist_id = ?
                  AND slot_start BETWEEN ? AND ?
                  AND status IN ('booked', 'held_walkin')
                """,
                (specialist_id, range_start, range_end),
            ) as cur:
                busy_rows = await cur.fetchall()
            busy_map = {r["slot_start"]: dict(r) for r in busy_rows}

        result: dict[str, list[dict]] = {}

        for offset in range(max(1, days)):
            current_day: date = today + timedelta(days=offset)
            day_str = current_day.isoformat()
            wd = current_day.weekday()
            day_cfg = schedule_by_wd.get(wd)

            if not day_cfg or day_cfg["is_day_off"]:
                result[day_str] = []
                continue

            start_h, start_m = map(int, day_cfg["work_start"].split(":"))
            end_h, end_m = map(int, day_cfg["work_end"].split(":"))
            step = int(day_cfg["slot_step_min"])

            slot_dt = datetime.combine(current_day, time(start_h, start_m), tzinfo=TZ)
            end_dt = datetime.combine(current_day, time(end_h, end_m), tzinfo=TZ)
            cutoff_dt = now + timedelta(minutes=min_lead_minutes)

            day_slots: list[dict] = []
            while slot_dt < end_dt:
                if current_day == today and slot_dt < cutoff_dt:
                    slot_dt += timedelta(minutes=step)
                    continue

                slot_key = slot_dt.strftime("%Y-%m-%d %H:%M")
                time_str = slot_dt.strftime("%H:%M")
                busy = busy_map.get(slot_key)

                if busy:
                    label = busy["note"] or busy["client_name"] or (
                        "Занято админом" if busy["status"] == "held_walkin" else "Онлайн-запись"
                    )
                    day_slots.append({
                        "time": time_str,
                        "slot_start": slot_key,
                        "status": busy["status"],
                        "appointment_id": busy["id"],
                        "label": label,
                    })
                else:
                    day_slots.append({
                        "time": time_str,
                        "slot_start": slot_key,
                        "status": "free",
                        "appointment_id": None,
                        "label": "",
                    })

                slot_dt += timedelta(minutes=step)

            result[day_str] = day_slots

        return result

    async def reserve_slot(
        self,
        specialist_id: int,
        slot_start: str,
        *,
        is_admin_walkin: bool = False,
        client_chat_id: int | None = None,
        client_name: str = "",
        client_phone: str = "",
        note: str = "",
        min_lead_minutes: int = 0,
    ) -> tuple[bool, str]:
        """Атомарно занимает слот по точной дате и времени 'YYYY-MM-DD HH:MM'."""
        try:
            slot_dt = datetime.strptime(slot_start.strip(), "%Y-%m-%d %H:%M").replace(tzinfo=TZ)
        except ValueError:
            return False, f"Некорректный формат слота: {slot_start}"

        now = datetime.now(TZ)
        if slot_dt < (now + timedelta(minutes=min_lead_minutes)):
            return False, "Это время уже прошло или недоступно для записи."

        normalized_slot = slot_dt.strftime("%Y-%m-%d %H:%M")
        status = "held_walkin" if is_admin_walkin else "booked"
        source = "admin_walkin" if is_admin_walkin else "client"
        created_at = now.strftime("%Y-%m-%d %H:%M:%S")

        async with aiosqlite.connect(self.db_path) as db:
            try:
                await db.execute("BEGIN IMMEDIATE;")
                await db.execute(
                    """
                    INSERT INTO appointments
                        (specialist_id, slot_start, status, source, client_chat_id, client_name, client_phone, note, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        specialist_id,
                        normalized_slot,
                        status,
                        source,
                        client_chat_id,
                        client_name,
                        client_phone,
                        note,
                        created_at,
                    ),
                )
                await db.commit()
                return True, f"Слот {normalized_slot} успешно забронирован."
            except aiosqlite.IntegrityError:
                await db.rollback()
                return False, f"Слот {normalized_slot} уже занят."

    async def release_slot(self, appointment_id: int) -> bool:
        """Освобождает слот по ID записи в таблице appointments."""
        async with aiosqlite.connect(self.db_path) as db:
            cur = await db.execute(
                "UPDATE appointments SET status = 'cancelled' WHERE id = ? AND status IN ('booked', 'held_walkin')",
                (appointment_id,),
            )
            await db.commit()
            return cur.rowcount > 0

    async def release_slot_by_slot(self, specialist_id: int, slot_start: str) -> bool:
        """Освобождает активный слот по (specialist_id, slot_start) — удобно при отмене/переносе."""
        async with aiosqlite.connect(self.db_path) as db:
            cur = await db.execute(
                """
                UPDATE appointments
                SET status = 'cancelled'
                WHERE specialist_id = ? AND slot_start = ? AND status IN ('booked', 'held_walkin')
                """,
                (specialist_id, slot_start.strip()),
            )
            await db.commit()
            return cur.rowcount > 0

    async def seed_demo_specialists_if_empty(self) -> int:
        """Если в базе ещё нет специалистов, добавляет 7 тестовых с графиком на 7 дней."""
        existing = await self.get_specialists()
        if existing:
            return 0

        demo_staff = [
            ("Айгерим Нурланова", "Терапевт-стоматолог", "09:00", "18:00", 60, (6,)),
            ("Данияр Касымов", "Хирург-имплантолог", "10:00", "19:00", 60, (5, 6)),
            ("Мадина Сапарова", "Ортодонт", "10:00", "20:00", 60, (0,)),
            ("Руслан Алиев", "Ортопед", "09:00", "17:00", 60, (6,)),
            ("Асель Тулегенова", "Гигиенист / Пародонтолог", "10:00", "18:00", 30, (2,)),
            ("Тимур Бекетов", "Эндодонтист", "11:00", "20:00", 60, (4,)),
            ("Жанна Омарова", "Детский стоматолог", "09:00", "16:00", 30, (5, 6)),
        ]

        added = 0
        for name, role, start_t, end_t, step, days_off in demo_staff:
            await self.add_specialist_with_default_schedule(
                name=name,
                role=role,
                work_start=start_t,
                work_end=end_t,
                slot_step_min=step,
                days_off=days_off,
            )
            added += 1
        return added