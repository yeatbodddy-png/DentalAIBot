import os
import asyncio
import aiohttp
from dotenv import load_dotenv
from utils import now_almaty
from local_schedule import LocalScheduleEngine

load_dotenv()

CRM_BASE_URL = (os.getenv("CRM_BASE_URL") or "http://127.0.0.1:8081").rstrip("/")
CRM_AUTH_TYPE = (os.getenv("CRM_AUTH_TYPE") or "none").strip().lower()  # none | basic | bearer
CRM_USERNAME = os.getenv("CRM_USERNAME") or ""
CRM_PASSWORD = os.getenv("CRM_PASSWORD") or ""
CRM_API_TOKEN = os.getenv("CRM_API_TOKEN") or ""

# Режим расписания: "local" (скользящее расписание на 7 дней от текущей даты) или "crm" (внешняя 1С/МИС)
SCHEDULE_BACKEND = (os.getenv("SCHEDULE_BACKEND") or "local").strip().lower()
LOCAL_SCHEDULE_DB = os.getenv("LOCAL_SCHEDULE_DB") or "bot_database.db"

REQUEST_TIMEOUT = aiohttp.ClientTimeout(total=8.0, connect=2.0)
RETRY_STATUSES = {500, 502, 503, 504}
ALMATY_TZ_NAME = "Asia/Almaty"
ALMATY_UTC_OFFSET = "+05:00"

_session: aiohttp.ClientSession | None = None
_session_lock = asyncio.Lock()
_local_engine = LocalScheduleEngine(LOCAL_SCHEDULE_DB)


def is_local_schedule_mode() -> bool:
    return SCHEDULE_BACKEND == "local"


async def init_schedule_backend() -> None:
    """Инициализирует таблицы локального расписания, если выбран режим local."""
    if is_local_schedule_mode():
        await _local_engine.init_tables()
        seeded = await _local_engine.seed_demo_specialists_if_empty()
        if seeded:
            print(f"✅ Добавлено тестовых специалистов в локальное расписание: {seeded}")


def _crm_headers() -> dict[str, str]:
    now = now_almaty()
    headers = {
        "X-Timezone": ALMATY_TZ_NAME,
        "X-UTC-Offset": ALMATY_UTC_OFFSET,
        "X-Client-Time-Almaty": now.isoformat(),
    }
    if CRM_AUTH_TYPE == "bearer" and CRM_API_TOKEN:
        headers["Authorization"] = f"Bearer {CRM_API_TOKEN}"
    return headers


def _crm_auth() -> aiohttp.BasicAuth | None:
    if CRM_AUTH_TYPE == "basic" and CRM_USERNAME:
        return aiohttp.BasicAuth(CRM_USERNAME, CRM_PASSWORD)
    return None


async def _get_session() -> aiohttp.ClientSession:
    global _session
    async with _session_lock:
        if _session is None or _session.closed:
            _session = aiohttp.ClientSession(timeout=REQUEST_TIMEOUT, auth=_crm_auth())
        return _session


async def close_crm_session():
    global _session
    async with _session_lock:
        if _session is not None and not _session.closed:
            await _session.close()
            _session = None


def _normalize_doctor(raw: dict) -> dict:
    return {
        "id": str(raw.get("id") or raw.get("guid") or raw.get("name") or ""),
        "name": raw.get("name") or raw.get("full_name") or "Врач",
        "spec": raw.get("spec") or raw.get("specialty") or "Стоматолог",
    }


async def fetch_doctors_from_crm(page: int = 1, limit: int = 6):
    """Возвращает список специалистов с пагинацией (из локальной БД или из 1С)."""
    if is_local_schedule_mode():
        all_specs = await _local_engine.get_specialists()
        normalized = [
            {
                "id": str(s["id"]),
                "name": s["name"],
                "spec": s.get("role") or "Специалист",
            }
            for s in all_specs
        ]
        total = len(normalized)
        start = max(0, (page - 1) * limit)
        end = start + limit
        return {
            "doctors": normalized[start:end],
            "total": total,
            "page": page,
        }

    url = f"{CRM_BASE_URL}/api/doctors"
    params = {"page": page, "limit": limit, "timezone": ALMATY_TZ_NAME}
    max_attempts = 2

    try:
        session = await _get_session()
        for attempt in range(1, max_attempts + 1):
            async with session.get(url, params=params, headers=_crm_headers()) as response:
                if response.status == 200:
                    data = await response.json()
                    raw_docs = data.get("doctors") or data.get("items") or []
                    doctors = [_normalize_doctor(d) for d in raw_docs]
                    total = data.get("total", len(doctors))
                    return {"doctors": doctors, "total": total, "page": data.get("page", page)}
                if response.status in RETRY_STATUSES and attempt < max_attempts:
                    print(f"⚠️ 1С вернула {response.status} при получении врачей, повтор через 0.5s...")
                    await asyncio.sleep(0.5)
                    continue
                print(f"⚠️ Ошибка 1С при получении врачей: статус {response.status}")
                return {"doctors": [], "total": 0, "page": 1}
    except Exception as e:
        print(f"❌ Не удалось подключиться к 1С: {e}")
        return {"doctors": [], "total": 0, "page": 1}


