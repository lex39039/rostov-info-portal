# -*- coding: utf-8 -*-
"""main.py — FastAPI сервис «Рядом Исполнители» (Ростов-на-Дону, Аксай, Батайск).

Эндпоинты:
  GET  /api/health      — статус сервера, бота MAX и ИИ-консультанта
  GET  /api/masters     — одобренные мастера (?city=Ростов-на-Дону)
  POST /api/leads       — приём заявки (multipart/form-data) + уведомление в MAX
  POST /api/ai/chat     — ИИ-консультант (режимы general | tz | legal)
  POST /api/ai/handoff  — вызов живого администратора с сайта
"""
import asyncio
import json
import os
import secrets
import time
import uuid
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Any, List, Optional

from fastapi import FastAPI, File, Form, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

import ai_consultant
import database as db
import max_bot

MAX_PHOTOS = 10
MAX_PHOTO_BYTES = 15 * 1024 * 1024
MAX_VOICE_BYTES = 25 * 1024 * 1024

# Загрузки личного кабинета (фото работ / видео с объекта).
# На Amvera постоянный диск смонтирован в /data.
UPLOAD_DIR = "/data/uploads" if (os.path.isdir("/data") or os.path.exists("/data")) else os.path.join(os.path.dirname(os.path.abspath(__file__)), "uploads")
os.makedirs(UPLOAD_DIR, exist_ok=True)

MAX_PORTFOLIO_PHOTOS = 12
MAX_UPLOAD_PHOTO_BYTES = 15 * 1024 * 1024
MAX_UPLOAD_VIDEO_BYTES = 80 * 1024 * 1024
ALLOWED_IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp", ".gif"}
ALLOWED_VIDEO_EXT = {".mp4", ".webm", ".mov", ".m4v"}

RATE_LIMIT_MAX = 5          # не более 5 заявок
RATE_LIMIT_WINDOW = 600     # за 10 минут с одного IP

