import aiosqlite
import os
import secrets
from datetime import datetime, timezone, timedelta
import config

DB_PATH = config.DB_PATH
TASHKENT_TZ = timezone(timedelta(hours=5))


def today_tashkent() -> str:
    return datetime.now(TASHKENT_TZ).strftime("%Y-%m-%d")

async def init_db():
    async with aiosqlite.connect(DB_PATH) as db:
        # Foydalanuvchilar jadvali
        await db.execute("""
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                username TEXT,
                full_name TEXT,
                phone_number TEXT,
                credits INTEGER DEFAULT 3,
                referred_by INTEGER,
                total_restored INTEGER DEFAULT 0,
                is_admin INTEGER DEFAULT 0,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)

        # Ustunlarni tekshirish va avtomatik qo'shish (Auto-migration)
        async with db.execute("PRAGMA table_info(users)") as cursor:
            columns = [row[1] for row in await cursor.fetchall()]
            if "phone_number" not in columns:
                await db.execute("ALTER TABLE users ADD COLUMN phone_number TEXT")
            if "is_admin" not in columns:
                await db.execute("ALTER TABLE users ADD COLUMN is_admin INTEGER DEFAULT 0")
            if "credits" not in columns:
                await db.execute("ALTER TABLE users ADD COLUMN credits INTEGER DEFAULT 3")
            if "referred_by" not in columns:
                await db.execute("ALTER TABLE users ADD COLUMN referred_by INTEGER")
            if "total_restored" not in columns:
                await db.execute("ALTER TABLE users ADD COLUMN total_restored INTEGER DEFAULT 0")
        
        # To'lovlar va cheklar jadvali
        await db.execute("""
            CREATE TABLE IF NOT EXISTS payments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER,
                package_name TEXT,
                amount INTEGER,
                credits INTEGER,
                receipt_file_id TEXT,
                status TEXT DEFAULT 'pending',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)

        # Sozlamalar jadvali (Karta raqami va h.k.)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT
            )
        """)
        
        # Standart karta raqami (agar yo'q bo'lsa)
        await db.execute("""
            INSERT OR IGNORE INTO settings (key, value) VALUES 
            ('card_number', '8600 0000 0000 0000'),
            ('card_holder', 'XOTIRA AI ADMIN')
        """)

        # --- YANGI JADVALLAR (Tekin Foto Studiya v2) ---
        await db.execute("""
            CREATE TABLE IF NOT EXISTS usage_daily (
                user_id INTEGER,
                date_uz TEXT,
                invite_used INTEGER DEFAULT 0,
                photo_3x4_used INTEGER DEFAULT 0,
                bonus_invite INTEGER DEFAULT 0,
                bonus_3x4 INTEGER DEFAULT 0,
                PRIMARY KEY (user_id, date_uz)
            )
        """)

        await db.execute("""
            CREATE TABLE IF NOT EXISTS invitations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER,
                template_id TEXT,
                payload_json TEXT,
                size_type TEXT,
                edit_count INTEGER DEFAULT 0,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)

        await db.execute("""
            CREATE TABLE IF NOT EXISTS referrals_v2 (
                user_id INTEGER PRIMARY KEY,
                ref_code TEXT UNIQUE,
                referred_by_user_id INTEGER,
                first_result_done INTEGER DEFAULT 0,
                rewarded INTEGER DEFAULT 0,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)

        await db.execute("""
            CREATE TABLE IF NOT EXISTS referral_daily_rewards (
                user_id INTEGER,
                date_uz TEXT,
                rewards_count INTEGER DEFAULT 0,
                PRIMARY KEY (user_id, date_uz)
            )
        """)

        await db.execute("""
            CREATE TABLE IF NOT EXISTS invite_drafts (
                user_id INTEGER PRIMARY KEY,
                payload_json TEXT,
                updated_at INTEGER
            )
        """)

        await db.execute("""
            CREATE TABLE IF NOT EXISTS user_consents (
                user_id INTEGER PRIMARY KEY,
                consent_type TEXT,
                accepted_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)

        await db.execute("""
            CREATE TABLE IF NOT EXISTS stars_payments (
                charge_id TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL,
                stars_amount INTEGER NOT NULL,
                credits_added INTEGER NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)

        await db.commit()

async def get_or_create_user(user_id: int, username: str = None, full_name: str = None, referrer_id: int = None):
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            "SELECT user_id, credits, total_restored, referred_by, phone_number, is_admin FROM users WHERE user_id = ?",
            (user_id,)
        ) as cursor:
            row = await cursor.fetchone()
            if row:
                # Username yoki ismni yangilab qo'yish
                if username or full_name:
                    await db.execute(
                        "UPDATE users SET username = COALESCE(?, username), full_name = COALESCE(?, full_name) WHERE user_id = ?",
                        (username, full_name, user_id)
                    )
                    await db.commit()
                return {
                    "user_id": row[0],
                    "credits": row[1],
                    "total_restored": row[2],
                    "referred_by": row[3],
                    "phone_number": row[4],
                    "is_admin": bool(row[5]),
                    "is_new": False
                }
            
            initial_credits = 3
            ref_id = None
            if referrer_id and referrer_id != user_id:
                async with db.execute("SELECT user_id FROM users WHERE user_id = ?", (referrer_id,)) as ref_cur:
                    if await ref_cur.fetchone():
                        ref_id = referrer_id
                        await db.execute("UPDATE users SET credits = credits + 2 WHERE user_id = ?", (referrer_id,))
            
            await db.execute(
                "INSERT INTO users (user_id, username, full_name, credits, referred_by) VALUES (?, ?, ?, ?, ?)",
                (user_id, username, full_name, initial_credits, ref_id)
            )
            await db.commit()
            
            return {
                "user_id": user_id,
                "credits": initial_credits,
                "total_restored": 0,
                "referred_by": ref_id,
                "phone_number": None,
                "is_admin": False,
                "is_new": True
            }

async def update_user_phone(user_id: int, phone: str, username: str = None, full_name: str = None):
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute("SELECT user_id FROM users WHERE user_id = ?", (user_id,)) as cur:
            exists = await cur.fetchone()
        if exists:
            await db.execute("UPDATE users SET phone_number = ? WHERE user_id = ?", (phone, user_id))
        else:
            await db.execute(
                "INSERT INTO users (user_id, username, full_name, phone_number, credits) VALUES (?, ?, ?, ?, 3)",
                (user_id, username, full_name, phone)
            )
        await db.commit()

async def get_user(user_id: int):
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            "SELECT user_id, credits, total_restored, referred_by, phone_number, is_admin FROM users WHERE user_id = ?",
            (user_id,)
        ) as cursor:
            row = await cursor.fetchone()
            if row:
                return {
                    "user_id": row[0],
                    "credits": row[1],
                    "total_restored": row[2],
                    "referred_by": row[3],
                    "phone_number": row[4],
                    "is_admin": bool(row[5])
                }
            return None

async def use_credit(user_id: int) -> bool:
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute("SELECT credits FROM users WHERE user_id = ?", (user_id,)) as cursor:
            row = await cursor.fetchone()
            if not row or row[0] <= 0:
                return False
            
        await db.execute("UPDATE users SET credits = credits - 1, total_restored = total_restored + 1 WHERE user_id = ?", (user_id,))
        await db.commit()
        return True

async def add_credits(user_id: int, amount: int):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("UPDATE users SET credits = credits + ? WHERE user_id = ?", (amount, user_id))
        await db.commit()

async def get_referral_count(user_id: int) -> int:
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute("SELECT COUNT(*) FROM users WHERE referred_by = ?", (user_id,)) as cursor:
            row = await cursor.fetchone()
            return row[0] if row else 0

# TO'LOVLAR BO'LIMI
async def create_payment(user_id: int, package_name: str, amount: int, credits: int, receipt_file_id: str) -> int:
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute(
            "INSERT INTO payments (user_id, package_name, amount, credits, receipt_file_id) VALUES (?, ?, ?, ?, ?)",
            (user_id, package_name, amount, credits, receipt_file_id)
        )
        payment_id = cursor.lastrowid
        await db.commit()
        return payment_id

async def get_payment(payment_id: int):
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            "SELECT id, user_id, package_name, amount, credits, receipt_file_id, status FROM payments WHERE id = ?",
            (payment_id,)
        ) as cursor:
            row = await cursor.fetchone()
            if row:
                return {
                    "id": row[0],
                    "user_id": row[1],
                    "package_name": row[2],
                    "amount": row[3],
                    "credits": row[4],
                    "receipt_file_id": row[5],
                    "status": row[6]
                }
            return None

async def update_payment_status(payment_id: int, status: str):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("UPDATE payments SET status = ? WHERE id = ?", (status, payment_id))
        await db.commit()

# SOZLAMALAR
async def get_setting(key: str, default: str = "") -> str:
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute("SELECT value FROM settings WHERE key = ?", (key,)) as cursor:
            row = await cursor.fetchone()
            return row[0] if row else default

async def set_setting(key: str, value: str):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (key, value))
        await db.commit()

async def set_user_admin(user_id: int, is_admin: bool = True):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("UPDATE users SET is_admin = ? WHERE user_id = ?", (1 if is_admin else 0, user_id))
        await db.commit()

async def get_all_user_ids():
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute("SELECT user_id FROM users") as cursor:
            rows = await cursor.fetchall()
            return [r[0] for r in rows]

async def get_stats():
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute("SELECT COUNT(*), SUM(total_restored) FROM users") as cursor:
            user_row = await cursor.fetchone()
            
        async with db.execute("SELECT COUNT(*), SUM(amount) FROM payments WHERE status = 'approved'") as cursor:
            pay_row = await cursor.fetchone()
            
        async with db.execute("SELECT COUNT(*) FROM users WHERE phone_number IS NOT NULL") as cursor:
            phone_row = await cursor.fetchone()

        return {
            "total_users": user_row[0] if user_row else 0,
            "total_restored": user_row[1] if user_row and user_row[1] else 0,
            "total_verified_phones": phone_row[0] if phone_row else 0,
            "approved_payments_count": pay_row[0] if pay_row else 0,
            "total_income": pay_row[1] if pay_row and pay_row[1] else 0
        }


# --- TEKIN FOTO STUDIYA V2: KUNLIK LIMITLAR VA REFERRAL ---
async def get_daily_limits(user_id: int) -> dict:
    date_uz = today_tashkent()
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "INSERT OR IGNORE INTO usage_daily (user_id, date_uz) VALUES (?, ?)",
            (user_id, date_uz),
        )
        await db.commit()
        async with db.execute(
            "SELECT invite_used, photo_3x4_used, bonus_invite, bonus_3x4 FROM usage_daily WHERE user_id = ? AND date_uz = ?",
            (user_id, date_uz),
        ) as cur:
            row = await cur.fetchone()
    invite_used, photo_used, bonus_inv, bonus_3x4 = row if row else (0, 0, 0, 0)
    invite_left = max(0, (config.DAILY_LIMIT_INVITE + bonus_inv) - invite_used)
    photo_left = max(0, (config.DAILY_LIMIT_3X4 + bonus_3x4) - photo_used)
    return {
        "date_uz": date_uz,
        "invite_left": invite_left,
        "photo_3x4_left": photo_left,
        "invite_used": invite_used,
        "photo_3x4_used": photo_used,
    }


async def get_user_profile(user_id: int) -> dict:
    limits = await get_daily_limits(user_id)
    ref_code = await get_or_create_ref_code(user_id)

    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            "SELECT phone_number, full_name, username, total_restored FROM users WHERE user_id = ?",
            (user_id,),
        ) as cur:
            u_row = await cur.fetchone()
        phone = u_row[0] if u_row and u_row[0] else "Biriktirilmagan"
        total_restored = u_row[3] if u_row and u_row[3] else 0

        async with db.execute(
            "SELECT COALESCE(SUM(invite_used + photo_3x4_used), 0) FROM usage_daily WHERE user_id = ?",
            (user_id,),
        ) as cur_usage:
            usage_row = await cur_usage.fetchone()
            usage_sum = usage_row[0] if usage_row else 0

        total_processed = max(total_restored, usage_sum)

        async with db.execute(
            "SELECT COUNT(*) FROM referrals_v2 WHERE referred_by_user_id = ?",
            (user_id,),
        ) as cur_ref:
            ref_row = await cur_ref.fetchone()
            ref_count = ref_row[0] if ref_row else 0

    return {
        "user_id": user_id,
        "phone_number": phone,
        "invite_left": limits["invite_left"],
        "photo_3x4_left": limits["photo_3x4_left"],
        "total_balance": limits["photo_3x4_left"],
        "total_processed": total_processed,
        "referred_friends": ref_count,
        "ref_code": ref_code,
    }


async def consume_3x4_limit(user_id: int) -> bool:
    """Faqat natija muvaffaqiyatli yuborilgandan keyin 3x4 limitdan 1 ta yechadi."""
    date_uz = today_tashkent()
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "INSERT OR IGNORE INTO usage_daily (user_id, date_uz) VALUES (?, ?)",
            (user_id, date_uz),
        )
        async with db.execute(
            "SELECT photo_3x4_used, bonus_3x4 FROM usage_daily WHERE user_id = ? AND date_uz = ?",
            (user_id, date_uz),
        ) as cur:
            row = await cur.fetchone()
        used, bonus = row if row else (0, 0)
        if used >= config.DAILY_LIMIT_3X4 + bonus:
            return False
        await db.execute(
            "UPDATE usage_daily SET photo_3x4_used = photo_3x4_used + 1 WHERE user_id = ? AND date_uz = ?",
            (user_id, date_uz),
        )
        await db.execute(
            "UPDATE users SET total_restored = total_restored + 1 WHERE user_id = ?",
            (user_id,),
        )
        await db.commit()
        return True


async def consume_invite_limit(user_id: int) -> bool:
    """Faqat taklifnoma muvaffaqiyatli yuborilgandan keyin limitdan 1 ta yechadi."""
    date_uz = today_tashkent()
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "INSERT OR IGNORE INTO usage_daily (user_id, date_uz) VALUES (?, ?)",
            (user_id, date_uz),
        )
        async with db.execute(
            "SELECT invite_used, bonus_invite FROM usage_daily WHERE user_id = ? AND date_uz = ?",
            (user_id, date_uz),
        ) as cur:
            row = await cur.fetchone()
        used, bonus = row if row else (0, 0)
        if used >= config.DAILY_LIMIT_INVITE + bonus:
            return False
        await db.execute(
            "UPDATE usage_daily SET invite_used = invite_used + 1 WHERE user_id = ? AND date_uz = ?",
            (user_id, date_uz),
        )
        await db.execute(
            "UPDATE users SET total_restored = total_restored + 1 WHERE user_id = ?",
            (user_id,),
        )
        await db.commit()
        return True


async def create_invitation(user_id: int, template_id: str, payload_json: str, size_type: str) -> int:
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute(
            "INSERT INTO invitations (user_id, template_id, payload_json, size_type, edit_count) VALUES (?, ?, ?, ?, 0)",
            (user_id, template_id, payload_json, size_type),
        )
        inv_id = cur.lastrowid
        await db.commit()
        return inv_id


async def get_invitation(inv_id: int):
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            "SELECT id, user_id, template_id, payload_json, size_type, edit_count FROM invitations WHERE id = ?",
            (inv_id,),
        ) as cur:
            row = await cur.fetchone()
            if not row:
                return None
            return {
                "id": row[0],
                "user_id": row[1],
                "template_id": row[2],
                "payload_json": row[3],
                "size_type": row[4],
                "edit_count": row[5],
            }


async def update_invitation(inv_id: int, template_id: str, payload_json: str, size_type: str, increment_edit: bool = True):
    async with aiosqlite.connect(DB_PATH) as db:
        if increment_edit:
            await db.execute(
                "UPDATE invitations SET template_id = ?, payload_json = ?, size_type = ?, edit_count = edit_count + 1 WHERE id = ?",
                (template_id, payload_json, size_type, inv_id),
            )
        else:
            await db.execute(
                "UPDATE invitations SET template_id = ?, payload_json = ?, size_type = ? WHERE id = ?",
                (template_id, payload_json, size_type, inv_id),
            )
        await db.commit()


async def get_or_create_ref_code(user_id: int) -> str:
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            "SELECT ref_code FROM referrals_v2 WHERE user_id = ?", (user_id,)
        ) as cur:
            row = await cur.fetchone()
            if row and row[0]:
                return row[0]

        for _ in range(10):
            code = secrets.token_urlsafe(6).replace("-", "A").replace("_", "B")[:8]
            try:
                await db.execute(
                    "INSERT INTO referrals_v2 (user_id, ref_code) VALUES (?, ?)",
                    (user_id, code),
                )
                await db.commit()
                return code
            except aiosqlite.IntegrityError:
                continue
    return str(user_id)


async def get_v2_stats() -> dict:
    date_uz = today_tashkent()
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute("SELECT COUNT(*) FROM users") as c1:
            total_users = (await c1.fetchone())[0]
        async with db.execute(
            "SELECT COALESCE(SUM(invite_used), 0), COALESCE(SUM(photo_3x4_used), 0) FROM usage_daily WHERE date_uz = ?",
            (date_uz,),
        ) as c2:
            inv_today, p3x4_today = await c2.fetchone()
        async with db.execute("SELECT COUNT(*) FROM referrals_v2 WHERE rewarded = 1") as c3:
            total_ref_rewards = (await c3.fetchone())[0]
    global_used = inv_today + p3x4_today
    return {
        "date_uz": date_uz,
        "total_users": total_users,
        "invite_today": inv_today,
        "photo_3x4_today": p3x4_today,
        "total_ref_rewards": total_ref_rewards,
        "global_used_today": global_used,
        "global_cap": config.GLOBAL_DAILY_COST_CAP,
        "cap_reached": global_used >= config.GLOBAL_DAILY_COST_CAP,
    }


async def is_global_cap_reached() -> bool:
    date_uz = today_tashkent()
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            "SELECT COALESCE(SUM(invite_used + photo_3x4_used), 0) FROM usage_daily WHERE date_uz = ?",
            (date_uz,),
        ) as cur:
            total = (await cur.fetchone())[0]
    return total >= config.GLOBAL_DAILY_COST_CAP


async def register_referral_on_start(user_id: int, ref_code: str) -> bool:
    """Tasodifiy ref_code orqali taklif qiluvchini bog'laydi (o'z-o'zini bloklaydi, bonus bermaydi)."""
    if not ref_code:
        return False
    await get_or_create_ref_code(user_id)
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            "SELECT user_id FROM referrals_v2 WHERE ref_code = ?", (ref_code,)
        ) as cur:
            inv_row = await cur.fetchone()
        if not inv_row:
            return False
        inviter_id = inv_row[0]
        if inviter_id == user_id:
            return False  # O'z-o'zini taklif qilish bloklanadi

        async with db.execute(
            "SELECT referred_by_user_id, first_result_done FROM referrals_v2 WHERE user_id = ?",
            (user_id,),
        ) as cur2:
            me = await cur2.fetchone()
        if not me or me[0] is not None or me[1] == 1:
            return False

        await db.execute(
            "UPDATE referrals_v2 SET referred_by_user_id = ? WHERE user_id = ?",
            (inviter_id, user_id),
        )
        await db.commit()
        return True


async def complete_referral_if_eligible(user_id: int) -> int | None:
    """Foydalanuvchi ilk muvaffaqiyatli natijasini olgach chaqiriladi. Bonus berilsa inviter_id qaytaradi."""
    date_uz = today_tashkent()
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            "SELECT referred_by_user_id, first_result_done, rewarded FROM referrals_v2 WHERE user_id = ?",
            (user_id,),
        ) as cur:
            row = await cur.fetchone()
        if not row:
            return None

        inviter_id, first_done, rewarded = row
        if first_done == 0:
            await db.execute(
                "UPDATE referrals_v2 SET first_result_done = 1 WHERE user_id = ?",
                (user_id,),
            )

        if not inviter_id or inviter_id == user_id or rewarded == 1:
            await db.commit()
            return None

        await db.execute(
            "INSERT OR IGNORE INTO referral_daily_rewards (user_id, date_uz, rewards_count) VALUES (?, ?, 0)",
            (inviter_id, date_uz),
        )
        async with db.execute(
            "SELECT rewards_count FROM referral_daily_rewards WHERE user_id = ? AND date_uz = ?",
            (inviter_id, date_uz),
        ) as c_cap:
            cap_row = await c_cap.fetchone()
        if cap_row and cap_row[0] >= config.REFERRAL_DAILY_BONUS_CAP:
            await db.execute(
                "UPDATE referrals_v2 SET rewarded = 1 WHERE user_id = ?",
                (user_id,),
            )
            await db.commit()
            return None

        await db.execute(
            "INSERT OR IGNORE INTO usage_daily (user_id, date_uz) VALUES (?, ?)",
            (inviter_id, date_uz),
        )
        await db.execute(
            "UPDATE usage_daily SET bonus_invite = bonus_invite + 1, bonus_3x4 = bonus_3x4 + 1 WHERE user_id = ? AND date_uz = ?",
            (inviter_id, date_uz),
        )
        await db.execute(
            "UPDATE referral_daily_rewards SET rewards_count = rewards_count + 1 WHERE user_id = ? AND date_uz = ?",
            (inviter_id, date_uz),
        )
        await db.execute(
            "UPDATE referrals_v2 SET rewarded = 1 WHERE user_id = ?",
            (user_id,),
        )
        await db.commit()
        return inviter_id