async def fetch_week_schedule_local(specialist_id: int, days: int = 7) -> dict[str, list[dict]]:
    """Возвращает скользящую сетку слотов на `days` дней вперёд от текущей даты Алматы."""
    return await _local_engine.get_week_slots(specialist_id=specialist_id, days=days)


async def fetch_available_slots_from_crm(
    doctor_name: str,
    doctor_id: str | None = None,
    target_date: str | None = None,
):
    """Возвращает список свободных слотов для специалиста по времени Алматы (GMT+5)."""
    if is_local_schedule_mode():
        spec_id = int(doctor_id) if (doctor_id and str(doctor_id).isdigit()) else await _local_engine.get_specialist_id_by_name(doctor_name)
        if spec_id:
            week_data = await _local_engine.get_week_slots(specialist_id=spec_id, days=7)
            if target_date:
                day_slots = week_data.get(target_date, [])
                return [s["time"] for s in day_slots if s["status"] == "free"]

            free_slots: list[str] = []
            for _day_str, slots in week_data.items():
                for s in slots:
                    if s["status"] == "free":
                        free_slots.append(s["slot_start"])
            return free_slots

    url = f"{CRM_BASE_URL}/api/slots"
    almaty_date = target_date or now_almaty().strftime("%Y-%m-%d")
    params = {
        "doctor_name": doctor_name,
        "date": almaty_date,
        "timezone": ALMATY_TZ_NAME,
    }
    if doctor_id:
        params["doctor_id"] = doctor_id
    max_attempts = 2

    try:
        session = await _get_session()
        for attempt in range(1, max_attempts + 1):
            async with session.get(url, params=params, headers=_crm_headers()) as response:
                if response.status == 200:
                    data = await response.json()
                    return data.get("available_slots") or data.get("slots") or []
                if response.status in RETRY_STATUSES and attempt < max_attempts:
                    print(f"⚠️ 1С вернула {response.status} при запросе слотов для {doctor_name}, повтор через 0.5s...")
                    await asyncio.sleep(0.5)
                    continue
                print(f"⚠️ Ошибка 1С при получении слотов для {doctor_name}: статус {response.status}")
                return []
    except Exception as e:
        print(f"❌ Ошибка соединения с 1С при запросе слотов: {e}")
        return []


async def admin_block_walkin_slot(
    specialist_id: int,
    slot_start: str,
    note: str = "Живая запись",
) -> tuple[bool, str]:
    """Позволяет администратору занять слот под оффлайн/живую запись клиента."""
    return await _local_engine.reserve_slot(
        specialist_id=specialist_id,
        slot_start=slot_start,
        is_admin_walkin=True,
        note=note or "Живая запись",
    )


async def admin_release_slot(appointment_id: int) -> bool:
    """Освобождает ранее занятый/заблокированный слот по ID записи."""
    return await _local_engine.release_slot(appointment_id=appointment_id)


async def sync_create_booking_in_crm(booking_data: dict) -> dict:
    """Создаёт запись в локальной БД (в режиме `local`) или отправляет в 1С/МИС (в режиме `crm`)."""
    if is_local_schedule_mode():
        raw_doc_id = booking_data.get("doctor_id")
        doc_name = str(booking_data.get("doctor") or "")
        spec_id = int(raw_doc_id) if (raw_doc_id and str(raw_doc_id).isdigit()) else await _local_engine.get_specialist_id_by_name(doc_name)
        slot_val = str(booking_data.get("time") or booking_data.get("slot_start") or "")
        if not spec_id or not slot_val:
            return {"ok": False, "conflict": False, "error": "Не указан специалист или слот"}

        if len(slot_val) == 5 and ":" in slot_val:
            slot_val = f"{now_almaty().strftime('%Y-%m-%d')} {slot_val}"

        ok, msg = await _local_engine.reserve_slot(
            specialist_id=spec_id,
            slot_start=slot_val,
            is_admin_walkin=False,
            client_chat_id=booking_data.get("client_chat_id"),
            client_name=str(booking_data.get("client_name") or booking_data.get("name") or ""),
            client_phone=str(booking_data.get("client_phone") or booking_data.get("phone") or ""),
            note=str(booking_data.get("service") or booking_data.get("note") or "Онлайн-запись"),
        )
        return {"ok": ok, "conflict": not ok, "error": "" if ok else msg}

    url = f"{CRM_BASE_URL}/api/bookings"
    payload = {
        **booking_data,
        "source": "TelegramBot",
        "timezone": ALMATY_TZ_NAME,
        "utc_offset": ALMATY_UTC_OFFSET,
        "created_at_almaty": now_almaty().isoformat(),
    }

    try:
        session = await _get_session()
        async with session.post(url, json=payload, headers=_crm_headers()) as response:
            if response.status in (200, 201):
                res_json = await response.json()
                print(f"✅ Успешно синхронизировано с 1С (GMT+5): {res_json}")
                return {"ok": True, "conflict": False, "error": ""}
            if response.status == 409:
                return {"ok": False, "conflict": True, "error": "409 Conflict"}
            err_text = await response.text()
            print(f"⚠️ 1С отклонила запись (статус {response.status}): {err_text}")
            return {"ok": False, "conflict": False, "error": f"HTTP {response.status}"}
    except Exception as e:
        print(f"❌ Ошибка отправки брони в 1С: {e}")
        return {"ok": False, "conflict": False, "error": str(e)}


