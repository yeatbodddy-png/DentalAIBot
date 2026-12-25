import re
import time
from dataclasses import dataclass


@dataclass
class GuardConfig:
    burst_window_sec: float = 2.5
    burst_max_events: int = 2
    minute_window_sec: float = 60.0
    minute_max_ai: int = 8
    minute_max_booking: int = 12
    ban_sec: float = 600.0
    max_text_chars: int = 1800
    max_voice_sec: int = 90
    max_active_bookings_per_user: int = 3


class SpamGuard:
    def __init__(self, cfg: GuardConfig | None = None):
        self.cfg = cfg or GuardConfig()
        self._events: dict[tuple[int, str], list[float]] = {}
        self._banned_until: dict[int, float] = {}
        self._strikes: dict[int, int] = {}

    def is_banned(self, chat_id: int) -> int:
        """Возвращает остаток бана в секундах (0 если не забанен)."""
        until = self._banned_until.get(chat_id, 0.0)
        now = time.monotonic()
        if until > now:
            return int(until - now) + 1
        self._banned_until.pop(chat_id, None)
        return 0

    def allow(self, chat_id: int, bucket: str = "booking", admin_ids: set[int] | tuple[int, ...] = ()) -> tuple[bool, str]:
        if chat_id in admin_ids:
            return True, ""

        rem = self.is_banned(chat_id)
        if rem > 0:
            return False, f"⏳ Временное ограничение из-за частых запросов. Повторите через {rem} сек."

        now = time.monotonic()
        key = (chat_id, bucket)
        hist = [t for t in self._events.get(key, []) if now - t <= self.cfg.minute_window_sec]

        burst_count = sum(1 for t in hist if now - t <= self.cfg.burst_window_sec)
        minute_limit = self.cfg.minute_max_ai if bucket == "ai" else self.cfg.minute_max_booking

        if burst_count >= self.cfg.burst_max_events or len(hist) >= minute_limit:
            self._events[key] = hist
            strikes = self._strikes.get(chat_id, 0) + 1
            self._strikes[chat_id] = strikes
            if strikes >= 3:
                self._banned_until[chat_id] = now + self.cfg.ban_sec
                self._strikes[chat_id] = 0
                return False, "🛑 Слишком много запросов подряд. Доступ к боту приостановлен на 10 минут."
            return False, "⏳ Слишком много запросов. Подождите немного."

        hist.append(now)
        self._events[key] = hist
        return True, ""

    @staticmethod
    def normalize_phone(raw: str) -> str | None:
        digits = re.sub(r"\D+", "", raw or "")
        if len(digits) < 10 or len(digits) > 15:
            return None
        return f"+{digits}" if not (raw or "").strip().startswith("+") else f"+{digits}"