async def save_invite_draft(user_id: int, payload_json: str, now_ts: int | None = None):
    import time as _t
    ts = now_ts if now_ts is not None else int(_t.time())
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "INSERT OR REPLACE INTO invite_drafts (user_id, payload_json, updated_at) VALUES (?, ?, ?)",
            (user_id, payload_json, ts),
        )
        await db.commit()


async def get_invite_draft(user_id: int, ttl_seconds: int = 86400, now_ts: int | None = None) -> str | None:
    import time as _t
    ts = now_ts if now_ts is not None else int(_t.time())
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            "SELECT payload_json, updated_at FROM invite_drafts WHERE user_id = ?",
            (user_id,),
        ) as cur:
            row = await cur.fetchone()
        if not row:
            return None
        if ts - row[1] > ttl_seconds:
            await db.execute("DELETE FROM invite_drafts WHERE user_id = ?", (user_id,))
            await db.commit()
            return None
        return row[0]


async def purge_expired_drafts(ttl_seconds: int = 86400, now_ts: int | None = None) -> int:
    import time as _t
    cutoff = (now_ts if now_ts is not None else int(_t.time())) - ttl_seconds
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute("DELETE FROM invite_drafts WHERE updated_at < ?", (cutoff,))
        await db.commit()
        return cur.rowcount


