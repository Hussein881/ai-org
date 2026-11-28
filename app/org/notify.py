"""Founder-editable delivery settings: briefing time, timezone, quiet hours (app_settings)."""

from datetime import datetime, time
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

    @field_validator("briefing_time", "quiet_start", "quiet_end")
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

    def quiet_ends_after(self, now: datetime) -> datetime:
        """The first moment at or after `now` outside quiet hours (minute resolution)."""
        local = self.local(now)
        end = time.fromisoformat(self.quiet_end)
        candidate = local.replace(hour=end.hour, minute=end.minute, second=0, microsecond=0)
        if candidate <= local:
            from datetime import timedelta

            candidate += timedelta(days=1)
        return candidate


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
