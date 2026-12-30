# -*- coding: utf-8 -*-
"""database.py — SQLite для сервиса «Рядом Исполнители».
На Amvera база лежит в постоянном хранилище /data/ryadom.db,
локально (без /data) автоматически используется ./ryadom.db.
"""
import json
import os
import secrets
import sqlite3
from datetime import datetime, timedelta

DB_PATH = "/data/ryadom.db" if os.path.isdir("/data") or os.path.exists("/data") else os.path.join(os.path.dirname(__file__), "ryadom.db")

# Путь к начальному masters.json (рядом с backend/ в репозитории)
SEED_JSON = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "masters.json")


def get_conn():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def _migrate_add_columns(conn, table, columns):
    """Безопасно добавляет колонки: только отсутствующие, без изменения данных."""
    existing = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}
    for col, coltype in columns.items():
        if col not in existing:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {coltype}")
    conn.commit()


def init_db():
    """Создаёт таблицы и импортирует начальных мастеров из ../masters.json, если таблица пуста."""
    # Перенос данных из старого региона Amvera (mia0 → msk1):
    # если рабочей БД ещё нет, но рядом с кодом лежит seed-копия ryadom_seed.db —
    # копируем её (настройки админа/клуба, заявки, мастера сохраняются).
    try:
        seed_db = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ryadom_seed.db")
        if os.path.abspath(DB_PATH) != os.path.abspath(seed_db) and not os.path.exists(DB_PATH) and os.path.exists(seed_db):
            import shutil
            os.makedirs(os.path.dirname(DB_PATH) or ".", exist_ok=True)
            shutil.copyfile(seed_db, DB_PATH)
            print(f"[db] seed DB скопирована: {seed_db} → {DB_PATH}", flush=True)
    except Exception as e:
        print(f"[db] seed DB copy failed: {e}", flush=True)
    conn = get_conn()
    try:
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value TEXT
        );
        CREATE TABLE IF NOT EXISTS masters (
            id TEXT PRIMARY KEY,
            name TEXT,
            city TEXT DEFAULT 'Ростов-на-Дону',
            category TEXT,
            specialty TEXT,
            districts TEXT,
            tariff TEXT DEFAULT 'basic',
            paid_until TEXT,
            is_free_this_week INTEGER DEFAULT 1,
            is_emergency_24_7 INTEGER DEFAULT 0,
            verified_status TEXT,
            trust_badges TEXT,
            price_from TEXT,
            experience TEXT,
            phone TEXT,
            max_user_id TEXT,
            telegram TEXT,
            description TEXT,
            status TEXT DEFAULT 'approved',
            created_at TEXT,
            price_list TEXT,
            portfolio_photos TEXT,
            max_chat_id TEXT
        );
        CREATE TABLE IF NOT EXISTS leads (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            city TEXT,
            district TEXT,
            category TEXT,
            description TEXT,
            client_name TEXT,
            client_phone TEXT,
            master_id TEXT,
            status TEXT DEFAULT 'new',
            created_at TEXT,
            assigned_master_id TEXT,
            assigned_master_name TEXT,
            assigned_master_phone TEXT,
            club_message_id TEXT
        );
        CREATE TABLE IF NOT EXISTS bot_states (
            user_id TEXT PRIMARY KEY,
            step TEXT,
            draft_json TEXT
        );
        CREATE TABLE IF NOT EXISTS auth_codes (
            phone TEXT PRIMARY KEY,
            code TEXT,
            expires_at TEXT
        );
        CREATE TABLE IF NOT EXISTS master_sessions (
            token TEXT PRIMARY KEY,
            master_id TEXT,
            expires_at TEXT
        );
        """)
        conn.commit()

        # Безопасная миграция существующих баз: добавляем колонки,
        # которых ещё нет (не трогаем данные settings / существующие записи)
        _migrate_add_columns(conn, "masters", {
            "price_list": "TEXT",
            "portfolio_photos": "TEXT",
            "max_chat_id": "TEXT",
            "max_user_id": "TEXT",
            "is_available": "INTEGER DEFAULT 1",
            "video_url": "TEXT",
            "about": "TEXT",
        })
        _migrate_add_columns(conn, "leads", {
            "assigned_master_id": "TEXT",
            "assigned_master_name": "TEXT",
            "assigned_master_phone": "TEXT",
            "club_message_id": "TEXT",
        })

        # Импорт начальных мастеров, если таблица пуста
        count = conn.execute("SELECT COUNT(*) FROM masters").fetchone()[0]
        if count == 0 and os.path.exists(SEED_JSON):
            with open(SEED_JSON, "r", encoding="utf-8") as f:
                seed = json.load(f)
            now = datetime.utcnow().isoformat()
            for m in seed:
                conn.execute(
                    """INSERT OR IGNORE INTO masters
                       (id, name, city, category, specialty, districts, tariff, paid_until,
                        is_free_this_week, is_emergency_24_7, verified_status, trust_badges,
                        price_from, experience, phone, telegram, description, status, created_at)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        m.get("id"),
                        m.get("name"),
                        "Ростов-на-Дону",
                        m.get("category"),
                        m.get("specialty"),
                        json.dumps(m.get("districts", []), ensure_ascii=False),
                        m.get("tariff", "basic"),
                        m.get("paid_until"),
                        1 if m.get("is_free_this_week") else 0,
                        1 if m.get("is_emergency_24_7") else 0,
                        m.get("verified_status"),
                        json.dumps(m.get("trust_badges", []), ensure_ascii=False),
                        m.get("price_from"),
                        m.get("experience"),
                        m.get("phone"),
                        m.get("telegram"),
                        m.get("description"),
                        "approved",
                        now,
                    ),
                )
            conn.commit()
    finally:
        conn.close()


