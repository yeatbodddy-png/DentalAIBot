from datetime import datetime
from telebot.types import InlineKeyboardMarkup, InlineKeyboardButton
from config import bot, ADMIN_IDS
from crm_service import (
    fetch_doctors_from_crm,
    fetch_week_schedule_local,
    admin_block_walkin_slot,
    admin_release_slot,
)

WEEKDAYS_RU = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]

# Временное состояние шагов в памяти: chat_id -> {"mode": "admin" | "client", "spec_id": int, "spec_name": str, "day_str": str}
_schedule_sessions: dict[int, dict] = {}


def _is_admin(chat_id: int) -> bool:
    return chat_id in ADMIN_IDS


def _format_day_button(day_str: str, free_count: int) -> str:
    dt = datetime.strptime(day_str, "%Y-%m-%d")
    wd = WEEKDAYS_RU[dt.weekday()]
    short_date = dt.strftime("%d.%m")
    if free_count == 0:
        return f"{wd} {short_date} · нет окон"
    return f"{wd} {short_date} · {free_count} св."


async def open_specialist_picker(chat_id: int, mode: str = "admin", page: int = 1):
    """Показывает список специалистов с пагинацией для админки слотов или записи клиента."""
    _schedule_sessions[chat_id] = {"mode": mode}
    data = await fetch_doctors_from_crm(page=page, limit=6)
    doctors = data.get("doctors") or []
    total = data.get("total", len(doctors))
    limit = 6
    total_pages = max(1, (total + limit - 1) // limit)

    title = (
        "🛠 <b>Управление слотами (живая запись)</b>\nВыберите специалиста:"
        if mode == "admin"
        else "📅 <b>Запись на неделю вперёд</b>\nВыберите специалиста:"
    )

    if not doctors:
        await bot.send_message(
            chat_id,
            "⚠️ Список специалистов пуст. Проверьте расписание или добавьте специалиста в базу.",
            parse_mode="HTML",
        )
        return

    kb = InlineKeyboardMarkup(row_width=1)
    prefix = "adm_spec" if mode == "admin" else "cli_spec"
    for doc in doctors:
        label = f"{doc['name']} ({doc['spec']})" if doc.get("spec") else doc["name"]
        kb.add(InlineKeyboardButton(label, callback_data=f"{prefix}|{doc['id']}|{page}"))

    nav_buttons = []
    if page > 1:
        nav_buttons.append(InlineKeyboardButton("⬅️ Назад", callback_data=f"sched_page|{mode}|{page - 1}"))
    if page < total_pages:
        nav_buttons.append(InlineKeyboardButton("Вперёд ➡️", callback_data=f"sched_page|{mode}|{page + 1}"))
    if nav_buttons:
        kb.row(*nav_buttons)

    await bot.send_message(chat_id, title, parse_mode="HTML", reply_markup=kb)


async def show_week_days(chat_id: int, spec_id: int, spec_name: str, mode: str):
    """Показывает 7 дней вперёд с количеством свободных слотов по каждому дню."""
    week_map = await fetch_week_schedule_local(specialist_id=spec_id, days=7)
    _schedule_sessions[chat_id] = {
        "mode": mode,
        "spec_id": spec_id,
        "spec_name": spec_name,
    }

    header = (
        f"🛠 <b>Слоты на 7 дней — {spec_name}</b>\nВыберите день для управления живыми записями:"
        if mode == "admin"
        else f"📅 <b>Расписание на 7 дней — {spec_name}</b>\nВыберите удобный день:"
    )

    kb = InlineKeyboardMarkup(row_width=2)
    day_prefix = "adm_day" if mode == "admin" else "cli_day"
    buttons = []

    for day_str, slots in week_map.items():
        free_count = sum(1 for s in slots if s["status"] == "free")
        if mode == "client" and free_count == 0:
            continue
        buttons.append(
            InlineKeyboardButton(
                _format_day_button(day_str, free_count),
                callback_data=f"{day_prefix}|{spec_id}|{day_str}",
            )
        )

    if not buttons:
        await bot.send_message(
            chat_id,
            f"😔 На ближайшие 7 дней у <b>{spec_name}</b> нет свободных слотов.",
            parse_mode="HTML",
        )
        return

    for i in range(0, len(buttons), 2):
        kb.row(*buttons[i:i + 2])

    back_cb = "sched_back_specs|admin" if mode == "admin" else "sched_back_specs|client"
    kb.add(InlineKeyboardButton("⬅️ К выбору специалиста", callback_data=back_cb))

    await bot.send_message(chat_id, header, parse_mode="HTML", reply_markup=kb)


async def show_day_slots(chat_id: int, spec_id: int, spec_name: str, day_str: str, mode: str):
    """Показывает слоты выбранного дня: админу — свободные и занятые, клиенту — только свободные."""
    week_map = await fetch_week_schedule_local(specialist_id=spec_id, days=7)
    slots = week_map.get(day_str) or []
    dt = datetime.strptime(day_str, "%Y-%m-%d")
    day_title = f"{WEEKDAYS_RU[dt.weekday()]}, {dt.strftime('%d.%m.%Y')}"

    if mode == "admin":
        text = (
            f"🛠 <b>{spec_name} · {day_title}</b>\n"
            "🟢 — свободно (нажмите, чтобы занять под живую запись)\n"
            "🔴 — занято (нажмите, чтобы освободить слот)"
        )
    else:
        text = f"⏰ <b>{spec_name} · {day_title}</b>\nВыберите свободное время:"

    kb = InlineKeyboardMarkup(row_width=3)
    slot_buttons = []

    for s in slots:
        t_str = s["time"]
        status = s["status"]
        app_id = s.get("appointment_id") or 0

        if mode == "admin":
            if status == "free":
                slot_buttons.append(
                    InlineKeyboardButton(
                        f"🟢 {t_str}",
                        callback_data=f"adm_block|{spec_id}|{day_str}|{t_str}",
                    )
                )
            else:
                slot_buttons.append(
                    InlineKeyboardButton(
                        f"🔴 {t_str}",
                        callback_data=f"adm_free|{spec_id}|{day_str}|{app_id}|{t_str}",
                    )
                )
        else:
            if status == "free":
                slot_buttons.append(
                    InlineKeyboardButton(
                        f"🟢 {t_str}",
                        callback_data=f"cli_book|{spec_id}|{day_str}|{t_str}",
                    )
                )

    if not slot_buttons:
        await bot.send_message(
            chat_id,
            f"На <b>{day_title}</b> у <b>{spec_name}</b> нет доступных слотов.",
            parse_mode="HTML",
        )
        return

    for i in range(0, len(slot_buttons), 3):
        kb.row(*slot_buttons[i:i + 3])

    day_back_cb = f"adm_spec|{spec_id}|1" if mode == "admin" else f"cli_spec|{spec_id}|1"
    kb.add(InlineKeyboardButton("⬅️ К выбору дня", callback_data=day_back_cb))

    await bot.send_message(chat_id, text, parse_mode="HTML", reply_markup=kb)


@bot.callback_query_handler(
    func=lambda call: call.data
    and call.data.startswith((
        "sched_page|",
        "sched_back_specs|",
        "adm_spec|",
        "cli_spec|",
        "adm_day|",
        "cli_day|",
        "adm_block|",
        "adm_free|",
    ))
)
async def handle_schedule_callbacks(call):
    chat_id = call.message.chat.id
    parts = call.data.split("|")
    action = parts[0]

    # Пагинация списка специалистов
    if action == "sched_page":
        _, mode, page_str = parts
        if mode == "admin" and not _is_admin(chat_id):
            await bot.answer_callback_query(call.id, "Нет прав администратора", show_alert=True)
            return
        await bot.answer_callback_query(call.id)
        await open_specialist_picker(chat_id, mode=mode, page=int(page_str))
        return

    if action == "sched_back_specs":
        _, mode = parts
        if mode == "admin" and not _is_admin(chat_id):
            await bot.answer_callback_query(call.id, "Нет прав администратора", show_alert=True)
            return
        await bot.answer_callback_query(call.id)
        await open_specialist_picker(chat_id, mode=mode, page=1)
        return

    # Выбор специалиста -> показ 7 дней
    if action in ("adm_spec", "cli_spec"):
        mode = "admin" if action == "adm_spec" else "client"
        if mode == "admin" and not _is_admin(chat_id):
            await bot.answer_callback_query(call.id, "Нет прав администратора", show_alert=True)
            return
        _, spec_id_str, _page_str = parts
        spec_id = int(spec_id_str)
        docs_data = await fetch_doctors_from_crm(page=1, limit=100)
        spec_name = next(
            (d["name"] for d in (docs_data.get("doctors") or []) if str(d["id"]) == str(spec_id)),
            f"Специалист #{spec_id}",
        )
        await bot.answer_callback_query(call.id)
        await show_week_days(chat_id, spec_id=spec_id, spec_name=spec_name, mode=mode)
        return

    # Выбор дня -> показ слотов дня
    if action in ("adm_day", "cli_day"):
        mode = "admin" if action == "adm_day" else "client"
        if mode == "admin" and not _is_admin(chat_id):
            await bot.answer_callback_query(call.id, "Нет прав администратора", show_alert=True)
            return
        _, spec_id_str, day_str = parts
        spec_id = int(spec_id_str)
        spec_name = _schedule_sessions.get(chat_id, {}).get("spec_name") or f"Специалист #{spec_id}"
        await bot.answer_callback_query(call.id)
        await show_day_slots(chat_id, spec_id=spec_id, spec_name=spec_name, day_str=day_str, mode=mode)
        return

    # Админ занимает свободный слот под живую запись
    if action == "adm_block":
        if not _is_admin(chat_id):
            await bot.answer_callback_query(call.id, "Нет прав администратора", show_alert=True)
            return
        _, spec_id_str, day_str, t_str = parts
        spec_id = int(spec_id_str)
        slot_start = f"{day_str} {t_str}"
        ok, msg = await admin_block_walkin_slot(
            specialist_id=spec_id,
            slot_start=slot_start,
            note="Живая запись (админ)",
        )
        await bot.answer_callback_query(call.id, msg, show_alert=not ok)
        spec_name = _schedule_sessions.get(chat_id, {}).get("spec_name") or f"Специалист #{spec_id}"
        await show_day_slots(chat_id, spec_id=spec_id, spec_name=spec_name, day_str=day_str, mode="admin")
        return

    # Админ освобождает ранее занятый слот
    if action == "adm_free":
        if not _is_admin(chat_id):
            await bot.answer_callback_query(call.id, "Нет прав администратора", show_alert=True)
            return
        _, spec_id_str, day_str, app_id_str, t_str = parts
        spec_id = int(spec_id_str)
        app_id = int(app_id_str)
        released = await admin_release_slot(app_id)
        feedback = f"Слот {day_str} {t_str} освобождён" if released else "Не удалось освободить слот"
        await bot.answer_callback_query(call.id, feedback, show_alert=not released)
        spec_name = _schedule_sessions.get(chat_id, {}).get("spec_name") or f"Специалист #{spec_id}"
        await show_day_slots(chat_id, spec_id=spec_id, spec_name=spec_name, day_str=day_str, mode="admin")
        return