# -*- coding: utf-8 -*-
"""max_bot.py — интеграция с Bot API мессенджера MAX.

Long Polling: GET https://platform-api.max.ru/updates
Отправка:     POST https://platform-api.max.ru/messages?chat_id=...
Загрузка:     POST https://platform-api.max.ru/uploads
Авторизация:  заголовок Authorization: <MAX_BOT_TOKEN>
"""
import asyncio
import json
import os

import httpx

import ai_consultant
import database as db

# ВАЖНО: в контейнере Amvera у домена platform-api2.max.ru проблема с SSL-сертификатом
# (CERTIFICATE_VERIFY_FAILED). Проверенно рабочий домен — platform-api.max.ru.
# При исправлении на стороне MAX можно переключить через переменную окружения MAX_API_BASE.
MAX_API_BASE = os.environ.get("MAX_API_BASE", "https://platform-api.max.ru")

BOT_TOKEN = os.environ.get("MAX_BOT_TOKEN", "")

# Флаг статуса бота для /api/health
bot_status = {"connected": False, "last_error": None, "last_update": None}

_client = None


def _get_client():
    global _client
    if _client is None:
        _client = httpx.AsyncClient(
            base_url=MAX_API_BASE,
            headers={"Authorization": BOT_TOKEN},
            timeout=httpx.Timeout(60.0, connect=10.0),
        )
    return _client


# ---------- Отправка сообщений ----------

def _normalize_keyboard(keyboard):
    """Приводит клавиатуру к формату MAX: каждая кнопка — [[{type,text,payload},...]].
    (MAX API не принимает плоские одноуровневые списки кнопок.)"""
    if not keyboard:
        return None
    if keyboard and isinstance(keyboard[0], dict):
        return [keyboard]  # плоский список кнопок → одна строка
    return keyboard


async def send_message(chat_id, text, keyboard=None):
    """Отправка текстового сообщения. keyboard — список кнопок [[{type:'callback',text,payload},...],...]."""
    client = _get_client()
    if not chat_id:
        print(f"[max_bot] send_message: chat_id=None, сообщение не отправлено: {text[:60]!r}", flush=True)
        bot_status["last_error"] = "send_message: chat_id is None"
        return None
    body = {"text": text}
    kb = _normalize_keyboard(keyboard)
    if kb:
        body["attachments"] = [
            {"type": "inline_keyboard", "payload": {"buttons": kb}}
        ]
    try:
        resp = await client.post("/messages", params={"chat_id": chat_id}, json=body)
        resp.raise_for_status()
        return resp.json()
    except Exception as e:
        bot_status["last_error"] = str(e)
        print(f"[max_bot] send_message error (chat_id={chat_id}): {e}", flush=True)
        return None


async def upload_file(file_bytes, file_type, filename):
    """Загрузка медиафайла (image/audio/file) через POST /uploads. Возвращает token."""
    client = _get_client()
    try:
        files = {"file": (filename, file_bytes)}
        data = {"type": file_type}
        resp = await client.post("/uploads", files=files, data=data)
        resp.raise_for_status()
        payload = resp.json()
        # Ответ может содержать token прямо или во вложении
        if isinstance(payload, dict):
            return payload.get("token") or payload.get("payload", {}).get("token")
        return None
    except Exception as e:
        bot_status["last_error"] = f"upload: {e}"
        return None


async def send_photo(chat_id, photo_bytes, filename="photo.jpg"):
    token = await upload_file(photo_bytes, "image", filename)
    if not token:
        return None
    client = _get_client()
    body = {
        "attachments": [{"type": "image", "payload": {"token": token}}],
    }
    try:
        resp = await client.post("/messages", params={"chat_id": chat_id}, json=body)
        resp.raise_for_status()
        return resp.json()
    except Exception as e:
        bot_status["last_error"] = f"send_photo: {e}"
        return None


def _extract_message_id(resp_json):
    """Достаёт id сообщения из ответа POST /messages (структура может отличаться)."""
    if not isinstance(resp_json, dict):
        return None
    msg = resp_json.get("message") if isinstance(resp_json.get("message"), dict) else resp_json
    return msg.get("id") or msg.get("message_id") or resp_json.get("message_id")


async def edit_message(message_id, text, keyboard=None, chat_id=None):
    """Редактирование отправленного сообщения (PUT /messages?message_id=...)."""
    client = _get_client()
    body = {"text": text}
    if keyboard is not None:
        body["attachments"] = keyboard
    params = {"message_id": message_id}
    if chat_id:
        params["chat_id"] = chat_id
    try:
        resp = await client.put("/messages", params=params, json=body)
        resp.raise_for_status()
        return resp.json()
    except Exception as e:
        bot_status["last_error"] = f"edit_message: {e}"
        print(f"[max_bot] edit_message failed: {e}")
        return None


async def send_audio(chat_id, audio_bytes, filename="voice.webm"):
    token = await upload_file(audio_bytes, "audio", filename)
    if not token:
        return None
    client = _get_client()
    body = {
        "attachments": [{"type": "audio", "payload": {"token": token}}],
    }
    try:
        resp = await client.post("/messages", params={"chat_id": chat_id}, json=body)
        resp.raise_for_status()
        return resp.json()
    except Exception as e:
        bot_status["last_error"] = f"send_audio: {e}"
        return None


# ---------- Карточка заявки ----------

def format_lead_card(lead_data):
    """Формирует текстовую карточку новой заявки."""
    lines = [
        "🔔 НОВАЯ ЗАЯВКА с сайта «Рядом Исполнители»",
        "",
        f"📍 Район: {lead_data.get('district', '—')}",
        f"🔨 Категория: {lead_data.get('category', '—')}",
        f"👤 Имя: {lead_data.get('client_name') or '—'}",
        f"📞 Телефон: {lead_data.get('client_phone') or '—'}",
    ]
    if lead_data.get("master_name"):
        lines.append(f"👷 Мастер: {lead_data['master_name']}")
    desc = lead_data.get("description")
    if desc:
        lines.append(f"✍️ Задача: {desc}")
    if lead_data.get("photos_count"):
        lines.append(f"📷 Фото: {lead_data['photos_count']} шт.")
    if lead_data.get("has_voice"):
        lines.append("🎙 Голосовое сообщение: есть")
    return "\n".join(lines)


def format_club_lead_card(lead_data, lead_id=None):
    """Карточка заявки для закрытого клуба — БЕЗ имени и телефона клиента."""
    lines = [
        f"🔔 ЗАЯВКА №{lead_id or '?'} — «Рядом Исполнители»",
        "",
        f"🏙 Город: {lead_data.get('city') or 'Ростов-на-Дону'}",
        f"📍 Район: {lead_data.get('district', '—')}",
        f"🔨 Категория: {lead_data.get('category', '—')}",
    ]
    if lead_data.get("master_name"):
        lines.append(f"👷 Мастер: {lead_data['master_name']}")
    desc = lead_data.get("description")
    if desc:
        lines.append(f"✍️ Задача: {desc}")
    if lead_data.get("photos_count"):
        lines.append(f"📷 Фото: {lead_data['photos_count']} шт.")
    if lead_data.get("has_voice"):
        lines.append("🎙 Голосовое сообщение: есть")
    lines.append("")
    lines.append("Контакты клиента откроются после нажатия «🙋‍♂️ Беру заказ».")
    return "\n".join(lines)


