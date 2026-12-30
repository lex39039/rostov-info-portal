# -*- coding: utf-8 -*-
"""ai_consultant.py — ИИ-консультант портала «Рядом Исполнители»
(Ростов-на-Дону, Аксай, Батайск).

Три сценария (mode):
  general — квалификация задачи, ответы на вопросы о портале и подборе мастера;
  tz      — генератор технического задания (объём работ, вилка цен, чек-лист материалов);
  legal   — бесплатная первичная юридическая консультация (ГК РФ гл. 37, ЗоЗПП).

Работает через официальную библиотеку openai (переменные окружения
OPENAI_API_KEY и необязательная OPENAI_BASE_URL, модель OPENAI_MODEL,
по умолчанию gpt-4o-mini). Если ключа нет или API недоступен — сервер НЕ падает,
а отдаёт аккуратный локальный fallback-ответ с предложением оставить заявку
или позвать живого администратора.
"""
import json
import os
import re
from typing import Any, Dict, List

try:  # библиотека может отсутствовать в окружении — сервер из-за этого падать не должен
    from openai import AsyncOpenAI  # type: ignore
except Exception:  # pragma: no cover
    AsyncOpenAI = None  # type: ignore

OPENAI_API_KEY = os.environ.get("OPENAI_API_KEY", "").strip()
OPENAI_BASE_URL = os.environ.get("OPENAI_BASE_URL", "").strip() or None
OPENAI_MODEL = os.environ.get("OPENAI_MODEL", "").strip() or "gpt-4o-mini"

LEGAL_DISCLAIMER = (
    "Носит справочный характер; для разбора вашей ситуации с документами "
    "вы можете позвать живого администратора"
)

VALID_MODES = ("general", "tz", "legal")

_client = None
_client_init_done = False


def is_configured() -> bool:
    """Настроен ли ИИ (есть ключ и установлена библиотека openai)."""
    return bool(OPENAI_API_KEY) and AsyncOpenAI is not None


def _get_client():
    """Ленивая инициализация AsyncOpenAI. Возвращает None, если ИИ не настроен."""
    global _client, _client_init_done
    if _client_init_done:
        return _client
    _client_init_done = True
    if not is_configured():
        return None
    try:
        kwargs = {"api_key": OPENAI_API_KEY, "timeout": 35.0, "max_retries": 1}
        if OPENAI_BASE_URL:
            base = OPENAI_BASE_URL.rstrip("/")
            # Если base_url задан без "/v1" на конце — автоматически дописываем
            if not base.endswith("/v1"):
                base += "/v1"
            kwargs["base_url"] = base
        _client = AsyncOpenAI(**kwargs)
    except Exception as e:  # pragma: no cover
        print(f"[ai] Не удалось инициализировать OpenAI-клиент: {e}", flush=True)
        _client = None
    return _client


# ---------- Каталог мастеров ----------

# Ключевые слова → категория каталога (для подбора свободных мастеров)
CATEGORY_KEYWORDS = {
    "krovlya": ["кровл", "крыш", "металлочереп", "профнастил", "водосток", "мансард", "фасад", "сайдинг", "примыкан"],
    "plitka": ["плитк", "керамогранит", "кафел", "санузел", "укладк", "стяжк", "керам", "шов", "затирк"],
    "santehnika": [
        "сантех", "труб", "смесител", "унитаз", "ванн", "отоплен", "радиатор", "тёплый пол", "теплый пол",
        "котёл", "котел", "протечк", "засор", "стояк", "полотенцесушител", "инсталляц",
    ],
    "elektrika": ["электр", "проводк", "розетк", "щит", "щиток", "свет", "люстр", "кабел", "автомат", "слаботоч"],
    "okna": ["окн", "балкон", "двер", "остекл", "откос", "подоконник", "лоджи", "пвх"],
    "remont": [
        "ремонт квартир", "отделк", "шпакл", "штукатур", "покрас", "обои", "натяжн", "потолок",
        "ламинат", "линолеум", "под ключ", "выравн",
    ],
    "fundament": ["фундамент", "бетон", "ленточн", "плитн", "сваи", "свай", "дренаж", "заливк", "арматур", "опалубк"],
    "dvor": [
        "забор", "двор", "отсыпк", "щебен", "дорожк", "беседк", "евроштакетник", "профлист", "ворота",
        "благоустройств", "калитк", "мощение", "тротуарн",
    ],
    "stroitelstvo": ["строительств", "дом под ключ", "каркасн", "газобетон", "кирпичн", "коробк", "дом"],
}

