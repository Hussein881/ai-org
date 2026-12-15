"""Founder-editable delivery settings: briefing time, timezone, quiet hours (app_settings)."""

from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, field_validator
from sqlalchemy.orm import Session

from app.db.models import AppSetting

KEY = "notify"


class NotifySettings(BaseModel):
    briefing_time: str = "06:30"
    timezone: str = "UTC"
    quiet_start: str = "22:00"
    quiet_end: str = "06:30"
    quiet_enabled: bool = True
    ntfy_action_items: bool = False  # also push action-needed items to ntfy (if configured)
    weekly_review_day: int = 6  # S10: local weekday, 0 = Monday ... 6 = Sunday
    weekly_review_time: str = "18:00"

    @field_validator("weekly_review_day")
    @classmethod
    def _weekday(cls, v: int) -> int:
        if not 0 <= v <= 6:
            raise ValueError("use 0 (Monday) to 6 (Sunday)")
        return v

    @field_validator("briefing_time", "quiet_start", "quiet_end", "weekly_review_time")
    @classmethod
    def _hhmm(cls, v: str) -> str:
        try:
            return time.fromisoformat(v).strftime("%H:%M")
        except ValueError as e:
            raise ValueError("use HH:MM") from e

    @field_validator("timezone")
    @classmethod
    def _tz(cls, v: str) -> str:
        try:
            ZoneInfo(v)
        except (ZoneInfoNotFoundError, ValueError) as e:
            raise ValueError("unknown timezone") from e
        return v

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)

    def local(self, now: datetime) -> datetime:
        return now.astimezone(self.tz)

    def in_quiet_hours(self, now: datetime) -> bool:
        if not self.quiet_enabled:
            return False
        t = self.local(now).time()
        start, end = time.fromisoformat(self.quiet_start), time.fromisoformat(self.quiet_end)
        if start == end:
            return False
        return start <= t < end if start < end else (t >= start or t < end)

    def _next(self, now: datetime, hhmm: str) -> datetime:
        """The next local `hhmm` strictly after `now`."""
        local = self.local(now)
        t = time.fromisoformat(hhmm)
        candidate = local.replace(hour=t.hour, minute=t.minute, second=0, microsecond=0)
        return candidate if candidate > local else candidate + timedelta(days=1)

    def quiet_ends_after(self, now: datetime) -> datetime:
        """The first moment after `now` outside quiet hours (minute resolution)."""
        return self._next(now, self.quiet_end)

    def quiet_between(self, a: datetime, b: datetime) -> bool:
        """Did quiet hours (when nothing non-critical is attempted) overlap (a, b]?"""
        if not self.quiet_enabled or self.quiet_start == self.quiet_end:
            return False
        return self.in_quiet_hours(a) or self._next(a, self.quiet_start) <= b


def get(db: Session) -> NotifySettings:
    row = db.get(AppSetting, KEY)
    return NotifySettings.model_validate(row.value) if row else NotifySettings()


def put(db: Session, value: NotifySettings, actor: str) -> NotifySettings:
    row = db.get(AppSetting, KEY)
    if row is None:
        db.add(AppSetting(key=KEY, value=value.model_dump(), actor=actor))
    else:
        row.value, row.actor, row.updated_at = (
            value.model_dump(),
            actor,
            datetime.now().astimezone(),
        )
    db.commit()
    return value