async def notify_club_new_lead(lead_data, photo_files=None, voice_file=None):
    """Отправляет карточку новой заявки в закрытый клуб мастеров.
    В клубе номер телефона и имя клиента СКРЫТЫ. Если клуб не привязан —
    дублирует администратору (с контактами)."""
    if not BOT_TOKEN:
        bot_status["last_error"] = "MAX_BOT_TOKEN не задан"
        return False

    club_chat_id = db.get_setting("club_max_chat_id")
    admin_chat_id = db.get_setting("admin_max_chat_id")

    if not club_chat_id and not admin_chat_id:
        bot_status["last_error"] = "Ни клуб, ни админ не привязаны"
        return False

    lead_id = lead_data.get("lead_id")
    ok = None
    if club_chat_id:
        # Карточка в клуб: без имени и телефона, с кнопкой «Беру заказ»
        club_text = format_club_lead_card(lead_data, lead_id)
        keyboard = [[
            {"type": "callback", "text": "🙋‍♂️ Беру заказ", "payload": f"take_lead:{lead_id}"},
        ]]
        resp = await send_message(club_chat_id, club_text, keyboard=keyboard)
        ok = resp is not None
        msg_id = _extract_message_id(resp)
        if msg_id:
            db.set_lead_club_message(lead_id, msg_id)
        # Медиафайлы в клуб
        for photo in (photo_files or []):
            await send_photo(club_chat_id, photo)
        if voice_file:
            await send_audio(club_chat_id, voice_file)

    # Дубль админу (с полными контактами):
    #  — если клуб не привязан, это основной канал;
    #  — если клуб привязан, админ всё равно получает копию с контактами
    #    (карточка в клубе остаётся без имени и телефона).
    if admin_chat_id:
        admin_text = format_lead_card(lead_data)
        if lead_id:
            admin_text = f"Заявка №{lead_id}\n" + admin_text
        await send_message(admin_chat_id, admin_text)
        for photo in (photo_files or []):
            await send_photo(admin_chat_id, photo)
        if voice_file:
            await send_audio(admin_chat_id, voice_file)

    return ok is not None or bool(admin_chat_id)


# ---------- Вызов живого администратора (с сайта и из ИИ-консультанта) ----------

async def notify_admin_handoff(data):
    """Мгновенно уведомляет администратора (admin_max_chat_id) о запросе живого админа."""
    admin_chat_id = db.get_setting("admin_max_chat_id")
    if not admin_chat_id:
        bot_status["last_error"] = "handoff: admin_max_chat_id не привязан"
        return False

    lines = ["👨‍💼 ЗАПРОС ЖИВОГО АДМИНИСТРАТОРА (ИИ-консультант)", ""]
    if data.get("lead_id"):
        lines.append(f"🆔 Заявка №{data['lead_id']}")
    lines.append(f"👤 Имя: {data.get('client_name') or '—'}")
    lines.append(f"📞 Телефон / контакт: {data.get('client_phone') or '—'}")
    if data.get("summary"):
        lines.append("")
        lines.append("✍️ Суть обращения / диалог с ИИ:")
        lines.append(str(data["summary"])[:1500])
    session_id = str(data.get("session_id") or "")
    if session_id:
        source = "MAX-бот" if session_id.startswith("max:") else "сайт (ИИ-виджет)"
        lines.append("")
        lines.append(f"🌐 Источник: {source} • session: {session_id}")

    resp = await send_message(admin_chat_id, "\n".join(lines))
    return resp is not None


# ---------- Пауза ИИ для пользователя (он общается с живым админом) ----------

def _ai_paused_users():
    raw = db.get_setting("ai_paused_users", "[]")
    try:
        data = json.loads(raw)
        return [str(x) for x in data] if isinstance(data, list) else []
    except (ValueError, TypeError):
        return []


def is_ai_paused(user_id):
    return bool(user_id) and str(user_id) in _ai_paused_users()


def set_ai_paused(user_id, paused=True):
    if not user_id:
        return
    users = _ai_paused_users()
    uid = str(user_id)
    if paused and uid not in users:
        users.append(uid)
    elif not paused and uid in users:
        users = [u for u in users if u != uid]
    db.set_setting("ai_paused_users", json.dumps(users))


def _ai_keyboard():
    return [
        [{"type": "callback", "text": "👨‍💼 Позвать живого админа", "payload": "ai_handoff"}],
        [{"type": "callback", "text": "🏠 В меню", "payload": "ai_back_to_menu"}],
    ]


async def _ai_start_chat(chat_id, user_id, mode):
    """Запуск диалога с ИИ-консультантом по кнопке меню."""
    if not chat_id:
        chat_id = user_id
    if not user_id:
        await send_message(chat_id, "⚠️ Не удалось определить пользователя. Попробуйте ещё раз.")
        return
    if is_ai_paused(user_id):
        await send_message(
            chat_id,
            "👨‍💼 Вы уже общаетесь с живым администратором — напишите ваше сообщение, и он ответит здесь.",
        )
        return

    db.set_bot_state(user_id, "ai_chat", {"mode": mode, "history": []})
    if mode == "legal":
        intro = (
            "⚖️ Бесплатная первичная юридическая консультация по строительству и ремонту.\n\n"
            "Напишите ваш вопрос: договор подряда, предоплата, смета, скрытые дефекты, гарантия, "
            "спор с подрядчиком (ГК РФ гл. 37, ЗоЗПП).\n\n"
            "Ответ ИИ носит справочный характер; для разбора вашей ситуации с документами "
            "можно позвать живого администратора."
        )
    else:
        intro = (
            "🏠 Отлично! Я — ИИ-консультант «Рядом Исполнители».\n\n"
            "Опишите задачу: что нужно сделать, объём и район (ЗЖМ, СЖМ, Центр, Левенцовка, "
            "Аксай, Батайск…). Я составлю техническое задание, покажу вилку цен по Ростову-на-Дону "
            "на 2026 год и порекомендую свободных проверенных мастеров.\n\n"
            "Каталог мастеров: https://дон-строй-инфо.рф/masters.html"
        )
    await send_message(chat_id, intro)


async def _ai_handle_message(chat_id, user_id, text):
    """Сообщение клиента ИИ-консультанту в MAX-боте."""
    admin_chat_id = db.get_setting("admin_max_chat_id")

    if is_ai_paused(user_id):
        if admin_chat_id:
            await send_message(
                admin_chat_id,
                f"💬 Сообщение для администратора от пользователя (id {user_id}):\n{text}",
            )
            await send_message(chat_id, "✅ Передано администратору — он ответит здесь в ближайшее время.")
        else:
            await send_message(chat_id, "⚙️ Администратор ещё не привязан. Попробуйте позже.")
        return

    state = db.get_bot_state(user_id) or {}
    draft = state.get("draft") or {}
    mode = draft.get("mode") if draft.get("mode") in ai_consultant.VALID_MODES else "general"
    history = draft.get("history") or []

    masters = db.get_masters(only_approved=True)
    result = await ai_consultant.chat(
        session_id=f"max:{user_id}", mode=mode, message=text, history=history, masters=masters
    )
    reply = result.get("reply") or ""
    suggested = result.get("suggested_masters") or []
    if suggested:
        lines = ["", "Подходящие проверенные мастера из каталога:"]
        for m in suggested[:3]:
            free = " • свободен на этой неделе" if m.get("is_free_this_week") else ""
            lines.append(
                f"• {m.get('name')} — {m.get('specialty') or 'частный мастер'}, "
                f"{m.get('price_from') or 'цена по смете'} "
                f"({', '.join(m.get('districts') or []) or 'весь регион'}){free}"
            )
        lines.append("Каталог: https://дон-строй-инфо.рф/masters.html")
        reply = reply + "\n" + "\n".join(lines)

    if len(reply) > 3500:
        reply = reply[:3500] + "…"

    history.append({"role": "user", "content": text[:2000]})
    history.append({"role": "assistant", "content": reply[:2000]})
    draft["mode"] = mode
    draft["history"] = history[-12:]
    db.set_bot_state(user_id, "ai_chat", draft)

    await send_message(chat_id, reply, keyboard=_ai_keyboard())