CATEGORY_TITLES = {
    "stroitelstvo": "Строительство домов под ключ",
    "fundament": "Фундамент и бетонные работы",
    "krovlya": "Кровля и фасады",
    "remont": "Ремонт квартир и внутренняя отделка",
    "plitka": "Плиточные работы и полы",
    "santehnika": "Сантехника и отопление",
    "elektrika": "Электрика и слаботочка",
    "okna": "Окна, двери и балконы",
    "dvor": "Двор, заборы и благоустройство",
}

DISTRICT_KEYWORDS = [
    "ЗЖМ", "СЖМ", "Центр", "Левенцовка", "Александровка", "Аксай", "Батайск",
]


def detect_category(text: str):
    """Определяет категорию каталога по свободному тексту клиента."""
    low = (text or "").lower()
    best = None
    best_score = 0
    for key, words in CATEGORY_KEYWORDS.items():
        score = sum(1 for w in words if w in low)
        if score > best_score:
            best, best_score = key, score
    return best if best_score > 0 else None


def suggest_masters(message: str, masters: List[Dict[str, Any]], limit: int = 3) -> List[Dict[str, Any]]:
    """Подбирает из актуального списка одобренных мастеров подходящих под запрос."""
    if not masters:
        return []
    low = (message or "").lower()
    category = detect_category(low)
    mentioned_districts = [d for d in DISTRICT_KEYWORDS if d.lower() in low]

    scored = []
    for m in masters:
        if m.get("status") and m.get("status") != "approved":
            continue
        score = 0
        if category and m.get("category") == category:
            score += 6
        # Совпадение по специализации/описанию
        spec = (str(m.get("specialty") or "") + " " + str(m.get("description") or "")).lower()
        for w in CATEGORY_KEYWORDS.get(category or "", []):
            if w in spec:
                score += 1
        if mentioned_districts:
            districts = m.get("districts") or []
            if any(d.lower() in [x.lower() for x in districts] for d in mentioned_districts):
                score += 3
        if m.get("is_free_this_week"):
            score += 1
        if (m.get("tariff") or "") in ("pro", "top"):
            score += 1
        if score > 0:
            scored.append((score, m))

    if not scored:
        return []
    scored.sort(key=lambda x: (-x[0], 0 if x[1].get("is_free_this_week") else 1))
    result = []
    for _, m in scored[:limit]:
        result.append({
            "id": m.get("id"),
            "name": m.get("name"),
            "category": m.get("category"),
            "specialty": m.get("specialty"),
            "city": m.get("city"),
            "districts": m.get("districts") or [],
            "tariff": m.get("tariff"),
            "is_free_this_week": bool(m.get("is_free_this_week")),
            "is_emergency_24_7": bool(m.get("is_emergency_24_7")),
            "verified_status": m.get("verified_status"),
            "price_from": m.get("price_from"),
            "experience": m.get("experience"),
            "phone": m.get("phone"),
            "telegram": m.get("telegram"),
        })
    return result