# Стартовый каталог мастеров (дублирует ../masters.json — на случай,
# если на сервере файл недоступен).
_EMBEDDED_MASTERS = [
    {
        "id": "m-001",
        "name": "Алексей К. (Бригада плиточников)",
        "category": "plitka",
        "specialty": "Санузлы под ключ, укладка крупноформатного керамогранита",
        "districts": ["ЗЖМ", "СЖМ", "Центр"],
        "tariff": "pro",
        "paid_until": "2027-12-31",
        "is_free_this_week": True,
        "is_emergency_24_7": False,
        "verified_status": "Самозанятый • Проверен",
        "trust_badges": ["На сайте с 2026 года", "Реальные фото проверены", "Без жалоб"],
        "price_from": "от 1 800 ₽/м²",
        "experience": "Опыт 11 лет",
        "phone": "+7 (900) 000-00-01",
        "telegram": "master_rostov",
        "description": "Бригада из 4 человек, специализируется на плиточных работах в Ростове-на-Дону. Сдали более 200 санузлов в ЖК «Гринвуд» и на Левенцовке, работаем с крупноформатным керамогранитом 1200×600.",
    },
    {
        "id": "m-002",
        "name": "Сергей М. (Кровля и фасады)",
        "category": "krovlya",
        "specialty": "Монтаж мягкой и металлочерепичной кровли, водосточные системы",
        "districts": ["Центр", "Левенцовка", "Александровка"],
        "tariff": "top",
        "paid_until": "2027-06-30",
        "is_free_this_week": False,
        "is_emergency_24_7": False,
        "verified_status": "ИП • Проверен",
        "trust_badges": ["На сайте с 2026 года", "Гарантия 3 года", "Без жалоб"],
        "price_from": "от 450 ₽/м²",
        "experience": "Опыт 14 лет",
        "phone": "+7 (900) 000-00-02",
        "telegram": "krovlya_serial",
        "description": "Частный мастер по кровле в Ростове-на-Дону: более 300 крыш за 14 лет. Работает по Аксаю и Батайску, специализируется на мансардах и сложных примыканиях. Даёт письменную гарантию 3 года.",
    },
    {
        "id": "m-003",
        "name": "Владимир П. (Сантехника и отопление)",
        "category": "santehnika",
        "specialty": "Аварийный сантехник, замена стояков, монтаж тёплого пола",
        "districts": ["ЗЖМ", "СЖМ", "Центр", "Левенцовка", "Батайск"],
        "tariff": "pro",
        "paid_until": "2027-12-31",
        "is_free_this_week": True,
        "is_emergency_24_7": True,
        "verified_status": "Самозанятый • Проверен",
        "trust_badges": ["Аварийка 24/7", "Выезд за 40 минут", "Без жалоб"],
        "price_from": "от 900 ₽/услуга",
        "experience": "Опыт 9 лет",
        "phone": "+7 (900) 000-00-03",
        "telegram": "sanitchnik_don",
        "description": "Сантехник с выездом по всему Ростова-на-Дону и Батайску. Устраняет аварии круглосуточно",
    },
    {
        "id": "m-004",
        "name": "Игорь Д. (Электрика)",
        "category": "elektrika",
        "specialty": "Замена проводки под ключ, щитки, слаботочные сети",
        "districts": ["СЖМ", "Центр", "Левенцовка"],
        "tariff": "top",
        "paid_until": "2026-01-01",
        "is_free_this_week": False,
        "is_emergency_24_7": True,
        "verified_status": "ИП • Проверен",
        "trust_badges": ["Допуск до 1000В", "Реальные фото проверены"],
        "price_from": "от 650 ₽/точка",
        "experience": "Опыт 12 лет",
        "phone": "+7 (900) 000-00-04",
        "telegram": "elektrik_rostov",
        "description": "Электрик в Ростове-на-Дону: полная замена проводки в квартирах и домах, сборка щитов, интернет и ТВ-сеть. Аварийный выезд 24/7 по СЖМ, Центру и Левенцовке.",
    },
    {
        "id": "m-005",
        "name": "Бригада «Фундамент-Юг»",
        "category": "fundament",
        "specialty": "Ленточные и плитные фундаменты, бетонные работы, дренаж",
        "districts": ["Аксай", "Батайск", "Александровка"],
        "tariff": "basic",
        "paid_until": "2026-12-31",
        "is_free_this_week": True,
        "is_emergency_24_7": False,
        "verified_status": "ИП • Проверен",
        "trust_badges": ["Своя техника", "Договор и смета", "Без жалоб"],
        "price_from": "от 6 500 ₽/м³",
        "experience": "Опыт 16 лет",
        "phone": "+7 (900) 000-00-05",
        "telegram": "fundament_yug",
        "description": "Бригада фундаментных работ в Аксае и Батайске: ленточные, монолитные и плитные фундаменты под ключ. Своя миксер-машина и экскаватор, работаем по договору со сметой.",
    },
    {
        "id": "m-006",
        "name": "Андрей С. (Окна и балконы)",
        "category": "okna",
        "specialty": "Остекление балконов, установка окон и дверей, откосы",
        "districts": ["Центр", "Александровка"],
        "tariff": "basic",
        "paid_until": "2026-06-01",
        "is_free_this_week": False,
        "is_emergency_24_7": False,
        "verified_status": "Самозанятый • Проверен",
        "trust_badges": ["На сайте с 2026 года", "Без жалоб"],
        "price_from": "от 3 200 ₽/окно",
        "experience": "Опыт 7 лет",
        "phone": "+7 (900) 000-00-06",
        "telegram": "okna_balkon_don",
        "description": "Мастер по окнам и балконам в Центре Ростова-на-Дону: остекление и утепление балконов под ключ, замена ПВХ-окон, монтаж входных дверей, откосы и подоконники.",
    },
    {
        "id": "m-007",
        "name": "Бригада «Мастер-Отделка»",
        "category": "remont",
        "specialty": "Ремонт квартир под ключ, выравнивание стен, натяжные потолки",
        "districts": ["ЗЖМ", "СЖМ"],
        "tariff": "pro",
        "paid_until": "2027-03-15",
        "is_free_this_week": True,
        "is_emergency_24_7": False,
        "verified_status": "Самозанятый • Проверен",
        "trust_badges": ["Фотоотчёты этапов", "На сайте с 2026 года", "Без жалоб"],
        "price_from": "от 4 500 ₽/м²",
        "experience": "Опыт 10 лет",
        "phone": "+7 (900) 000-00-07",
        "telegram": "remont_master_don",
        "description": "Бригада отделочников: ремонты квартир под ключ в ЗЖМ и СЖМ Ростова-на-Дону. Работаем по смете с фотоотчётами по этапам, укладываем ламинат, красим стены, ставим натяжные потолки.",
    },
    {
        "id": "m-008",
        "name": "Бригада «ДворПрофи»",
        "category": "dvor",
        "specialty": "Заборы, отсыпка дворов, малые архитектурные формы",
        "districts": ["Аксай", "Батайск", "Александровка"],
        "tariff": "basic",
        "paid_until": "2027-12-31",
        "is_free_this_week": False,
        "is_emergency_24_7": False,
        "verified_status": "Самозанятый • Проверен",
        "trust_badges": ["Реальные фото проверены", "Без жалоб"],
        "price_from": "от 1 500 ₽/м.п.",
        "experience": "Опыт 8 лет",
        "phone": "+7 (900) 000-00-08",
        "telegram": "dvor_profffi",
        "description": "Благоустройство дворов в Аксае, Батайске и Александровке: заборы из профлиста и евроштакетника, отсыпка щебнем, дорожки, беседки. Работаем быстро, без предоплаты за материалы.",
    },
]


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Инициализация БД и запуск фонового цикла бота MAX
    db.init_db()
    # Диагностика сборки: показываем, какой код реально работает на сервере
    print(f"[ri] BUILD 2026-12-30.8 (msk1 + cabinet + registration)")
    print(f"[ri] AI consultant configured={ai_consultant.is_configured()} "
          f"model={ai_consultant.OPENAI_MODEL} base_url_custom={bool(ai_consultant.OPENAI_BASE_URL)}")
    # Резервное наполнение каталога.
    # На Amvera в архив проекта попадает ТОЛЬКО папка backend/, поэтому masters.json
    # может отсутствовать. Тогда встраиваем начальные 8 карточек прямо в код
    # (данные дублируются из ../masters.json) — это стартовый каталог.
    try:
        import json as _json
        seed = None
        seed_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "masters.json")
        if os.path.exists(seed_path):
            with open(seed_path, "r", encoding="utf-8") as f:
                seed = _json.load(f)
        else:
            seed = _EMBEDDED_MASTERS
        if seed and not db.get_masters(only_approved=True):
            conn = db.get_conn()
            try:
                now = datetime.utcnow().isoformat()
                for m in seed:
                    conn.execute(
                        """INSERT OR IGNORE INTO masters
                           (id, name, city, category, specialty, districts, tariff, paid_until,
                            is_free_this_week, is_emergency_24_7, verified_status, trust_badges,
                            price_from, experience, phone, telegram, description, status, created_at)
                           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                        (
                            m.get("id"), m.get("name"), "Ростов-на-Дону", m.get("category"),
                            m.get("specialty"),
                            _json.dumps(m.get("districts", []), ensure_ascii=False),
                            m.get("tariff", "basic"), m.get("paid_until"),
                            1 if m.get("is_free_this_week") else 0,
                            1 if m.get("is_emergency_24_7") else 0,
                            m.get("verified_status"),
                            _json.dumps(m.get("trust_badges", []), ensure_ascii=False),
                            m.get("price_from"), m.get("experience"), m.get("phone"),
                            m.get("telegram"), m.get("description"), "approved", now,
                        ),
                    )
                conn.commit()
            finally:
                conn.close()
    except Exception as e:
        print(f"[ri] Не удалось выполнить резервный импорт мастеров: {e}")
    bot_task = asyncio.create_task(max_bot.polling_loop())
    yield
    bot_task.cancel()
    try:
        await bot_task
    except asyncio.CancelledError:
        pass


app = FastAPI(title="Ryadom Ispolniteli API", version="1.0.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# Раздача загруженных файлов личного кабинета: /uploads/<file>
app.mount("/uploads", StaticFiles(directory=UPLOAD_DIR), name="uploads")


def client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


@app.get("/api/health")
async def health():
    return {
        "status": "ok",
        "build": "2026-12-30.8",
        "max_bot": "connected" if max_bot.bot_status.get("connected") else "disconnected",
        "max_bot_error": max_bot.bot_status.get("last_error"),
        "masters_in_db": len(db.get_masters(only_approved=True)),
        "ai": ai_consultant.status(),
    }


@app.get("/api/masters")
async def get_masters(city: str = None):
    masters = db.get_masters(city=city, only_approved=True)
    return {"status": "ok", "count": len(masters), "masters": masters}


@app.post("/api/leads")
async def create_lead(
    request: Request,
    name: str = Form(""),
    phone: str = Form(""),
    district: str = Form(""),
    category: str = Form(""),
    description: str = Form(""),
    master_id: str = Form(""),
    master_name: str = Form(""),
    city: str = Form("Ростов-на-Дону"),
    photos: list[UploadFile] = File(default=[]),
    voice: UploadFile = File(default=None),
):
    # --- Rate limit по IP ---
    ip = client_ip(request)
    if db.count_recent_leads_by_ip_marker(ip) >= RATE_LIMIT_MAX:
        return JSONResponse(
            status_code=429,
            content={"status": "error", "message": "Слишком много заявок. Попробуйте позже."},
        )

    # --- Валидация телефона (минимум 10 цифр) ---
    digits = "".join(ch for ch in phone if ch.isdigit())
    if len(digits) < 10:
        return JSONResponse(
            status_code=400,
            content={"status": "error", "message": "Укажите корректный номер телефона."},
        )

    # --- Чтение медиафайлов ---
    photo_bytes = []
    for photo in photos[:MAX_PHOTOS]:
        data = await photo.read()
        if data and len(data) <= MAX_PHOTO_BYTES:
            photo_bytes.append(data)

    voice_bytes = None
    if voice:
        data = await voice.read()
        if data and len(data) <= MAX_VOICE_BYTES:
            voice_bytes = data

    # --- Сохранение заявки в SQLite ---
    lead_id = db.insert_lead(
        city=city,
        district=district,
        category=category,
        description=description,
        client_name=name,
        client_phone=phone,
        master_id=master_id,
    )
    db.register_lead_ip(ip)

    # --- Уведомление в MAX (не блокируем ответ при ошибке бота) ---
    lead_data = {
        "lead_id": lead_id,
        "city": city,
        "district": district,
        "category": category,
        "client_name": name,
        "client_phone": phone,
        "master_name": master_name,
        "description": description,
        "photos_count": len(photo_bytes),
        "has_voice": voice_bytes is not None,
    }
    try:
        await max_bot.notify_club_new_lead(lead_data, photo_files=photo_bytes, voice_file=voice_bytes)
    except Exception as e:
        # Заявка уже сохранена — уведомление можно дослать позже
        max_bot.bot_status["last_error"] = f"notify: {e}"

    return {"status": "ok", "lead_id": lead_id}

# ---------- ИИ-консультант (Шаг 5) ----------

AI_CHAT_RATE_MAX = 40       # не более 40 сообщений ИИ
AI_CHAT_RATE_WINDOW = 600   # за 10 минут с одного IP
_ai_chat_hits = {}


def _ai_rate_ok(ip: str) -> bool:
    now = time.time()
    hits = [t for t in _ai_chat_hits.get(ip, []) if now - t < AI_CHAT_RATE_WINDOW]
    if len(hits) >= AI_CHAT_RATE_MAX:
        _ai_chat_hits[ip] = hits
        return False
    hits.append(now)
    _ai_chat_hits[ip] = hits
    # чистка старых IP, чтобы словарь не рос бесконечно
    if len(_ai_chat_hits) > 5000:
        for key in list(_ai_chat_hits.keys()):
            if not _ai_chat_hits[key]:
                _ai_chat_hits.pop(key, None)
    return True


class AIChatIn(BaseModel):
    session_id: str = ""
    mode: str = "general"
    message: str = Field("", max_length=4000)
    history: List[Any] = Field(default_factory=list)


class AIHandoffIn(BaseModel):
    session_id: str = ""
    client_name: str = ""
    client_phone: str = ""
    summary: str = ""


@app.post("/api/ai/chat")
async def ai_chat(payload: AIChatIn, request: Request):
    ip = client_ip(request)
    if not _ai_rate_ok(ip):
        return JSONResponse(
            status_code=429,
            content={"status": "error", "message": "Слишком много сообщений. Попробуйте через несколько минут."},
        )

    mode = payload.mode if payload.mode in ai_consultant.VALID_MODES else "general"
    masters = db.get_masters(only_approved=True)
    try:
        result = await ai_consultant.chat(
            session_id=payload.session_id,
            mode=mode,
            message=payload.message,
            history=payload.history,
            masters=masters,
        )
    except Exception as e:
        print(f"[ai] /api/ai/chat error: {e}", flush=True)
        result = {
            "reply": ai_consultant.local_fallback(mode, payload.message, []),
            "suggested_masters": [],
            "handoff_available": True,
            "category": None,
            "fallback": True,
        }

    reply = result.get("reply") or ""
    return {
        "reply": reply,
        "suggested_masters": result.get("suggested_masters") or [],
        "handoff_available": True,
        "mode": mode,
        "category": result.get("category"),
        "fallback": bool(result.get("fallback")),
        # для режима «ТЗ»: готовый текст ТЗ для кнопки «Отправить это ТЗ мастерам»
        "tz": reply if mode == "tz" else None,
    }


@app.get("/api/ai/ping")
async def ai_ping(base: str = None):
    """Диагностика связи с OpenAI-совместимым API (ProxyAPI): статус или текст ошибки."""
    import httpx
    base = (base or ai_consultant.OPENAI_BASE_URL or "https://api.openai.com/v1").rstrip("/")
    if not ai_consultant.OPENAI_API_KEY:
        return {"ok": False, "base": base, "error": "OPENAI_API_KEY не задан"}
    try:
        async with httpx.AsyncClient(timeout=15.0) as cl:
            resp = await cl.get(
                base + "/models",
                headers={"Authorization": "Bearer " + ai_consultant.OPENAI_API_KEY},
            )
        return {"ok": resp.status_code < 400, "base": base, "status": resp.status_code,
                "body": resp.text[:300]}
    except Exception as e:
        info = {"ok": False, "base": base, "error": f"{type(e).__name__}: {e}"[:400]}
        # Диагностика DNS/сети: какие адреса отдаёт резолвер и есть ли TCP-коннект
        try:
            import socket
            from urllib.parse import urlparse
            host = urlparse(base).hostname
            addrs = []
            for fam, _, _, _, sa in socket.getaddrinfo(host, 443, proto=socket.IPPROTO_TCP):
                ip = sa[0]
                if ip in [a[0] for a in addrs]:
                    continue
                tcp_ok = False
                try:
                    with socket.create_connection((ip, 443), timeout=6):
                        tcp_ok = True
                except Exception as e2:
                    tcp_ok = f"fail: {type(e2).__name__}"
                addrs.append([ip, fam == socket.AF_INET6, tcp_ok])
            info["dns"] = addrs
        except Exception as e3:
            info["dns_error"] = f"{type(e3).__name__}: {e3}"[:200]
        return info


@app.post("/api/ai/handoff")
async def ai_handoff(payload: AIHandoffIn, request: Request):
    phone = (payload.client_phone or "").strip()
    digits = "".join(ch for ch in phone if ch.isdigit())
    if len(digits) < 10:
        return JSONResponse(
            status_code=400,
            content={"status": "error", "message": "Укажите корректный номер телефона для связи."},
        )

    summary = (payload.summary or "").strip()[:2000]
    description = summary or "Клиент просит связаться с администратором (запрос из ИИ-виджета)."
    description += f"\n\n[ИИ-виджет, session_id: {payload.session_id or '—'}]"

    lead_id = db.insert_lead(
        city="Ростов-на-Дону",
        district="—",
        category="Вызов админа / Юр. вопрос",
        description=description,
        client_name=(payload.client_name or "").strip()[:120],
        client_phone=phone,
        master_id=None,
    )

    try:
        await max_bot.notify_admin_handoff({
            "lead_id": lead_id,
            "client_name": (payload.client_name or "").strip(),
            "client_phone": phone,
            "summary": summary,
            "session_id": payload.session_id or "",
        })
    except Exception as e:
        max_bot.bot_status["last_error"] = f"handoff notify: {e}"

    return {
        "status": "ok",
        "lead_id": lead_id,
        "message": "Заявка передана администратору. Он свяжется с вами в ближайшее время.",
    }


# ---------- Личный кабинет мастера (Шаг 6) ----------

class RequestCodeIn(BaseModel):
    phone: str = ""


class VerifyCodeIn(BaseModel):
    phone: str = ""
    code: str = ""


class CabinetPatchIn(BaseModel):
    name: Optional[str] = None
    city: Optional[str] = None
    specialty: Optional[str] = None
    about: Optional[str] = None
    price_list: Optional[str] = None
    is_available: Optional[bool] = None


class MasterRegisterIn(BaseModel):
    name: str = ""
    phone: str = ""
    city: str = "Ростов-на-Дону"
    category: str = ""
    specialty: str = ""
    price_list: str = ""
    about: str = ""
    consent_152fz: bool = False


def _bearer_token(request: Request) -> str:
    auth = request.headers.get("authorization") or ""
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return ""


def _current_master(request: Request):
    token = _bearer_token(request)
    master_id = db.get_session_master_id(token)
    if not master_id:
        return None
    return db.get_master_by_id(master_id)


def _unauthorized():
    return JSONResponse(status_code=401, content={"ok": False, "message": "Требуется вход в личный кабинет."})


@app.post("/api/cabinet/request-code")
async def cabinet_request_code(payload: RequestCodeIn):
    phone_norm = db.normalize_phone(payload.phone)
    if len(phone_norm) < 12:
        return JSONResponse(status_code=400, content={
            "ok": False, "message": "Укажите корректный номер телефона (например, +7 900 123-45-67)."
        })

    master = db.find_master_by_phone(phone_norm)
    if not master:
        return JSONResponse(status_code=404, content={
            "ok": False,
            "message": "Мастер с таким телефоном не найден. Если вы ещё не в каталоге — "
                       "заполните вкладку «Стать исполнителем (Анкета на сайте)».",
        })

    code = str(secrets.randbelow(9000) + 1000)
    db.save_auth_code(phone_norm, code, minutes=10)

    sent_to_max = False
    chat_id = master.get("max_chat_id")
    if chat_id:
        resp = await max_bot.send_message(
            chat_id,
            f"🔐 Код для входа в личный кабинет мастера: {code}\n"
            "Код действует 10 минут. Введите его на странице: https://дон-строй-инфо.рф/cabinet.html",
        )
        sent_to_max = resp is not None

    return {
        "ok": True,
        "sent_to_max": sent_to_max,
        "hint": f"Если код не пришёл в MAX, откройте бота и отправьте команду /code {phone_norm}",
    }


@app.post("/api/cabinet/verify-code")
async def cabinet_verify_code(payload: VerifyCodeIn):
    phone_norm = db.normalize_phone(payload.phone)
    code_in = "".join(ch for ch in str(payload.code or "") if ch.isdigit())
    valid = db.get_valid_auth_code(phone_norm)
    if not valid or code_in != valid:
        return JSONResponse(status_code=400, content={
            "ok": False, "message": "Неверный или просроченный код. Запросите новый код."
        })

    master = db.find_master_by_phone(phone_norm)
    if not master:
        return JSONResponse(status_code=404, content={
            "ok": False, "message": "Мастер с таким телефоном не найден."
        })

    token = db.create_session(master["id"])
    db.clear_auth_code(phone_norm)
    return {"ok": True, "token": token, "master": db.serialize_master(master)}


@app.get("/api/cabinet/me")
async def cabinet_me(request: Request):
    master = _current_master(request)
    if not master:
        return _unauthorized()
    return {
        "ok": True,
        "master": db.serialize_master(master),
        "leads": db.get_leads_for_master(master["id"]),
    }


@app.patch("/api/cabinet/me")
async def cabinet_patch_me(payload: CabinetPatchIn, request: Request):
    master = _current_master(request)
    if not master:
        return _unauthorized()

    fields = {}
    if payload.name is not None:
        fields["name"] = payload.name.strip()[:120]
    if payload.city is not None:
        fields["city"] = payload.city.strip()[:120] or "Ростов-на-Дону"
    if payload.specialty is not None:
        fields["specialty"] = payload.specialty.strip()[:400]
    if payload.about is not None:
        about = payload.about.strip()[:2000]
        fields["about"] = about
        fields["description"] = about  # карточка на masters.html показывает description
    if payload.price_list is not None:
        fields["price_list"] = payload.price_list.strip()[:4000]
    if payload.is_available is not None:
        fields["is_available"] = 1 if payload.is_available else 0
        # Синхронизируем с фильтром «Свободен на этой неделе» на masters.html
        fields["is_free_this_week"] = 1 if payload.is_available else 0

    updated = db.update_master_fields(master["id"], fields)
    return {"ok": True, "master": db.serialize_master(updated)}


def _save_upload(file_bytes: bytes, original_name: str, allowed_ext: set, default_ext: str) -> Optional[str]:
    """Сохраняет файл в UPLOAD_DIR под случайным именем. Возвращает относительный URL."""
    ext = os.path.splitext(original_name or "")[1].lower()
    if ext not in allowed_ext:
        ext = default_ext
    filename = f"{uuid.uuid4().hex}{ext}"
    try:
        with open(os.path.join(UPLOAD_DIR, filename), "wb") as f:
            f.write(file_bytes)
        return "/uploads/" + filename
    except Exception as e:
        print(f"[uploads] save failed: {e}", flush=True)
        return None


@app.post("/api/cabinet/upload-media")
async def cabinet_upload_media(
    request: Request,
    photos: list[UploadFile] = File(default=[]),
    video: UploadFile = File(default=None),
):
    master = _current_master(request)
    if not master:
        return _unauthorized()

    existing_photos = []
    try:
        existing_photos = json.loads(master.get("portfolio_photos") or "[]")
    except Exception:
        existing_photos = []
    if not isinstance(existing_photos, list):
        existing_photos = []

    uploaded_photos = []
    for photo in photos:
        if len(existing_photos) + len(uploaded_photos) >= MAX_PORTFOLIO_PHOTOS:
            break
        data = await photo.read()
        if not data or len(data) > MAX_UPLOAD_PHOTO_BYTES:
            continue
        url = _save_upload(data, photo.filename or "", ALLOWED_IMAGE_EXT, ".jpg")
        if url:
            uploaded_photos.append(url)

    video_url = None
    if video is not None:
        data = await video.read()
        if data and len(data) <= MAX_UPLOAD_VIDEO_BYTES:
            video_url = _save_upload(data, video.filename or "", ALLOWED_VIDEO_EXT, ".mp4")

    fields = {}
    if uploaded_photos:
        fields["portfolio_photos"] = json.dumps(existing_photos + uploaded_photos, ensure_ascii=False)
    if video_url:
        fields["video_url"] = video_url

    updated = db.update_master_fields(master["id"], fields) if fields else master
    return {
        "ok": True,
        "uploaded_photos": uploaded_photos,
        "video_url": video_url,
        "master": db.serialize_master(updated),
    }


@app.post("/api/masters/register")
async def masters_register(payload: MasterRegisterIn):
    name = (payload.name or "").strip()
    phone_norm = db.normalize_phone(payload.phone)
    if len(name) < 2:
        return JSONResponse(status_code=400, content={"ok": False, "message": "Укажите имя или название бригады."})
    if len(phone_norm) < 12:
        return JSONResponse(status_code=400, content={"ok": False, "message": "Укажите корректный номер телефона."})
    if not payload.consent_152fz:
        return JSONResponse(status_code=400, content={
            "ok": False,
            "message": "Без согласия на обработку персональных данных (152-ФЗ) анкета не может быть принята.",
        })

    if db.find_master_by_phone(phone_norm):
        return JSONResponse(status_code=400, content={
            "ok": False,
            "message": "Мастер с таким телефоном уже есть в каталоге. Войдите на вкладке «Вход для мастеров».",
        })

    draft = {
        "name": name[:120],
        "phone": phone_norm,
        "city": (payload.city or "Ростов-на-Дону").strip()[:120],
        "category": (payload.category or "").strip()[:60],
        "specialty": (payload.specialty or "").strip()[:400],
        "price_list": (payload.price_list or "").strip()[:4000],
        "description": (payload.about or "").strip()[:2000],
        "about": (payload.about or "").strip()[:2000],
        "districts": ["Весь регион / Все районы"],
        "trust_badges": ["На проверке администратора"],
        "portfolio_photos": [],
    }
    master_id = db.insert_master_from_registration(draft)

    # Мгновенно отправляем карточку анкеты администратору в MAX
    admin_chat_id = db.get_setting("admin_max_chat_id")
    if admin_chat_id:
        try:
            await max_bot.send_message(admin_chat_id, "🌐 Новая анкета мастера с сайта (cabinet.html)")
            await max_bot.send_admin_moderation_card(admin_chat_id, master_id, draft)
        except Exception as e:
            max_bot.bot_status["last_error"] = f"register notify: {e}"

    return {
        "ok": True,
        "master_id": master_id,
        "message": "Анкета отправлена на проверку администратору. Обычно проверка занимает 10–30 минут.",
    }


# ==================== ВРЕМЕННЫЙ ЭНДПОИНТ ВЫГРУЗКИ (миграция Amvera → YC) ====================
# ЗАЩИЩЁН токеном MIGRATION_TOKEN (env). УДАЛИТЬ ПОСЛЕ ВЫГРУЗКИ ДАННЫХ.
# GET /api/_mig/dump?token=...  — zip со всем /data (ryadom.db, uploads/, WAL)
# GET /api/_mig/secrets?token=... — значения секретов окружения для переноса

import base64 as _mig_b64
import io as _mig_io
import zipfile as _mig_zip

_MIG_TOKEN = os.environ.get("MIGRATION_TOKEN", "")


def _mig_check(request: Request) -> bool:
    return bool(_MIG_TOKEN) and request.headers.get("x-migration-token") == _MIG_TOKEN


@app.get("/api/_mig/dump")
async def mig_dump(request: Request):
    from fastapi.responses import Response
    if not _mig_check(request):
        return JSONResponse(status_code=403, content={"ok": False})
    buf = _mig_io.BytesIO()
    with _mig_zip.ZipFile(buf, "w", _mig_zip.ZIP_DEFLATED) as zf:
        for root, _dirs, files in os.walk(UPLOAD_DIR):
            for f in files:
                p = os.path.join(root, f)
                zf.write(p, os.path.relpath(p, UPLOAD_DIR))
        # сама база (включая WAL/SHM, если есть)
        for name in os.listdir(os.path.dirname(db.DB_PATH)):
            if name.startswith("ryadom.db"):
                p = os.path.join(os.path.dirname(db.DB_PATH), name)
                zf.write(p, name)
    return Response(
        content=buf.getvalue(),
        media_type="application/zip",
        headers={"Content-Disposition": 'attachment; filename="ri-migration.zip"'},
    )


@app.get("/api/_mig/secrets")
async def mig_secrets(request: Request):
    if not _mig_check(request):
        return JSONResponse(status_code=403, content={"ok": False})
    keys = ["MAX_BOT_TOKEN", "OPENAI_API_KEY", "OPENAI_BASE_URL", "OPENAI_MODEL", "MAX_API_BASE"]
    return {"ok": True, "secrets": {k: os.environ.get(k, "") for k in keys}}
# ==================== КОНЕЦ ВРЕМЕННОГО ЭНДПОИНТА ====================
