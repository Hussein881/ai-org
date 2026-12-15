from collections.abc import Callable

from sqlalchemy.orm import sessionmaker

from app.config import get_settings
from app.db.session import engine
from app.gateway.providers.base import Provider
from app.gateway.providers.fake import FakeProvider
from app.gateway.providers.registry import build_registry
from app.gateway.router import Gateway
from app.gateway.subproc import run_cli
from app.gateway.types import GatewayDisabled
from app.policy.model_policy import cached_policy
from app.workers import crash


def build_gateway(halted: Callable[[], bool] = lambda: False) -> Gateway:
    s = get_settings()
    if s.gateway_mode == "off":
        raise GatewayDisabled("gateway mode is off")
    providers = build_registry(s.gateway_mode)
    if s.gateway_mode == "fake" and (s.fake_delay_s or s.test_crash_point):
        add_test_hooks(providers, s.fake_delay_s, s.fake_ignore_term)
    if s.gateway_mode == "fake" and (s.fake_planning or s.fake_coding):
        for p in providers.values():
            if isinstance(p, FakeProvider):
                p.canned_planning = s.fake_planning
                p.canned_coding = s.fake_coding
    return Gateway(
        sessionmaker(engine()), cached_policy(s.model_policy_path), providers, halted=halted
    )


def build_handles(
    halted: Callable[[], bool] = lambda: False,
) -> tuple[Gateway | None, Gateway | None]:
    """(reply_gateway, planning_gateway). Mode `off` -> (None, None) whatever LIVE_REPLY says.
    Otherwise planning is always built; the reply handle (chat, briefings, legacy CEO ack) exists
    only with AIORG_CEO_LIVE_REPLY=true, so planning never turns on founder-context sends."""
    s = get_settings()
    if s.gateway_mode == "off":
        return None, None
    planning = build_gateway(halted)
    return (planning if s.ceo_live_reply else None), planning


def add_test_hooks(providers: dict[str, Provider], delay_s: float, ignore_term: bool) -> None:
    """Fake mode only: calls take real time in a real child process, so tests can kill them."""

    def on_call() -> None:
        crash.point("during_call")
        if delay_s:
            argv = ["sleep", str(delay_s)]
            if ignore_term:
                argv = ["bash", "-c", f"trap '' TERM; sleep {float(delay_s)}"]
            run_cli(argv, "", delay_s + 60)

    for p in providers.values():
        if isinstance(p, FakeProvider):
            p.on_call = on_call