# ---------- settings ----------

def get_setting(key, default=None):
    conn = get_conn()
    try:
        row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else default
    finally:
        conn.close()


def set_setting(key, value):
    conn = get_conn()
    try:
        conn.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, str(value)),
        )
        conn.commit()
    finally:
        conn.close()


# ---------- masters ----------

def get_masters(city=None, only_approved=True):
    conn = get_conn()
    try:
        query = "SELECT * FROM masters"
        conditions = []
        params = []
        if only_approved:
            conditions.append("status = 'approved'")
        if city:
            conditions.append("city = ?")
            params.append(city)
        if conditions:
            query += " WHERE " + " AND ".join(conditions)
        rows = conn.execute(query, params).fetchall()
        return [serialize_master(dict(r)) for r in rows]
    finally:
        conn.close()


def serialize_master(m):
    """Приводит запись SQLite к формату, ожидаемому фронтендом."""
    return {
        "id": m.get("id"),
        "name": m.get("name"),
        "city": m.get("city"),
        "category": m.get("category"),
        "specialty": m.get("specialty"),
        "districts": json.loads(m.get("districts") or "[]"),
        "tariff": m.get("tariff"),
        "paid_until": m.get("paid_until"),
        "is_free_this_week": bool(m.get("is_free_this_week")),
        "is_emergency_24_7": bool(m.get("is_emergency_24_7")),
        "verified_status": m.get("verified_status"),
        "trust_badges": json.loads(m.get("trust_badges") or "[]"),
        "price_from": m.get("price_from"),
        "experience": m.get("experience"),
        "phone": m.get("phone"),
        "telegram": m.get("telegram"),
        "description": m.get("description"),
        "about": m.get("about") or m.get("description"),
        "price_list": m.get("price_list"),
        "portfolio_photos": json.loads(m.get("portfolio_photos") or "[]"),
        "video_url": m.get("video_url"),
        # 1 — «🟢 Свободен на этой неделе», 0 — «🔴 Занят»
        "is_available": bool(m.get("is_available", 1)) if m.get("is_available") is not None else True,
        "status": m.get("status"),
    }