async def sync_cancel_booking_in_crm(doctor_name: str, time_slot: str, appointment_id: int | None = None) -> bool:
    """Отменяет запись и освобождает слот (в локальной БД или в 1С/МИС)."""
    if is_local_schedule_mode():
        if appointment_id:
            return await _local_engine.release_slot(int(appointment_id))
        spec_id = await _local_engine.get_specialist_id_by_name(doctor_name)
        if spec_id:
            slot_val = time_slot.strip()
            if len(slot_val) == 5 and ":" in slot_val:
                slot_val = f"{now_almaty().strftime('%Y-%m-%d')} {slot_val}"
            return await _local_engine.release_slot_by_slot(spec_id, slot_val)
        return False

    url = f"{CRM_BASE_URL}/api/bookings"
    params = {
        "doctor": doctor_name,
        "time": time_slot,
        "timezone": ALMATY_TZ_NAME,
    }

    try:
        session = await _get_session()
        async with session.delete(url, params=params, headers=_crm_headers()) as response:
            if response.status in (200, 204):
                print(f"🗑️ 1С подтвердила отмену записи: врач {doctor_name}, слот {time_slot}")
                return True
            print(f"⚠️ Ошибка 1С при отмене записи: статус {response.status}")
            return False
    except Exception as e:
        print(f"❌ Ошибка связи с 1С при отмене: {e}")
        return False


async def sync_reschedule_booking_in_crm(
    doctor_name: str,
    old_time_slot: str,
    new_time_slot: str,
    doctor_id: int | None = None,
    old_appointment_id: int | None = None,
) -> bool:
    """Переносит запись (в локальной БД или в 1С/МИС)."""
    if is_local_schedule_mode():
        spec_id = int(doctor_id) if doctor_id else await _local_engine.get_specialist_id_by_name(doctor_name)
        if spec_id:
            new_val = new_time_slot.strip()
            old_val = old_time_slot.strip()
            if len(new_val) == 5 and ":" in new_val:
                new_val = f"{now_almaty().strftime('%Y-%m-%d')} {new_val}"
            if len(old_val) == 5 and ":" in old_val:
                old_val = f"{now_almaty().strftime('%Y-%m-%d')} {old_val}"

            ok, _ = await _local_engine.reserve_slot(
                specialist_id=spec_id,
                slot_start=new_val,
                is_admin_walkin=False,
                note=f"Перенос с {old_val}",
            )
            if not ok:
                return False
            if old_appointment_id:
                await _local_engine.release_slot(int(old_appointment_id))
            else:
                await _local_engine.release_slot_by_slot(spec_id, old_val)
            return True

    url = f"{CRM_BASE_URL}/api/bookings/reschedule"
    payload = {
        "doctor": doctor_name,
        "old_time": old_time_slot,
        "new_time": new_time_slot,
        "timezone": ALMATY_TZ_NAME,
        "utc_offset": ALMATY_UTC_OFFSET,
    }

    try:
        session = await _get_session()
        async with session.patch(url, json=payload, headers=_crm_headers()) as response:
            if response.status in (200, 204):
                return True
            if response.status not in (404, 405):
                return False
    except Exception:
        pass

    cancelled_old = await sync_cancel_booking_in_crm(doctor_name, old_time_slot)
    created_new = await sync_create_booking_in_crm({
        "doctor": doctor_name,
        "time": new_time_slot,
        "rescheduled_from": old_time_slot,
    })
    return cancelled_old and bool(created_new.get("ok"))