async def has_suit_consent(user_id: int) -> bool:
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            "SELECT 1 FROM user_consents WHERE user_id = ? AND consent_type = 'suit_3x4'",
            (user_id,),
        ) as cur:
            return (await cur.fetchone()) is not None


async def save_suit_consent(user_id: int):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "INSERT OR REPLACE INTO user_consents (user_id, consent_type) VALUES (?, 'suit_3x4')",
            (user_id,),
        )
        await db.commit()


async def credit_stars_payment(user_id: int, charge_id: str, stars_amount: int, credits_added: int) -> bool:
    """Telegram Stars to'lovini idempotent tarzda bazaga yozadi va 3x4 balansni oshiradi."""
    if credits_added <= 0 or stars_amount <= 0 or not charge_id:
        return False
    date_uz = today_tashkent()
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute(
            "INSERT OR IGNORE INTO stars_payments (charge_id, user_id, stars_amount, credits_added) VALUES (?, ?, ?, ?)",
            (charge_id, user_id, stars_amount, credits_added),
        )
        if cur.rowcount == 0:
            return False
        await db.execute(
            "INSERT OR IGNORE INTO usage_daily (user_id, date_uz) VALUES (?, ?)",
            (user_id, date_uz),
        )
        await db.execute(
            "UPDATE usage_daily SET bonus_3x4 = bonus_3x4 + ? WHERE user_id = ? AND date_uz = ?",
            (credits_added, user_id, date_uz),
        )
        await db.commit()
        return True