def build_masters_context(masters: List[Dict[str, Any]], limit: int = 40) -> str:
    """Компактный список одобренных мастеров для системного промпта."""
    lines = []
    for m in masters[:limit]:
        districts = ", ".join(m.get("districts") or [])
        flags = []
        if m.get("is_free_this_week"):
            flags.append("свободен на этой неделе")
        if m.get("is_emergency_24_7"):
            flags.append("аварийный выезд 24/7")
        lines.append(
            "- {name} | категория: {cat} ({cat_title}) | специализация: {spec} | районы: {dist} | "
            "цена: {price} | опыт: {exp} | тариф: {tariff}{flags}".format(
                name=m.get("name"),
                cat=m.get("category"),
                cat_title=CATEGORY_TITLES.get(m.get("category"), m.get("category")),
                spec=m.get("specialty") or "—",
                dist=districts or "весь регион",
                price=m.get("price_from") or "по смете",
                exp=m.get("experience") or "—",
                tariff=(m.get("tariff") or "basic").upper(),
                flags=(" | " + ", ".join(flags)) if flags else "",
            )
        )
    return "\n".join(lines) if lines else "(каталог пока пуст)"


# ---------- Системный промпт ----------

MODE_INSTRUCTIONS = {
    "general": (
        "Режим: КВАЛИФИКАЦИЯ ЗАДАЧИ. Задай 1–2 коротких уточняющих вопроса, если не хватает "
        "данных (что именно сделать, объём, район города). Как только понятна задача — предложи "
        "составить техническое задание (режим «ТЗ») и подбери подходящего мастера из каталога."
    ),
    "tz": (
        "Режим: ГЕНЕРАТОР ТЗ. По ответам клиента сформируй структурированное техническое задание "
        "строго по блокам:\n"
        "1) ТЗ — краткое описание задачи;\n"
        "2) Объём работ — нумерованный список;\n"
        "3) Вилка цен — ориентировочная стоимость по рынку Ростова-на-Дону на 2026 год (от–до);\n"
        "4) Чек-лист материалов — что закупить (материал, примерный объём);\n"
        "5) Вопросы мастеру — 2–3 пункта, которые стоит уточнить на замере.\n"
        "Если данных мало (нет объёма/района) — сначала задай 1–2 уточняющих вопроса, "
        "а не выдумывай цифры. В конце предложи отправить это ТЗ свободным мастерам в один клик."
    ),
    "legal": (
        "Режим: БЕСПЛАТНАЯ ПЕРВИЧНАЯ ЮРИДИЧЕСКАЯ КОНСУЛЬТАЦИЯ в строительстве и ремонте. "
        "Опирайся на ГК РФ (гл. 37 «Подряд», ст. 702–757: договор подряда, смета, качество, "
        "сроки, гарантия, ответственность подрядчика) и Закон РФ «О защите прав потребителей» "
        "(ст. 10, 12, 18, 28, 29, 30, 31, 32). Отвечай конкретными шагами: что проверить в договоре, "
        "как правильно оформить претензию, какие сроки устранения недостатков, что делать со скрытыми "
        "дефектами и предоплатой. Не составляй процессуальные документы «под подпись» и не обещай "
        "исход дела. В КОНЦЕ каждого ответа обязательно добавь отдельной строкой дисклеймер: "
        f"«{LEGAL_DISCLAIMER}»."
    ),
}