async def _ai_handoff(chat_id, user_id, user=None):
    """Кнопка «Позвать живого админа»: ставим ИИ на паузу и пересылаем диалог админу."""
    if not chat_id:
        chat_id = user_id
    state = db.get_bot_state(user_id) or {}
    draft = state.get("draft") or {}
    history = draft.get("history") or []

    summary_lines = []
    for h in history[-6:]:
        prefix = "Клиент" if h.get("role") == "user" else "ИИ"
        summary_lines.append(f"{prefix}: {str(h.get('content') or '')[:300]}")
    summary = "\n".join(summary_lines) or "Клиент запросил живого администратора (история диалога пуста)."

    set_ai_paused(user_id, True)
    db.clear_bot_state(user_id)

    name = (user or {}).get("first_name") or ""
    lead_id = None
    try:
        lead_id = db.insert_lead(
            city="Ростов-на-Дону",
            district="—",
            category="Вызов админа / Юр. вопрос",
            description=summary + f"\n\n[ИИ-бот MAX, user_id: {user_id}]",
            client_name=name,
            client_phone=f"MAX: {user_id}",
            master_id=None,
        )
    except Exception as e:
        bot_status["last_error"] = f"ai_handoff lead: {e}"

    await notify_admin_handoff({
        "lead_id": lead_id,
        "client_name": name,
        "client_phone": f"MAX user_id: {user_id}",
        "summary": summary,
        "session_id": f"max:{user_id}",
    })

    await send_message(
        chat_id,
        "👨‍💼 Живой администратор подключён! Напишите ваш вопрос или телефон следующим сообщением — "
        "администратор ответит здесь в ближайшее время.\n\n"
        "(ИИ-консультант поставлен на паузу для этого диалога.)",
    )


# ---------- Обработка обновлений ----------

WELCOME_TEXT = (
    "👋 Привет! Я ИИ-помощник строительного портала «Дон-Строй-Инфо» "
    "(Ростов-на-Дону, Аксай, Батайск и область). Проект создан командой донских строителей "
    "и предпринимателей как открытая городская площадка без наценок посредников. "
    "У нас на равных представлены два сильных направления под любые задачи — от мелкого "
    "ремонта до строительства частных домов, коттеджей и VIP-коммерческих объектов под ключ: "
    "проверенные строительные компании портала и опытные частные мастера и бригады "
    "(«Рядом Исполнители»). Подскажу цены, составлю ТЗ или позову живого администратора!\n\n"
    "Выберите, что вас интересует:"
)

WELCOME_KEYBOARD = [
    [
        {"type": "callback", "text": "👷 Я мастер / бригадир", "payload": "i_am_master"},
    ],
    [
        {"type": "callback", "text": "🔐 Код для входа на сайт", "payload": "cabinet_code"},
    ],
    [
        {"type": "callback", "text": "🏠 Я заказчик / ищу мастера", "payload": "i_am_client"},
    ],
    [
        {"type": "callback", "text": "⚖️ Бесплатная юр. консультация / Админ", "payload": "legal_or_admin"},
    ],
]


def _is_group_admin(update, user_id):
    """Проверяет, является ли пользователь администратором группы, из которой пришло
    сообщение. Ищем данные о правах в разных полях события MAX (структура может
    отличаться: sender, author, flags и т.п.)."""
    if not user_id:
        return False
    message = update.get("message") or {}
    candidates = [
        update.get("sender") or {},
        message.get("sender") or {},
        message.get("author") or {},
    ]
    for obj in candidates:
        if not isinstance(obj, dict):
            continue
        # Явные флаги прав админа чата
        if obj.get("is_chat_owner") or obj.get("is_chat_admin") or obj.get("is_admin"):
            return True
        flags = obj.get("flags") or ""
        if isinstance(flags, str) and "ADMIN" in flags.upper():
            return True
    # Запасной вариант: в настройках сохранены admin_user_id и club_chat_id —
    # привязка клуба из личного чата админа уже засчитывается через is_admin_user.
    return False


async def handle_update(update):
    """Обработка одного обновления из Long Polling."""
    update_type = update.get("update_type")
    bot_status["last_update"] = update_type

    # Диагностика: логируем все типы приходящих обновлений
    print(f"[max_bot] update_type={update_type} keys={list(update.keys())}")

    if update_type == "bot_started":
        chat_id = update.get("chat_id")
        await send_message(chat_id, WELCOME_TEXT, keyboard=WELCOME_KEYBOARD)

    elif update_type == "bot_added":
        # Бота добавили в групповой чат — привязываем группу как закрытый клуб мастеров
        chat_id = (
            update.get("chat_id")
            or (update.get("message") or {}).get("recipient", {}).get("chat_id")
            or (update.get("message") or {}).get("chat_id")
        )
        print(f"[max_bot] bot_added: chat_id={chat_id}")
        if chat_id:
            db.set_setting("club_max_chat_id", chat_id)
            await send_message(
                chat_id,
                "✅ Закрытый клуб мастеров успешно привязан! Новые заявки с сайта будут приходить сюда.",
            )
        else:
            print(f"[max_bot] bot_added: chat_id не найден в update: {update}")

    elif update_type == "message_callback":
        await handle_callback(update)

    elif update_type == "message_created":
        await handle_message(update)


