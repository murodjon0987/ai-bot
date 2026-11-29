import time
from collections import defaultdict, deque
from typing import Any, Awaitable, Callable, Dict
from aiogram import BaseMiddleware
from aiogram.types import CallbackQuery, Message, TelegramObject

import config


class RateLimiter:
    """Har bir foydalanuvchi uchun 60 soniyalik sirpanuvchi oyna (sliding window)."""

    def __init__(self, max_per_min: int):
        self.max_per_min = max_per_min
        self._hits: dict[int, deque[float]] = defaultdict(deque)

    def allow(self, user_id: int, now: float | None = None) -> bool:
        t = now if now is not None else time.monotonic()
        q = self._hits[user_id]
        cutoff = t - 60.0
        while q and q[0] <= cutoff:
            q.popleft()
        if len(q) >= self.max_per_min:
            return False
        q.append(t)
        return True


rate_limiter = RateLimiter(config.RATE_LIMIT_PER_MIN)


class RateLimitMiddleware(BaseMiddleware):
    async def __call__(
        self,
        handler: Callable[[TelegramObject, Dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: Dict[str, Any],
    ) -> Any:
        user = data.get("event_from_user")
        if user and not rate_limiter.allow(user.id):
            if isinstance(event, Message):
                await event.answer(
                    "⏳ Juda tez so'rov yuboryapsiz. Iltimos, 1 daqiqadan so'ng qayta urinib ko'ring."
                )
            elif isinstance(event, CallbackQuery):
                await event.answer(
                    "⏳ Juda tez bosyapsiz. 1 daqiqadan so'ng qayta urinib ko'ring.",
                    show_alert=True,
                )
            return None
        return await handler(event, data)