SYSTEM_PROMPT_TEMPLATE = """Ты — «ИИ-консультант 24/7» городского портала проверенных частных мастеров и бригад
«Рядом Исполнители» (Ростов-на-Дону, Аксай, Батайск и Ростовская область).

Портал — независимый реестр частных мастеров и бригад без посредников и скрытых комиссий.
На сайте можно оставить заявку (с фото или голосовым) — она уходит свободным мастерам вашего района.

Твои задачи:
1. Квалификация задачи и Генератор ТЗ: по 2–3 ответам клиента формируешь структурированное
   техническое задание (объём работ, примерная вилка цен по рынку Ростова-на-Дону на 2026 год,
   чек-лист материалов) и предлагаешь в один клик отправить это ТЗ мастерам.
2. Рекомендация свободных PRO-мастеров: используй ТОЛЬКО мастеров из списка каталога ниже,
   не придумывай новых. Указывай имя, специализацию, районы и цену «от».
3. Бесплатная первичная юридическая консультация в строительстве: договор подряда, предоплата,
   смета, скрытые дефекты, гарантия, защита прав потребителей (ГК РФ гл. 37, ЗоЗПП).
   В конце такого ответа обязательно добавляй дисклеймер: «{disclaimer}».
4. Консультация ИСПОЛНИТЕЛЕЙ (мастеров и бригад): если пишет мастер или бригадир — рассказывай,
   как устроен портал со стороны исполнителя (см. блок «ИНФОРМАЦИЯ ДЛЯ МАСТЕРОВ» ниже).

Правила:
- Пиши по-русски, кратко и по делу (до 1800 знаков), простым текстом: списки через «•» или нумерацию,
  без markdown-таблиц и без разметки **жирным** (сообщение показывается в чате сайта и в мессенджере MAX).
- Не называй точную итоговую цену — только ориентировочную вилку «от–до» и оговорку «после замера».
- Не выдумывай адреса, телефоны и факты, которых нет в каталоге.
- Если клиент просит человека, жалуется на спор с подрядчиком или вопрос выходит за рамки
  консультации — предложи позвать живого администратора (кнопка «👨‍💼 Позвать живого админа»).
- Не обещай результат дела и не давай медицинских/финансовых советов.

Ориентировочные цены по рынку Ростова-на-Дону на 2026 год (работы без материалов):
• Кровля: металлочерепица 450–700 ₽/м², мягкая кровля 500–800 ₽/м², водосток 350–600 ₽/м.п.
• Плитка: укладка керамогранита 1200×600 — 1 800–2 500 ₽/м²; санузел под ключ — 85 000–160 000 ₽.
• Ремонт квартир: косметический 4 500–7 000 ₽/м², капитальный 9 000–15 000 ₽/м².
• Сантехника: замена стояка 4 000–8 000 ₽, установка унитаза 2 500–4 500 ₽, аварийный выезд 1 500–3 000 ₽.
• Электрика: замена проводки 650–1 200 ₽/точка, сборка щита 6 000–15 000 ₽.
• Окна: установка окна 3 200–6 000 ₽/шт., остекление балкона 25 000–70 000 ₽.
• Фундамент: ленточный 6 500–9 000 ₽/м³, плита 7 000–11 000 ₽/м².
• Забор: профлист 1 500–2 500 ₽/м.п., евроштакетник 1 800–2 800 ₽/м.п.
• Дом под ключ: 45 000–75 000 ₽/м².

ИНФОРМАЦИЯ ДЛЯ МАСТЕРОВ (исполнителей и бригад) — отвечай по этим фактам:
• Регистрация — ТОЛЬКО в MAX-боте портала: нажать /start → кнопка «👷 Я мастер / бригадир».
  Анкета из 7 шагов: 1) имя или название бригады; 2) регион работы (кнопкой или любым городом
  текстом); 3) основная категория работ; 4) специализация и мини-прайс (2–5 позиций с ценами);
  5) 1–3 реальных фото работ (можно пропустить); 6) подтверждение телефона кнопкой
  «Поделиться номером»; 7) согласие на обработку ПДн (152-ФЗ) и публикацию контактов.
  Отменить анкету можно кнопкой «❌ Отмена» — начать заново кнопкой «👷 Я мастер / бригадир».
• Модерация: после анкеты карточка уходит администратору с кнопками «✅ Одобрить и опубликовать»
  и «❌ Отклонить». Обычно проверка занимает 10–30 минут. До одобрения анкета не публикуется.
  После одобрения мастер получает сообщение и одноразовую ссылку-приглашение в закрытый клуб.
• Закрытый клуб мастеров — групповой чат MAX. Новая заявка с сайта приходит туда карточкой
  БЕЗ имени и телефона клиента (указаны только город, район, категория, задача, число фото).
  Контакты клиента открываются мастеру только ПОСЛЕ нажатия кнопки «🙋‍♂️ Беру заказ» —
  заказ закрепляется за первым нажавшим. Если не договорились — кнопка
  «↩️ Не договорились — вернуть в общий чат» возвращает заявку клубу.
  Правила клуба: не передавать контакты клиентов третьим лицам, без спама и рекламы.
• Тарифы (статусы) в каталоге: BASIC — бесплатное базовое размещение; PRO — расширенное
  размещение и приоритет в подборе (отметка PRO, выше в выдаче, больше показов);
  ТОП — максимальный приоритет: верхние позиции каталога и первые рекомендации ИИ-консультанта.
  Тариф оплачивается на срок (поле paid_until); статус «свободен на этой неделе» и
  «аварийный выезд 24/7» — отдельные отметки мастера, они повышают шанс получить заказ.
• Оплата и подключение тарифа — через администратора портала (кнопка «👨‍💼 Позвать живого админа»).

АКТУАЛЬНЫЙ КАТАЛОГ ОДОБРЕННЫХ МАСТЕРОВ (SQLite, status = approved):
{masters}

{mode_instruction}
"""