async def handle_callback(update):
    """Обработка нажатия inline-кнопки."""
    callback = update.get("callback") or {}
    payload = callback.get("payload")
    user = callback.get("user") or {}
    chat_id = update.get("chat_id") or (callback.get("recipient") or {}).get("chat_id")
    user_id = user.get("user_id")

    # Запасной источник user_id/chat_id (в callback-событиях они могут лежать в message)
    message = update.get("message") or {}
    if not user_id:
        sender = message.get("sender") or {}
        user_id = sender.get("user_id")
    if not chat_id:
        chat_id = (
            message.get("recipient", {}).get("chat_id")
            or message.get("chat_id")
            or callback.get("recipient", {}).get("chat_id")
        )

    # Диагностика: логируем payload нажатия (flush=True — чтобы сразу видеть в логах Amvera)
    print(f"[max_bot] callback: payload={payload!r} user_id={user_id} chat_id={chat_id} "
          f"callback_id={callback.get('callback_id')!r}", flush=True)

    # ВАЖНО: сразу снимаем индикатор загрузки с кнопки.
    # Пробуем несколько вариантов вызова — MAX отвечает 404 на неверный вариант.
    callback_id = callback.get("callback_id")
    if callback_id:
        client = _get_client()
        ack_ok = False
        for variant in (
            ("query+empty", lambda: client.post("/messages/callback", params={"callback_id": callback_id}, json={})),
            ("json-body", lambda: client.post("/messages/callback", json={"callback_id": callback_id, "user_id": user_id})),
            ("json+user", lambda: client.post("/messages/callback", params={"callback_id": callback_id}, json={"user_id": user_id})),
        ):
            try:
                resp = await variant[1]()
                print(f"[max_bot] callback ack ({variant[0]}): {resp.status_code}", flush=True)
                if resp.status_code < 300:
                    ack_ok = True
                    break
            except Exception as e:
                print(f"[max_bot] callback ack ({variant[0]}) failed: {e}", flush=True)
        if not ack_ok:
            print("[max_bot] callback ack: все варианты не сработали", flush=True)

    if payload == "cabinet_code":
        # Кнопка «🔐 Код для входа на сайт» — просим телефон и ждём его следующим сообщением
        if not chat_id:
            chat_id = user_id
        if not user_id:
            await send_message(chat_id, "⚠️ Не удалось определить пользователя. Попробуйте ещё раз.")
            return
        db.set_bot_state(user_id, "cabinet_code_phone", {})
        await send_message(
            chat_id,
            "🔐 Вход в личный кабинет мастера на сайте.\n\n"
            "Отправьте ваш номер телефона, указанный в анкете (например: +7 900 123-45-67) — "
            "я пришлю 4-значный код для входа.",
            keyboard=[CANCEL_ROW],
        )

    elif payload == "i_am_master":
        # В callback-событиях MAX chat_id может отсутствовать — тогда пишем в
        # личный диалог с пользователем (он равен его user_id)
        if not chat_id:
            chat_id = user_id
            print(f"[max_bot] callback: chat_id отсутствует, используем личный чат {chat_id}", flush=True)
        if not user_id:
            await send_message(chat_id, "⚠️ Не удалось определить пользователя. Попробуйте ещё раз.")
            return
        await start_registration(chat_id, user_id)

    elif payload and str(payload).startswith("approve_master:"):
        if not chat_id:
            chat_id = db.get_setting("admin_max_chat_id") or user_id
        await moderate_master(chat_id, user_id, str(payload).split(":", 1)[1], approve=True)

    elif payload and str(payload).startswith("reject_master:"):
        if not chat_id:
            chat_id = db.get_setting("admin_max_chat_id") or user_id
        await moderate_master(chat_id, user_id, str(payload).split(":", 1)[1], approve=False)

    elif payload and str(payload).startswith("take_lead:"):
        lead_id = str(payload).split(":", 1)[1]
        # В групповом callback chat_id может отсутствовать — используем club_chat_id
        if not chat_id:
            chat_id = db.get_setting("club_max_chat_id") or user_id
        await take_lead(chat_id, user_id, lead_id)

    elif payload and str(payload).startswith("return_lead:"):
        lead_id = str(payload).split(":", 1)[1]
        if not chat_id:
            chat_id = db.get_setting("club_max_chat_id") or user_id
        await return_lead(chat_id, user_id, lead_id)

    elif payload and str(payload).startswith("reg_skip_photos"):
        await reg_step_photos_skip(chat_id, user_id)

    elif payload and str(payload).startswith("reg_city:"):
        # Шаг «city»: ЛЮБОЕ нажатие кнопки региона гарантированно переводит анкету
        # на шаг "category" (немедленный commit в bot_states).
        if not chat_id:
            chat_id = user_id
        if not user_id:
            await send_message(chat_id, "⚠️ Не удалось определить пользователя. Нажмите «👷 Я мастер / бригадир» ещё раз.")
            return
        await reg_step_city(chat_id, user_id, str(payload).split(":", 1)[1])
        return

    elif payload and str(payload).startswith("reg_cat:"):
        await reg_step_category(chat_id, user_id, str(payload).split(":", 1)[1])

    elif payload == "reg_cancel":
        db.clear_bot_state(user_id)
        await send_message(chat_id, "❌ Регистрация отменена. Начать заново можно кнопкой «👷 Я мастер / бригадир» в меню /start.")

    elif payload == "reg_consent":
        await reg_step_consent(chat_id, user_id)

    elif payload == "i_am_client":
        # «🏠 Я заказчик / ищу мастера» → подключаем ИИ-консультанта (режим ТЗ и подбор мастеров)
        await _ai_start_chat(chat_id, user_id, "tz")

    elif payload == "legal_or_admin":
        # «⚖️ Бесплатная юр. консультация / Админ» → ИИ-консультант (режим legal)
        await _ai_start_chat(chat_id, user_id, "legal")

    elif payload == "ai_handoff":
        # «👨‍💼 Позвать живого админа» под ответом ИИ
        await _ai_handoff(chat_id, user_id, user)

    elif payload == "ai_back_to_menu":
        # Выход из диалога с ИИ в главное меню
        db.clear_bot_state(user_id)
        await send_message(chat_id, WELCOME_TEXT, keyboard=WELCOME_KEYBOARD)

    # (ack по callback выполняется в начале handle_callback — до обработчиков)


# ---------- Сценарий А: пошаговая регистрация мастеров ----------

# Основные регионы анкеты (дополнительные добавляются командой /add_region)
BASE_REGIONS = ["Ростов-на-Дону и область", "Краснодар и край", "Крым", "ДНР / ЛНР"]

REG_CATEGORIES = [
    ("stroika", "🏗 Строительство домов под ключ"),
    ("fundament", "🧱 Фундамент и бетонные работы"),
    ("krovlya", "🏠 Кровля и фасады"),
    ("remont", "🎨 Ремонт квартир и отделка"),
    ("plitka", "🛁 Плиточные работы и полы"),
    ("santehnika", "🚿 Сантехника и отопление"),
    ("elektrika", "⚡ Электрика и слаботочка"),
    ("okna", "🪟 Окна, двери и балконы"),
    ("dvor", "🌳 Двор, заборы и благоустройство"),
]

CANCEL_ROW = [{"type": "callback", "text": "❌ Отмена", "payload": "reg_cancel"}]


def _get_regions():
    """Основные регионы + дополнительные из settings['extra_regions'] (JSON-список)."""
    regions = list(BASE_REGIONS)
    raw = db.get_setting("extra_regions")
    if raw:
        try:
            extra = json.loads(raw)
            if isinstance(extra, list):
                for r in extra:
                    r = str(r).strip()
                    if r and r not in regions:
                        regions.append(r)
        except (ValueError, TypeError):
            pass
    return regions


def _city_keyboard():
    rows = [[{"type": "callback", "text": c, "payload": f"reg_city:{c}"}] for c in _get_regions()]
    rows.append(CANCEL_ROW)
    return rows


def _category_keyboard():
    # ВАЖНО: раньше здесь был баг `for _, label in REG_CATEGORIES` + f"reg_cat:{key}" —
    # NameError на шаге выбора города: после выбора региона клавиатура категорий не
    # строилась, сообщение не отправлялось, и анкета «зависала» на шаге city.
    rows = [[{"type": "callback", "text": label, "payload": f"reg_cat:{key}"}]
            for key, label in REG_CATEGORIES]
    rows.append(CANCEL_ROW)
    return rows


TOTAL_STEPS = 7  # имя → регион → категория → специализация/прайс → фото → контакт → согласие


async def start_registration(chat_id, user_id):
    """Шаг 1 анкеты: имя мастера."""
    db.set_bot_state(user_id, "name", {})
    await send_message(
        chat_id,
        "👷 Регистрация мастера в каталоге «Рядом Исполнители»\n\n"
        f"Шаг 1 из {TOTAL_STEPS}.\n"
        "Как вас представить заказчикам? (Например: Алексей К. или Бригада отделочников «Дон»)",
        keyboard=[CANCEL_ROW],
    )


