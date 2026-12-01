import functools
import time
from collections import defaultdict, deque
from typing import Any, Awaitable, Callable, Dict
from aiogram import BaseMiddleware
from aiogram.types import CallbackQuery, Message, TelegramObject

import config


class RateLimiter:
    """Har bir foydalanuvchi uchun sirpanuvchi oyna (sliding window) asosidagi cheklovchi."""

    def __init__(self, max_requests: int, window_seconds: float = 60.0):
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._hits: dict[int, deque[float]] = defaultdict(deque)

    def allow(self, user_id: int, now: float | None = None) -> bool:
        t = now if now is not None else time.monotonic()
        q = self._hits[user_id]
        cutoff = t - self.window_seconds
        while q and q[0] <= cutoff:
            q.popleft()
        if len(q) >= self.max_requests:
            return False
        q.append(t)
        return True


# Og'ir amallar (3x4 rasm) uchun daqiqasiga max 5 so'rov
heavy_rate_limiter = RateLimiter(config.RATE_LIMIT_PER_MIN, window_seconds=60.0)
# Oddiy menyu va FSM qadamlari uchun yumshoq anti-spam (daqiqasiga 25 so'rov)
nav_rate_limiter = RateLimiter(max(25, config.RATE_LIMIT_PER_MIN * 5), window_seconds=60.0)
# Qisqa muddatli spam/DDoS himoyasi: 1 soniyada ko'pi bilan 2 ta so'rov
burst_rate_limiter = RateLimiter(2, window_seconds=1.0)

NAV_EXEMPT_TEXTS = {"/start", "/cancel", "⬅️ Orqaga", "❌ Bekor qilish"}


def admin_only(handler: Callable[..., Awaitable[Any]]) -> Callable[..., Awaitable[Any]]:
    """Faqat ADMIN_IDS ro'yxatidagi foydalanuvchilar uchun ruxsat beruvchi dekorator."""
    @functools.wraps(handler)
    async def wrapper(event: TelegramObject, *args: Any, **kwargs: Any) -> Any:
        user = getattr(event, "from_user", None)
        if not user or user.id not in config.ADMIN_IDS:
            if isinstance(event, CallbackQuery):
                await event.answer("⛔ Sizda bu amal uchun ruxsat yo'q.", show_alert=True)
            return None
        return await handler(event, *args, **kwargs)
    return wrapper


class RateLimitMiddleware(BaseMiddleware):
    async def __call__(
        self,
        handler: Callable[[TelegramObject, Dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: Dict[str, Any],
    ) -> Any:
        user = data.get("event_from_user")
        if user and not burst_rate_limiter.allow(user.id):
            if isinstance(event, CallbackQuery):
                await event.answer("⏳ Juda tez bosyapsiz.", show_alert=False)
            return None

        if isinstance(event, Message) and event.text in NAV_EXEMPT_TEXTS:
            return await handler(event, data)

        if user and not nav_rate_limiter.allow(user.id):
            if isinstance(event, Message):
                await event.answer(
                    "⏳ Juda tez so'rov yuboryapsiz. Iltimos, birozdan so'ng qayta urinib ko'ring."
                )
            elif isinstance(event, CallbackQuery):
                await event.answer(
                    "⏳ Juda tez bosyapsiz. Iltimos, birozdan so'ng qayta urinib ko'ring.",
                    show_alert=True,
                )
            return None
        return await handler(event, data)