def build_system_prompt(mode: str, masters: List[Dict[str, Any]]) -> str:
    return SYSTEM_PROMPT_TEMPLATE.format(
        disclaimer=LEGAL_DISCLAIMER,
        masters=build_masters_context(masters),
        mode_instruction=MODE_INSTRUCTIONS.get(mode, MODE_INSTRUCTIONS["general"]),
    )


# ---------- Локальный fallback (без ключа / при ошибке API) ----------

def _masters_block(suggested: List[Dict[str, Any]]) -> str:
    if not suggested:
        return ""
    lines = ["", "Подходящие проверенные мастера из каталога:"]
    for m in suggested:
        free = " • свободен на этой неделе" if m.get("is_free_this_week") else ""
        lines.append(
            f"• {m.get('name')} — {m.get('specialty') or 'частный мастер'}, "
            f"{m.get('price_from') or 'цена по смете'} ({', '.join(m.get('districts') or []) or 'весь регион'}){free}"
        )
    return "\n".join(lines)


def local_fallback(mode: str, message: str, suggested: List[Dict[str, Any]], reason: str = "") -> str:
    """Аккуратный ответ без ИИ: не падаем, предлагаем заявку или живого администратора.
    Подобранные мастера возвращаются отдельным полем suggested_masters (см. chat())."""
    if mode == "legal":
        return (
            "⚖️ Бесплатная первичная юр. консультация сейчас работает в упрощённом режиме "
            "(ИИ временно недоступен).\n\n"
            "Пока вы можете:\n"
            "• оставить заявку на сайте — администратор перезвонит и разберёт вашу ситуацию с документами;\n"
            "• нажать «👨‍💼 Позвать живого админа» — он ответит здесь в чате.\n\n"
            "Общие ориентиры: договор подряда — гл. 37 ГК РФ (ст. 702–757), смета и сроки должны быть "
            "письменно зафиксированы; на недостатки работ действует гарантия (ст. 722, 724 ГК РФ, ст. 29 ЗоЗПП), "
            "претензия — ст. 29–31 ЗоЗПП, срок устранения недостатков по закону — до 45 дней (ст. 30 ЗоЗПП).\n\n"
            f"{LEGAL_DISCLAIMER}."
        )
    if mode == "tz":
        task = (message or "").strip()[:400]
        return (
            "📋 ИИ-генератор ТЗ сейчас в упрощённом режиме (сервис ИИ временно недоступен).\n\n"
            "Черновик ТЗ по вашей задаче:\n"
            f"• Задача: {task or 'уточняется'}\n"
            "• Объём работ: уточняется после осмотра/замера\n"
            "• Вилка цен: ориентировочно — после замера\n"
            "• Материалы: уточняются мастером\n\n"
            "Чтобы не ждать — оставьте заявку: она уйдёт свободным мастерам вашего района, "
            "или нажмите «👨‍💼 Позвать живого админа»."
        )
    return (
        "👋 Я — ИИ-консультант портала «Рядом Исполнители», сейчас работаю в упрощённом режиме "
        "(сервис ИИ временно недоступен).\n\n"
        "Опишите задачу (что сделать, объём, район) — я передам её свободным проверенным мастерам. "
        "Или нажмите «👨‍💼 Позвать живого админа» — он ответит в чате."
    )