async def _reg_ask_city(chat_id, user_id, draft):
    db.set_bot_state(user_id, "city", draft)
    await send_message(
        chat_id,
        f"Шаг 2 из {TOTAL_STEPS}. Выберите ваш регион работы (или напишите любой другой город текстом):",
        keyboard=_city_keyboard(),
    )


async def reg_step_city(chat_id, user_id, city):
    """Шаг 2 → 3: регион выбран (кнопкой или любым текстом), шаг районов убран
    (districts = весь регион). ГАРАНТИРОВАННО переводит анкету на шаг "category"
    с немедленным commit в bot_states — анкета больше не зацикливается на городе."""
    if not user_id:
        await send_message(chat_id, "⚠️ Не удалось определить пользователя. Нажмите «👷 Я мастер / бригадир» ещё раз.")
        return
    if not chat_id:
        chat_id = user_id

    state = db.get_bot_state(user_id) or {"draft": {}}
    draft = state.get("draft") or {}
    city = (str(city) if city else "").strip() or "Ростов-на-Дону и область"
    draft["city"] = city
    draft["districts"] = ["Весь регион / Все районы"]

    # 1) UPDATE bot_states SET step='category' ... + COMMIT + контрольное чтение
    new_step = db.update_bot_step(user_id, "category", draft)
    # 2) Если строки в bot_states не было (UPDATE затронул 0 строк) — создаём заново
    if new_step != "category":
        db.set_bot_state(user_id, "category", draft)

    print(
        f"[max_bot] reg_step_city: user_id={user_id} city={city!r} → step={new_step!r}",
        flush=True,
    )
    await _reg_ask_category(chat_id, user_id, draft)


async def _reg_ask_category(chat_id, user_id, draft):
    db.set_bot_state(user_id, "category", draft)
    await send_message(
        chat_id,
        f"Шаг 3 из {TOTAL_STEPS}. Выберите основную категорию работ (или напишите свою текстом):\n"
        "(inline-кнопки категорий прикреплены к сообщению с этим вопросом)",
        keyboard=_category_keyboard(),
    )


async def reg_step_category(chat_id, user_id, cat_key):
    """Шаг 3 → 4: категория принята (по кнопке или текстом)."""
    state = db.get_bot_state(user_id) or {"draft": {}}
    draft = state.get("draft") or {}
    # Защита от потери города, если категория пришла раньше шага city
    if not draft.get("city"):
        draft["city"] = "Ростов-на-Дону и область"
        draft["districts"] = ["Весь регион / Все районы"]
    draft["category"] = cat_key
    db.set_bot_state(user_id, "specialty_price", draft)
    await send_message(
        chat_id,
        f"Шаг 4 из {TOTAL_STEPS}.\n"
        "Опишите кратко вашу специализацию и укажите 2–5 позиций вашего мини-прайса с ценами "
        "(например: Санузел под ключ — от 85 000 ₽, укладка плитки — от 1800 ₽/м²)",
        keyboard=[CANCEL_ROW],
    )


async def reg_step_specialty_price(chat_id, user_id, text):
    state = db.get_bot_state(user_id) or {"draft": {}}
    draft = state.get("draft") or {}
    # Первая строка — специализация, остальные — позиции прайса
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    draft["specialty"] = lines[0] if lines else ""
    draft["price_list"] = "\n".join(lines)
    draft["trust_badges"] = draft.get("trust_badges") or ["На проверке администратора"]
    db.set_bot_state(user_id, "photos", draft)
    await send_message(
        chat_id,
        f"Шаг 5 из {TOTAL_STEPS}.\n"
        "Пришлите 1–3 реальных фото ваших работ — или нажмите «Пропустить — добавлю позже».",
        keyboard=[[
            {"type": "callback", "text": "⏭ Пропустить — добавлю позже", "payload": "reg_skip_photos"},
        ], CANCEL_ROW],
    )


def _extract_image_tokens(message):
    """Достаёт токены изображений из вложений сообщения MAX."""
    tokens = []
    body = message.get("body") or {}
    for att in (body.get("attachments") or []):
        if isinstance(att, dict) and att.get("type") == "image":
            payload = att.get("payload") or {}
            token = payload.get("token") or payload.get("photo_id")
            if token:
                tokens.append(str(token))
    return tokens


async def reg_step_photos(chat_id, user_id, message):
    tokens = _extract_image_tokens(message)[:3]
    if not tokens:
        await send_message(
            chat_id,
            "📷 Фото не получены. Пришлите ещё раз изображение — или нажмите «Пропустить».",
            keyboard=[[
                {"type": "callback", "text": "⏭ Пропустить — добавлю позже", "payload": "reg_skip_photos"},
            ], CANCEL_ROW],
        )
        return
    state = db.get_bot_state(user_id) or {"draft": {}}
    draft = state.get("draft") or {}
    draft["portfolio_photos"] = tokens
    await _reg_ask_contact(chat_id, user_id, draft)


async def reg_step_photos_skip(chat_id, user_id):
    state = db.get_bot_state(user_id) or {"draft": {}}
    draft = state.get("draft") or {}
    draft.setdefault("portfolio_photos", [])
    await _reg_ask_contact(chat_id, user_id, draft)


async def _reg_ask_contact(chat_id, user_id, draft):
    db.set_bot_state(user_id, "contact", draft)
    await send_message(
        chat_id,
        f"Шаг 6 из {TOTAL_STEPS}.\n"
        "Подтвердите реальный номер телефона — нажмите кнопку ниже (это быстрее, чем писать номер текстом):",
        keyboard=[[
            {"type": "request_contact", "text": "📱 Поделиться номером телефона"},
        ], CANCEL_ROW],
    )


async def reg_step_contact(chat_id, user_id, message):
    # Номер может прийти в body.contact или во вложении типа contact
    body = message.get("body") or {}
    phone = None
    contact = body.get("contact") or {}
    if isinstance(contact, dict):
        phone = contact.get("phone_number") or contact.get("phone")
    if not phone:
        for att in (body.get("attachments") or []):
            if isinstance(att, dict) and att.get("type") == "contact":
                payload = att.get("payload") or {}
                phone = payload.get("phone_number") or payload.get("phone")
                if phone:
                    break
    if not phone:
        await send_message(
            chat_id,
            "📱 Номер не получен. Нажмите кнопку ещё раз или напишите номер текстом (например: +7 900 123-45-67).",
            keyboard=[[
                {"type": "request_contact", "text": "📱 Поделиться номером телефона"},
            ], CANCEL_ROW],
        )
        return
    state = db.get_bot_state(user_id) or {"draft": {}}
    draft = state.get("draft") or {}
    draft["phone"] = str(phone)
    await _reg_ask_consent(chat_id, user_id, draft)


async def _reg_ask_consent(chat_id, user_id, draft):
    db.set_bot_state(user_id, "consent", draft)
    await send_message(
        chat_id,
        f"Шаг 7 из {TOTAL_STEPS}. Согласие на обработку персональных данных (152-ФЗ):\n\n"
        "Нажимая кнопку ниже, вы подтверждаете согласие на обработку персональных данных "
        "(имя, город, районы, контакты) и на их публикацию в открытом каталоге «Рядом Исполнители» "
        "на сайте дон-строй-инфо.рф. Данные используются только для связи с вами как заказчиком. "
        "Отозвать согласие можно в любой момент сообщением администратору.",
        keyboard=[[
            {"type": "callback", "text": "✅ Согласен на обработку ПДн и публикацию контактов", "payload": "reg_consent"},
        ], CANCEL_ROW],
    )