async def get_recent_users(limit: int = 15) -> list[dict]:
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            "SELECT user_id, username, full_name, phone_number, created_at FROM users ORDER BY created_at DESC LIMIT ?",
            (limit,),
        ) as cur:
            rows = await cur.fetchall()
    return [
        {
            "user_id": r[0],
            "username": r[1] or "",
            "full_name": r[2] or "",
            "phone_number": r[3] or "yo'q",
            "created_at": str(r[4] or "")[:16],
        }
        for r in rows
    ]


async def get_recent_stars_payments(limit: int = 15) -> dict:
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            "SELECT COALESCE(SUM(stars_amount), 0), COUNT(*) FROM stars_payments"
        ) as cur:
            tot = await cur.fetchone()
        async with db.execute(
            """
            SELECT p.user_id, u.full_name, u.username, p.stars_amount, p.credits_added, p.created_at
            FROM stars_payments p
            LEFT JOIN users u ON u.user_id = p.user_id
            ORDER BY p.created_at DESC
            LIMIT ?
            """,
            (limit,),
        ) as cur:
            rows = await cur.fetchall()
    return {
        "total_stars": tot[0] if tot else 0,
        "total_count": tot[1] if tot else 0,
        "items": [
            {
                "user_id": r[0],
                "full_name": r[1] or "",
                "username": r[2] or "",
                "stars_amount": r[3],
                "credits_added": r[4],
                "created_at": str(r[5] or "")[:16],
            }
            for r in rows
        ],
    }