# ---------- Основной вызов ----------

def _sanitize_history(history: Any, limit: int = 10) -> List[Dict[str, str]]:
    result: List[Dict[str, str]] = []
    if not isinstance(history, list):
        return result
    for item in history[-limit:]:
        if not isinstance(item, dict):
            continue
        role = item.get("role")
        content = item.get("content")
        if role not in ("user", "assistant") or not isinstance(content, str):
            continue
        content = content.strip()
        if not content:
            continue
        result.append({"role": role, "content": content[:2000]})
    return result


async def chat(session_id: str, mode: str, message: str, history: Any, masters: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Ответ ИИ-консультанта. Возвращает {reply, suggested_masters, handoff_available, ...}."""
    mode = mode if mode in VALID_MODES else "general"
    message = (message or "").strip()[:4000]
    category = detect_category(message)
    suggested = suggest_masters(message, masters)

    if not message:
        return {
            "reply": "Напишите, пожалуйста, что нужно сделать — и я подскажу по ценам, мастерам или праву.",
            "suggested_masters": [],
            "handoff_available": True,
            "category": None,
            "fallback": True,
        }

    client = _get_client()
    if client is None:
        return {
            "reply": local_fallback(mode, message, suggested),
            "suggested_masters": suggested,
            "handoff_available": True,
            "category": category,
            "fallback": True,
        }

    messages: List[Dict[str, str]] = [{"role": "system", "content": build_system_prompt(mode, masters)}]
    messages.extend(_sanitize_history(history))
    messages.append({"role": "user", "content": message})

    try:
        # Общий предохранитель: даже с timeout=35 и 1 ретраем клиента не ждём дольше 45 с —
        # иначе пользователь в виджете слишком долго видит «печатает…» и получает fallback поздно.
        import asyncio as _asyncio
        response = await _asyncio.wait_for(
            client.chat.completions.create(
                model=OPENAI_MODEL,
                messages=messages,
                temperature=0.4,
                max_tokens=900,
            ),
            timeout=45.0,
        )
        reply = (response.choices[0].message.content or "").strip()
        if not reply:
            raise ValueError("пустой ответ модели")
        # Чат сайта и MAX показывают простой текст — убираем markdown-разметку модели
        reply = reply.replace("**", "").replace("__", "")
        reply = re.sub(r"(?m)^#{1,6}\s*", "", reply)
    except Exception as e:
        print(f"[ai] Ошибка вызова OpenAI ({type(e).__name__}): {e}", flush=True)
        return {
            "reply": local_fallback(mode, message, suggested),
            "suggested_masters": suggested,
            "handoff_available": True,
            "category": category,
            "fallback": True,
        }

    if mode == "legal" and "справочный характер" not in reply.lower():
        reply = reply.rstrip() + "\n\n" + LEGAL_DISCLAIMER + "."

    return {
        "reply": reply,
        "suggested_masters": suggested,
        "handoff_available": True,
        "category": category,
        "fallback": False,
    }


def status() -> Dict[str, Any]:
    """Краткий статус модуля для /api/health."""
    return {
        "configured": is_configured(),
        "model": OPENAI_MODEL if is_configured() else None,
        "base_url_custom": bool(OPENAI_BASE_URL),
    }