async def reg_step_consent(chat_id, user_id):
    state = db.get_bot_state(user_id) or {"draft": {}}
    draft = state.get("draft") or {}
    if not draft.get("phone"):
        await send_message(chat_id, "⚠️ Анкета заполнена не полностью — начните заново: кнопка «👷 Я мастер / бригадир» в меню /start.")
        db.clear_bot_state(user_id)
        return
    draft["max_user_id"] = str(user_id)
    draft["max_chat_id"] = str(chat_id)
    master_id = db.insert_master_from_registration(draft)
    db.clear_bot_state(user_id)
    await send_message(
        chat_id,
        "✅ Анкета принята и отправлена на проверку администратору! "
        "Обычно проверка занимает 10–30 минут.",
    )
    # Карточка анкеты администратору с кнопками модерации
    admin_chat_id = db.get_setting("admin_max_chat_id")
    if admin_chat_id:
        await send_admin_moderation_card(admin_chat_id, master_id, draft)
    # Фото портфолио пересылаем админу
    for token in draft.get("portfolio_photos", []):
        await send_message(admin_chat_id, f"📷 Фото работы мастера (token: {token})")


async def send_admin_moderation_card(admin_chat_id, master_id, draft):
    lines = [
        "📋 НОВАЯ АНКЕТА МАСТЕРА — на модерации",
        "",
        f"🆔 ID: {master_id}",
        f"👤 Имя: {draft.get('name', '—')}",
        f"🏙 Регион: {draft.get('city', '—')}",
        f"📍 Районы: {', '.join(draft.get('districts', [])) or '—'}",
        f"🔨 Категория: {draft.get('category', '—')}",
        f"✍️ Специализация: {draft.get('specialty', '—')}",
        f"📞 Телефон: {draft.get('phone', '—')}",
        "",
        "💰 Прайс:",
        draft.get("price_list") or "—",
    ]
    await send_message(
        admin_chat_id,
        "\n".join(lines),
        keyboard=[[
            {"type": "callback", "text": "✅ Одобрить и опубликовать", "payload": f"approve_master:{master_id}"},
            {"type": "callback", "text": "❌ Отклонить", "payload": f"reject_master:{master_id}"},
        ]],
    )


# ---------- Сценарий Б: модерация и закрытый клуб ----------

async def moderate_master(chat_id, user_id, master_id, approve):
    """Одобрение/отклонение анкеты администратором в 1 клик."""
    admin_user_id = db.get_setting("admin_max_user_id")
    admin_chat_id = db.get_setting("admin_max_chat_id")
    if not (admin_user_id and user_id and str(admin_user_id) == str(user_id)):
        await send_message(chat_id, "⛔ Модерация доступна только Администратору бота.")
        return

    master = db.get_master_by_id(master_id)
    if not master:
        await send_message(chat_id, f"⚠️ Мастер {master_id} не найден.")
        return
    if master.get("status") != "pending":
        await send_message(chat_id, f"ℹ️ Анкета мастера {master['name']} уже обработана (статус: {master.get('status')}).")
        return

    if approve:
        db.set_master_status(master_id, "approved")
        invite_link = await _create_club_invite()
        master_chat = master.get("max_chat_id")
        if master_chat:
            congrats = f"🎉 Поздравляем, {master.get('name')}! Вы опубликованы в каталоге «Рядом Исполнители»."
            if invite_link:
                congrats += f"\n🔗 Ваша одноразовая ссылка в закрытый клуб мастеров:\n{invite_link}"
            congrats += (
                "\n\n📜 Краткие правила закрытого клуба:"
                "\n• Не сливать заказы и контакты клиентов третьим лицам;"
                "\n• Без спама и рекламы в чате;"
                "\n• Берите заказ честно — первый нажал «Беру заказ»."
            )
            await send_message(master_chat, congrats)
        await send_message(
            chat_id,
            f"✅ Мастер {master.get('name')} опубликован на сайте и получил приглашение в закрытый клуб.",
        )
    else:
        db.set_master_status(master_id, "rejected")
        await send_message(chat_id, f"❌ Анкета мастера {master.get('name')} отклонена.")


async def _create_club_invite():
    """Пытается создать одноразовую ссылку-приглашение в клуб через MAX API.
    При ошибке — резервная ссылка из settings['club_invite_link']."""
    club_chat_id = db.get_setting("club_max_chat_id")
    if club_chat_id:
        client = _get_client()
        try:
            resp = await client.post(
                f"/chats/{club_chat_id}/members/invite",
                json={"uses": 1},
            )
            resp.raise_for_status()
            data = resp.json()
            link = data.get("link") or data.get("invite_link") or (data.get("payload") or {}).get("link")
            if link:
                return link
        except Exception as e:
            print(f"[max_bot] invite link failed: {e}")
    return db.get_setting("club_invite_link")


# ---------- Сценарий В: «Беру заказ» в закрытом клубе ----------

async def take_lead(chat_id, user_id, lead_id):
    """Первый мастер забирает заявку из закрытого клуба."""
    lead = db.get_lead(lead_id)
    if not lead:
        await send_message(chat_id, f"⚠️ Заявка №{lead_id} не найдена.")
        return
    if lead.get("assigned_master_id"):
        await send_message(chat_id, f"⚠️ Этот заказ уже забрал другой мастер.")
        return

    # Находим мастера по user_id (личный диалог)
    master = _find_master_by_max_user(user_id)
    if not master:
        await send_message(
            chat_id,
            "⚠️ Вы не зарегистрированы как мастер в каталоге. Нажмите «👷 Я мастер / бригадир» в меню /start, "
            "чтобы пройти регистрацию.",
        )
        return

    db.assign_lead(lead_id, master["id"], master["name"], master.get("phone") or "")

    # Редактируем пост в закрытом клубе: убираем кнопку, добавляем строку «забрал мастер»
    club_message_id = lead.get("club_message_id")
    club_chat_id = db.get_setting("club_max_chat_id")
    if club_message_id and club_chat_id:
        new_text = format_club_lead_card(lead, lead_id) + f"\n\n🔒 Заказ забрал мастер: {master['name']}"
        await edit_message(club_message_id, new_text, keyboard=[], chat_id=club_chat_id)

    # Контакты клиента — мастеру в личку, с кнопкой возврата
    await send_message(
        chat_id,
        f"📞 Контакты клиента по заявке №{lead_id}:\n"
        f"👤 Имя: {lead.get('client_name') or '—'}\n"
        f"📱 Телефон: {lead.get('client_phone') or '—'}\n"
        f"📍 Район: {lead.get('district') or '—'}\n\n"
        "Если не договорились — верните заказ в общий чат:",
        keyboard=[[
            {"type": "callback", "text": "↩️ Не договорились — вернуть в общий чат", "payload": f"return_lead:{lead_id}"},
        ]],
    )

    # Отчёт администратору
    admin_chat_id = db.get_setting("admin_max_chat_id")
    if admin_chat_id:
        await send_message(
            admin_chat_id,
            f"📋 Заявку №{lead_id} ({lead.get('district')}, {lead.get('category')}) "
            f"забрал мастер: {master['name']} ({master.get('phone') or '—'})",
        )


def _find_master_by_max_user(user_id):
    """Ищет одобренного мастера по его max_user_id в MAX."""
    conn = db.get_conn()
    try:
        row = conn.execute(
            "SELECT * FROM masters WHERE max_user_id = ? AND status = 'approved'",
            (str(user_id),),
        ).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