def get_master_by_id(master_id):
    conn = get_conn()
    try:
        row = conn.execute("SELECT * FROM masters WHERE id = ?", (master_id,)).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def insert_master_from_registration(draft):
    """Сохраняет анкету зарегистрированного мастера со статусом pending. Возвращает id."""
    master_id = "m-" + datetime.utcnow().strftime("%Y%m%d%H%M%S")
    conn = get_conn()
    try:
        conn.execute(
            """INSERT INTO masters
               (id, name, city, category, specialty, districts, tariff, paid_until,
                is_free_this_week, is_emergency_24_7, verified_status, trust_badges,
                price_from, experience, phone, telegram, description, status, created_at,
                price_list, portfolio_photos, max_chat_id, max_user_id, about)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                master_id,
                draft.get("name"),
                draft.get("city") or "Ростов-на-Дону",
                draft.get("category"),
                draft.get("specialty"),
                json.dumps(draft.get("districts", []), ensure_ascii=False),
                "basic", None,
                1, 0,
                "На проверке",
                json.dumps(draft.get("trust_badges", []), ensure_ascii=False),
                draft.get("price_from"), draft.get("experience"),
                draft.get("phone"), draft.get("telegram"),
                draft.get("description"), "pending",
                datetime.utcnow().isoformat(),
                draft.get("price_list"),
                json.dumps(draft.get("portfolio_photos", []), ensure_ascii=False),
                draft.get("max_chat_id"),
                draft.get("max_user_id"),
                draft.get("about") or draft.get("description"),
            ),
        )
        conn.commit()
        return master_id
    finally:
        conn.close()


def set_master_status(master_id, status):
    conn = get_conn()
    try:
        conn.execute("UPDATE masters SET status = ? WHERE id = ?", (status, master_id))
        conn.commit()
    finally:
        conn.close()


# ---------- bot_states (пошаговая регистрация мастеров) ----------

def get_bot_state(user_id):
    conn = get_conn()
    try:
        row = conn.execute(
            "SELECT step, draft_json FROM bot_states WHERE user_id = ?", (str(user_id),)
        ).fetchone()
        if not row:
            return None
        return {"step": row["step"], "draft": json.loads(row["draft_json"] or "{}")}
    finally:
        conn.close()


def set_bot_state(user_id, step, draft):
    conn = get_conn()
    try:
        conn.execute(
            "INSERT INTO bot_states (user_id, step, draft_json) VALUES (?,?,?) "
            "ON CONFLICT(user_id) DO UPDATE SET step = excluded.step, draft_json = excluded.draft_json",
            (str(user_id), step, json.dumps(draft, ensure_ascii=False)),
        )
        conn.commit()
    finally:
        conn.close()


def update_bot_step(user_id, step, draft=None):
    """Гарантированно меняет ТОЛЬКО шаг анкеты в bot_states с немедленным commit.
    Используется на шаге выбора города (step == 'city'), чтобы анкета не зацикливалась."""
    conn = get_conn()
    try:
        conn.execute(
            "UPDATE bot_states SET step = ? WHERE user_id = ?", (str(step), str(user_id))
        )
        if draft is not None:
            conn.execute(
                "UPDATE bot_states SET draft_json = ? WHERE user_id = ?",
                (json.dumps(draft, ensure_ascii=False), str(user_id)),
            )
        conn.commit()
        # Контрольное чтение: шаг реально записан в БД
        row = conn.execute(
            "SELECT step FROM bot_states WHERE user_id = ?", (str(user_id),)
        ).fetchone()
        return row["step"] if row else None
    finally:
        conn.close()


def clear_bot_state(user_id):
    conn = get_conn()
    try:
        conn.execute("DELETE FROM bot_states WHERE user_id = ?", (str(user_id),))
        conn.commit()
    finally:
        conn.close()


# ---------- назначение заявки мастеру (закрытый клуб) ----------

def get_lead(lead_id):
    conn = get_conn()
    try:
        row = conn.execute("SELECT * FROM leads WHERE id = ?", (lead_id,)).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def assign_lead(lead_id, master_id, master_name, master_phone):
    conn = get_conn()
    try:
        conn.execute(
            """UPDATE leads SET assigned_master_id = ?, assigned_master_name = ?,
               assigned_master_phone = ?, status = 'in_progress' WHERE id = ?""",
            (str(master_id), master_name, master_phone, lead_id),
        )
        conn.commit()
    finally:
        conn.close()


def unassign_lead(lead_id):
    conn = get_conn()
    try:
        conn.execute(
            """UPDATE leads SET assigned_master_id = NULL, assigned_master_name = NULL,
               assigned_master_phone = NULL, status = 'new' WHERE id = ?""",
            (lead_id,),
        )
        conn.commit()
    finally:
        conn.close()


def set_lead_club_message(lead_id, message_id):
    conn = get_conn()
    try:
        conn.execute(
            "UPDATE leads SET club_message_id = ? WHERE id = ?",
            (str(message_id), lead_id),
        )
        conn.commit()
    finally:
        conn.close()


# ---------- leads ----------

def insert_lead(city, district, category, description, client_name, client_phone, master_id):
    conn = get_conn()
    try:
        cur = conn.execute(
            """INSERT INTO leads (city, district, category, description, client_name,
                                  client_phone, master_id, status, created_at)
               VALUES (?,?,?,?,?,?,?,'new',?)""",
            (city, district, category, description, client_name, client_phone,
             master_id or None, datetime.utcnow().isoformat()),
        )
        conn.commit()
        return cur.lastrowid
    finally:
        conn.close()


def count_recent_leads_by_ip_marker(ip_marker):
    """Счётчик заявок с IP за последние 10 минут (хранится в settings как JSON-карта)."""
    data = get_setting("rate_limit_map", "{}")
    import time
    now = time.time()
    try:
        mapping = json.loads(data)
    except (ValueError, TypeError):
        mapping = {}
    # чистка старых записей
    mapping = {k: [t for t in v if now - t < 600] for k, v in mapping.items()}
    mapping = {k: v for k, v in mapping.items() if v}
    set_setting("rate_limit_map", json.dumps(mapping))
    return len(mapping.get(ip_marker, []))


def register_lead_ip(ip_marker):
    import time
    data = get_setting("rate_limit_map", "{}")
    try:
        mapping = json.loads(data)
    except (ValueError, TypeError):
        mapping = {}
    now = time.time()
    mapping.setdefault(ip_marker, []).append(now)
    set_setting("rate_limit_map", json.dumps(mapping))


# ---------- Личный кабинет мастера: телефоны, коды, сессии ----------

def normalize_phone(phone):
    """Приводит телефон к формату +7XXXXXXXXXX (только цифры)."""
    digits = "".join(ch for ch in str(phone or "") if ch.isdigit())
    if len(digits) == 11 and digits.startswith("8"):
        digits = "7" + digits[1:]
    if len(digits) == 10:
        digits = "7" + digits
    return ("+" + digits) if digits else ""


def find_master_by_phone(phone):
    """Ищет мастера по номеру телефона (сравнение по цифрам)."""
    norm = normalize_phone(phone)
    if not norm:
        return None
    conn = get_conn()
    try:
        rows = conn.execute("SELECT * FROM masters").fetchall()
        for r in rows:
            if normalize_phone(r["phone"]) == norm:
                return dict(r)
        return None
    finally:
        conn.close()


def save_auth_code(phone, code, minutes=10):
    """Сохраняет 4-значный код входа (действует minutes минут)."""
    norm = normalize_phone(phone)
    expires_at = (datetime.utcnow() + timedelta(minutes=minutes)).isoformat()
    conn = get_conn()
    try:
        conn.execute(
            "INSERT INTO auth_codes (phone, code, expires_at) VALUES (?,?,?) "
            "ON CONFLICT(phone) DO UPDATE SET code = excluded.code, expires_at = excluded.expires_at",
            (norm, str(code), expires_at),
        )
        conn.commit()
    finally:
        conn.close()
    return expires_at


def get_valid_auth_code(phone):
    """Возвращает актуальный код (если не истёк) или None."""
    norm = normalize_phone(phone)
    conn = get_conn()
    try:
        row = conn.execute(
            "SELECT code, expires_at FROM auth_codes WHERE phone = ?", (norm,)
        ).fetchone()
        if not row:
            return None
        try:
            exp = datetime.fromisoformat(row["expires_at"])
        except (ValueError, TypeError):
            return None
        if exp <= datetime.utcnow():
            return None
        return row["code"]
    finally:
        conn.close()


def clear_auth_code(phone):
    norm = normalize_phone(phone)
    conn = get_conn()
    try:
        conn.execute("DELETE FROM auth_codes WHERE phone = ?", (norm,))
        conn.commit()
    finally:
        conn.close()


def create_session(master_id, days=30):
    """Создаёт токен сессии мастера в master_sessions."""
    token = secrets.token_urlsafe(32)
    expires_at = (datetime.utcnow() + timedelta(days=days)).isoformat()
    conn = get_conn()
    try:
        conn.execute(
            "INSERT INTO master_sessions (token, master_id, expires_at) VALUES (?,?,?)",
            (token, str(master_id), expires_at),
        )
        conn.commit()
    finally:
        conn.close()
    return token


def get_session_master_id(token):
    """Возвращает master_id по токену (если сессия не истекла)."""
    if not token:
        return None
    conn = get_conn()
    try:
        row = conn.execute(
            "SELECT master_id, expires_at FROM master_sessions WHERE token = ?", (token,)
        ).fetchone()
        if not row:
            return None
        try:
            exp = datetime.fromisoformat(row["expires_at"])
        except (ValueError, TypeError):
            return None
        if exp <= datetime.utcnow():
            return None
        return row["master_id"]
    finally:
        conn.close()


def delete_session(token):
    if not token:
        return
    conn = get_conn()
    try:
        conn.execute("DELETE FROM master_sessions WHERE token = ?", (token,))
        conn.commit()
    finally:
        conn.close()


def update_master_fields(master_id, fields):
    """Обновляет разрешённые поля мастера. Возвращает обновлённую запись."""
    allowed = {"name", "city", "specialty", "about", "description", "price_list",
               "is_available", "is_free_this_week", "video_url", "portfolio_photos"}
    sets = []
    params = []
    for key, value in fields.items():
        if key not in allowed:
            continue
        sets.append(f"{key} = ?")
        params.append(value)
    if not sets:
        return get_master_by_id(master_id)
    params.append(str(master_id))
    conn = get_conn()
    try:
        conn.execute(f"UPDATE masters SET {', '.join(sets)} WHERE id = ?", params)
        conn.commit()
    finally:
        conn.close()
    return get_master_by_id(master_id)


def bind_max_to_master(master_id, chat_id, user_id=None):
    """Привязывает max_chat_id (и max_user_id) к карточке мастера."""
    conn = get_conn()
    try:
        conn.execute(
            "UPDATE masters SET max_chat_id = ?, max_user_id = COALESCE(?, max_user_id) WHERE id = ?",
            (str(chat_id) if chat_id else None, str(user_id) if user_id else None, str(master_id)),
        )
        conn.commit()
    finally:
        conn.close()


def get_leads_for_master(master_id):
    """Заявки, которые мастер забрал в клубе (assigned_master_id)."""
    conn = get_conn()
    try:
        rows = conn.execute(
            "SELECT id, city, district, category, description, client_name, client_phone, "
            "status, created_at, assigned_master_id FROM leads "
            "WHERE assigned_master_id = ? ORDER BY id DESC",
            (str(master_id),),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()