async def return_lead(chat_id, user_id, lead_id):
    """Мастер возвращает заявку в общий чат."""
    lead = db.get_lead(lead_id)
    if not lead:
        await send_message(chat_id, f"⚠️ Заявка №{lead_id} не найдена.")
        return
    if not lead.get("assigned_master_id"):
        await send_message(chat_id, "ℹ️ Этот заказ уже свободен.")
        return
    db.unassign_lead(lead_id)
    club_chat_id = db.get_setting("club_max_chat_id")
    if club_chat_id:
        text = format_club_lead_card(lead, lead_id)
        keyboard = [[
            {"type": "callback", "text": "🙋‍♂️ Беру заказ", "payload": f"take_lead:{lead_id}"},
        ]]
        resp = await send_message(club_chat_id, text, keyboard=keyboard)
        msg_id = _extract_message_id(resp)
        if msg_id:
            db.set_lead_club_message(lead_id, msg_id)
    await send_message(chat_id, f"↩️ Заявка №{lead_id} возвращена в общий чат клуба.")


async def send_cabinet_code(chat_id, user_id, phone_raw):
    """Выдаёт 4-значный код для входа в личный кабинет на сайте.
    Заодно привязывает max_chat_id к карточке мастера по номеру телефона."""
    import secrets as _secrets
    if not chat_id:
        chat_id = user_id
    phone_norm = db.normalize_phone(phone_raw)
    if len(phone_norm) < 12:
        await send_message(
            chat_id,
            "⚠️ Не похоже на номер телефона. Отправьте номер в формате +7 900 123-45-67.",
        )
        return
    master = db.find_master_by_phone(phone_norm)
    if not master:
        await send_message(
            chat_id,
            "⚠️ Мастер с таким телефоном не найден в каталоге.\n\n"
            "Если вы ещё не регистрировались — нажмите «👷 Я мастер / бригадир» в меню /start "
            "или заполните анкету на сайте: https://дон-строй-инфо.рф/cabinet.html",
        )
        return
    # Привязываем MAX-чат к карточке мастера, если ещё не был привязан
    if str(master.get("max_chat_id") or "") != str(chat_id):
        db.bind_max_to_master(master["id"], chat_id, user_id)
    code = db.get_valid_auth_code(phone_norm)
    if not code:
        code = str(_secrets.randbelow(9000) + 1000)
        db.save_auth_code(phone_norm, code, minutes=10)
    await send_message(
        chat_id,
        f"🔐 Ваш код для входа в личный кабинет мастера: {code}\n\n"
        "Код действует 10 минут. Введите его на странице:\n"
        "https://дон-строй-инфо.рф/cabinet.html",
    )


async def handle_message(update):
    """Обработка текстовых сообщений: анкета регистрации, /start, /bind_club, /admin."""
    message = update.get("message") or {}
    body = message.get("body") or {}
    text = (body.get("text") or "").strip()

    # chat_id может лежать в разных местах: update.chat_id, message.recipient.chat_id,
    # message.chat_id
    chat_id = (
        update.get("chat_id")
        or (message.get("recipient") or {}).get("chat_id")
        or message.get("chat_id")
    )
    sender = message.get("sender") or {}
    user_id = sender.get("user_id")
    print(f"[max_bot] message: chat_id={chat_id} user_id={user_id} text={text[:80]!r}")

    # --- Пошаговая регистрация мастера (если у пользователя активен черновик) ---
    if user_id:
        state = db.get_bot_state(user_id)
        if state and not text.startswith("/"):
            step = state.get("step")
            draft = state.get("draft") or {}
            if step == "name":
                if text:
                    draft["name"] = text
                    await _reg_ask_city(chat_id, user_id, draft)
                else:
                    await send_message(chat_id, "✍️ Напишите ваше имя или название бригады текстом.")
                return
            if step == "city":
                # Любой текст = произвольный город/регион («Волгоград», «Аксай» и т.п.)
                if text:
                    await reg_step_city(chat_id, user_id, text)
                else:
                    await send_message(chat_id, "🏙 Выберите регион кнопками выше или напишите название города текстом.")
                return
            if step == "category":
                # Категория принимается ЛЮБЫМ текстом («Фасады», «Сантехника», ...)
                if text:
                    # Сопоставляем с известными категориями, иначе сохраняем ввод как есть
                    cat_key = None
                    low = text.lower()
                    for key, label in REG_CATEGORIES:
                        if key in low or label.lower().strip("🏗🧱🏠🎨🛁🚿⚡🪟🌳 ") in low:
                            cat_key = key
                            break
                    if cat_key is None:
                        cat_key = text
                    await reg_step_category(chat_id, user_id, cat_key)
                else:
                    await send_message(chat_id, "🔨 Выберите категорию работ кнопками выше или напишите свою текстом.")
                return
            if step == "specialty_price":
                if text:
                    await reg_step_specialty_price(chat_id, user_id, text)
                else:
                    await send_message(chat_id, "✍️ Опишите специализацию и прайс текстом.")
                return
            if step == "photos":
                await reg_step_photos(chat_id, user_id, message)
                return
            if step == "contact":
                await reg_step_contact(chat_id, user_id, message)
                return
            if step == "consent":
                await send_message(chat_id, "✅ Нажмите кнопку согласия выше (или ❌ Отмена для отмены анкеты).")
                return
            if step == "ai_chat":
                # Диалог с ИИ-консультантом (режимы tz / legal / general)
                await _ai_handle_message(chat_id, user_id, text)
                return
            if step == "cabinet_code_phone":
                # Ответ на кнопку «🔐 Код для входа на сайт»: пользователь прислал телефон
                db.clear_bot_state(user_id)
                if text:
                    await send_cabinet_code(chat_id, user_id, text)
                else:
                    await send_message(chat_id, "📱 Отправьте номер телефона текстом.")
                return

    if not text:
        return

    # --- Пользователь на паузе ИИ (общается с живым администратором) ---
    if user_id and not text.startswith("/") and is_ai_paused(user_id):
        admin_chat_id = db.get_setting("admin_max_chat_id")
        if admin_chat_id:
            await send_message(
                admin_chat_id,
                f"💬 Сообщение для администратора от пользователя (id {user_id}):\n{text}",
            )
            await send_message(chat_id, "✅ Передано администратору — он ответит здесь в ближайшее время.")
        else:
            await send_message(chat_id, "⚙️ Администратор ещё не привязан. Попробуйте позже.")
        return

    # Нормализуем команду: убираем упоминание бота («@id390521417381_bot /bind_club»)
    # и лишние пробелы, приводим к нижнему регистру
    command = " ".join(text.split()).lower()
    command = " ".join(
        part for part in command.split()
        if not part.startswith("@")
    ).strip()

    # (На шагах city/category любой текст обрабатывается выше, в блоке анкеты)

    if command.startswith("/code"):
        # /code +7 900 123-45-67 — код для входа в личный кабинет на сайте
        parts = text.split(maxsplit=1)
        if len(parts) < 2 or not parts[1].strip():
            if user_id:
                db.set_bot_state(user_id, "cabinet_code_phone", {})
            await send_message(
                chat_id,
                "📱 Отправьте номер телефона в формате: /code +7 900 123-45-67\n"
                "или просто пришлите номер следующим сообщением.",
                keyboard=[CANCEL_ROW],
            )
        else:
            await send_cabinet_code(chat_id, user_id, parts[1])
        return

    if command in ("/start", "начать"):
        # Умная привязка администратора: первый /start — если admin_max_chat_id не задан
        if not db.get_setting("admin_max_chat_id"):
            db.set_setting("admin_max_chat_id", chat_id)
            if user_id:
                db.set_setting("admin_max_user_id", user_id)
            await send_message(chat_id, "🔑 Вы назначены Администратором бота «Рядом Исполнители»!")
            # Пауза: лимит MAX — не более 2 сообщений в секунду в диалог
            await asyncio.sleep(0.6)
        await send_message(chat_id, WELCOME_TEXT, keyboard=WELCOME_KEYBOARD)

    elif command == "/set_admin":
        # Принудительная привязка администратора (личный чат с ботом)
        db.set_setting("admin_max_user_id", user_id)
        db.set_setting("admin_max_chat_id", chat_id)
        await send_message(
            chat_id,
            f"🔑 Вы привязаны как Администратор (user_id: {user_id}, chat_id: {chat_id}).",
        )

    elif command == "/bind_club":
        # Привязка закрытого клуба мастеров.
        # Правила:
        #  - личный чат (chat_id == admin_max_chat_id) → привязка разрешена;
        #  - групповой чат (chat_id != admin_max_chat_id) → нужна проверка прав:
        #    sender.user_id должен совпадать с admin_max_user_id, либо пользователь
        #    должен быть администратором этой группы в MAX (по данным update).
        admin_chat_id = db.get_setting("admin_max_chat_id")
        admin_user_id = db.get_setting("admin_max_user_id")
        # Диагностика сравнения прав админа
        print(f"[max_bot] /bind_club: sender_user_id={user_id} admin_max_user_id={admin_user_id} "
              f"chat_id={chat_id} admin_max_chat_id={admin_chat_id}")
        is_private = admin_chat_id and str(admin_chat_id) == str(chat_id)
        is_admin_user = admin_user_id and user_id and str(admin_user_id) == str(user_id)
        is_group_admin = _is_group_admin(update, user_id)
        if not (is_private or is_admin_user or is_group_admin):
            await send_message(
                chat_id,
                "⛔ Команда /bind_club доступна только Администратору бота. "
                "Напишите /start в личном чате с ботом — вы станете администратором.",
            )
            return
        db.set_setting("club_max_chat_id", chat_id)
        await send_message(
            chat_id,
            "✅ Закрытый клуб мастеров успешно привязан! Новые заявки с сайта будут приходить сюда.",
        )

    elif command == "/admin":
        # Подтверждение прав администратора
        admin_chat_id = db.get_setting("admin_max_chat_id")
        if admin_chat_id and str(admin_chat_id) == str(chat_id):
            await send_message(chat_id, "✅ Вы — Администратор бота. Права подтверждены.")
        else:
            await send_message(chat_id, "⛔ Эта команда доступна только Администратору бота.")

    elif command.startswith("/add_region"):
        # Добавление дополнительного региона в анкету: /add_region Волгоград
        admin_user_id = db.get_setting("admin_max_user_id")
        admin_chat_id = db.get_setting("admin_max_chat_id")
        is_admin = (
            (admin_user_id and user_id and str(admin_user_id) == str(user_id))
            or (admin_chat_id and str(admin_chat_id) == str(chat_id))
        )
        if not is_admin:
            await send_message(chat_id, "⛔ Команда доступна только Администратору бота.")
            return
        parts = text.split(maxsplit=1)
        if len(parts) < 2 or not parts[1].strip():
            await send_message(chat_id, "Формат: /add_region Волгоград")
            return
        region = parts[1].strip()
        regions = _get_regions()
        if region in regions:
            await send_message(chat_id, f"ℹ️ Регион «{region}» уже есть в анкете.")
            return
        regions.append(region)
        db.set_setting("extra_regions", json.dumps(regions[len(BASE_REGIONS):], ensure_ascii=False))
        await send_message(
            chat_id,
            f"✅ Регион «{region}» добавлен в анкету мастеров. "
            f"Теперь он показывается на шаге выбора региона.",
        )

    elif command.startswith("/set_club_link"):
        # Резервная ссылка-приглашение в закрытый клуб: /set_club_link <url>
        admin_user_id = db.get_setting("admin_max_user_id")
        admin_chat_id = db.get_setting("admin_max_chat_id")
        is_admin = (
            (admin_user_id and user_id and str(admin_user_id) == str(user_id))
            or (admin_chat_id and str(admin_chat_id) == str(chat_id))
        )
        if not is_admin:
            await send_message(chat_id, "⛔ Команда доступна только Администратору бота.")
            return
        parts = text.split(maxsplit=1)
        if len(parts) < 2 or not parts[1].startswith("http"):
            await send_message(chat_id, "Формат: /set_club_link https://...")
            return
        db.set_setting("club_invite_link", parts[1].strip())
        await send_message(chat_id, "🔗 Резервная ссылка-приглашение в закрытый клуб сохранена.")

    elif command.startswith("/ai_resume"):
        # Снятие паузы ИИ: /ai_resume <user_id> (или /ai_resume all)
        admin_user_id = db.get_setting("admin_max_user_id")
        admin_chat_id = db.get_setting("admin_max_chat_id")
        is_admin = (
            (admin_user_id and user_id and str(admin_user_id) == str(user_id))
            or (admin_chat_id and str(admin_chat_id) == str(chat_id))
        )
        if not is_admin:
            await send_message(chat_id, "⛔ Команда доступна только Администратору бота.")
            return
        parts = text.split(maxsplit=1)
        if len(parts) < 2 or not parts[1].strip():
            paused = _ai_paused_users()
            await send_message(
                chat_id,
                "Формат: /ai_resume <user_id> (или /ai_resume all).\n"
                f"Сейчас на паузе: {', '.join(paused) if paused else 'никто'}",
            )
            return
        target = parts[1].strip()
        if target.lower() == "all":
            db.set_setting("ai_paused_users", "[]")
            await send_message(chat_id, "✅ ИИ-консультант снова включён для всех пользователей.")
        else:
            set_ai_paused(target, False)
            await send_message(chat_id, f"✅ ИИ-консультант снова включён для пользователя {target}.")


# ---------- Фоновый цикл Long Polling ----------

async def polling_loop():
    """Фоновый асинхронный цикл получения обновлений."""
    if not BOT_TOKEN:
        bot_status["last_error"] = "MAX_BOT_TOKEN не задан — бот не запущен"
        return

    client = _get_client()
    marker = None

    while True:
        try:
            # Явно перечисляем типы событий: без этого MAX API не всегда
            # отдаёт события нажатий кнопок (message_callback)
            params = {
                "timeout": 30,
                "limit": 100,
                "types": "message_created,message_callback,bot_started,bot_added",
            }
            if marker is not None:
                params["marker"] = marker
            resp = await client.get("/updates", params=params)
            resp.raise_for_status()
            data = resp.json()

            new_marker = data.get("marker")
            updates = data.get("updates") or []
            for update in updates:
                try:
                    await handle_update(update)
                except Exception as e:
                    bot_status["last_error"] = f"handle_update: {e}"

            if new_marker is not None:
                marker = new_marker
            bot_status["connected"] = True
            bot_status["last_error"] = None

        except asyncio.CancelledError:
            raise
        except Exception as e:
            bot_status["connected"] = False
            bot_status["last_error"] = f"polling: {e}"
            await asyncio.sleep(5)