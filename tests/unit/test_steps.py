"""S18: the live tool-step stream. Fixtures in tests/fixtures/cli are written to the documented
shape of each CLI's JSON-lines output (Claude `stream-json`, Codex `--json`), with marker words
(SECRET-...) in every place that holds file content, edit text or tool output."""

import json
import threading
import time
from pathlib import Path

import pytest

from app.gateway.providers.live import ClaudeCli, CodexCli, _claude_result
from app.gateway.steps import MAX_PER_CALL, Step, StepBatcher, StepTracker, command_target
from app.gateway.types import ProviderError, ProviderRequest

FIX = Path(__file__).resolve().parents[1] / "fixtures" / "cli"
WS = "/work/clone"


class Tick:
    """A clock that moves 0.5 s every time it is read."""

    def __init__(self, step: float = 0.5) -> None:
        self.t, self.step = 0.0, step

    def __call__(self) -> float:
        self.t += self.step
        return self.t


def run_fixture(name: str, feed: str, workspace: str | None = None) -> list[Step]:
    steps: list[Step] = []
    tracker = StepTracker(steps.append, workspace=workspace, clock=Tick())
    for line in (FIX / name).read_text().splitlines():
        getattr(tracker, feed)(line)
    tracker.close()
    return steps


def test_claude_stream_becomes_steps():
    steps = run_fixture("claude_stream_coder.jsonl", "feed_claude", WS)
    assert [(s.tool, s.target, s.ok) for s in steps] == [
        ("Read", "app/x.py", True),
        ("Edit", "app/x.py", True),
        ("Write", "tests/test_x.py", True),
        ("Bash", "pytest tests/test_x.py -q --token=[REDACTED:assignment]", False),
        ("Grep", "def handler", True),
    ]
    assert all(s.ms is not None and s.ms >= 0 for s in steps)
    assert steps[0].ms == 500  # start and end are consecutive reads of a 0.5 s-per-read clock


def test_no_file_content_or_output_reaches_a_step():
    blob = json.dumps(
        [s.as_dict() for s in run_fixture("claude_stream_coder.jsonl", "feed_claude", WS)]
        + [s.as_dict() for s in run_fixture("codex_stream.jsonl", "feed_codex", WS)]
    )
    assert "SECRET" not in blob  # content, old/new text, heredoc body, tool output, reasoning
    assert "abcdefghijklmnop" not in blob  # a token on a command line is redacted


def test_codex_stream_becomes_steps():
    steps = run_fixture("codex_stream.jsonl", "feed_codex", WS)
    assert [(s.tool, s.target, s.ok) for s in steps] == [
        ("Bash", "git diff --stat", True),
        ("Bash", "pytest -q tests/x", False),
        ("Edit", "app/y.py (+1)", True),
    ]
    assert steps[0].ms == 500 and steps[1].ms == 500
    assert steps[2].ms is None  # only the completed event was streamed


def test_malformed_lines_are_skipped_and_unfinished_calls_fail_on_close():
    steps = run_fixture("claude_stream_malformed.jsonl", "feed_claude")
    assert [(s.tool, s.ok, s.ms) for s in steps] == [("Edit", False, None), ("Bash", False, None)]
    assert steps[1].target == "sleep 99"
    # the same file through the codex parser: nothing usable, nothing raised
    assert run_fixture("claude_stream_malformed.jsonl", "feed_codex") == []


def test_command_is_first_line_only_redacted_and_cut():
    assert command_target("echo a\nsecret body") == "echo a"
    assert command_target("x " * 200).__len__() <= 120
    assert command_target("") == ""


def test_pending_calls_are_bounded():
    steps: list[Step] = []
    tracker = StepTracker(steps.append, clock=Tick())
    for i in range(1000):
        tracker.feed_claude(
            json.dumps(
                {
                    "type": "assistant",
                    "message": {"content": [{"type": "tool_use", "id": str(i), "name": "Read"}]},
                }
            )
        )
    tracker.close()
    assert len(steps) <= 200


# ---------- the final answer of a stream ----------
def test_claude_result_of_a_stream_and_of_a_single_object():
    data, stream = _claude_result((FIX / "claude_stream_coder.jsonl").read_text())
    assert stream and data is not None and data["result"] == "Done: the handler is fixed."
    data, stream = _claude_result(json.dumps({"result": "old format"}))
    assert not stream and data == {"result": "old format"}
    data, stream = _claude_result('{"type":"system","subtype":"init"}\n')
    assert stream and data is None


def fake_stream_cli(tmp_path, monkeypatch, name: str, fixture: str, code: int = 0):
    bindir = tmp_path / "bin"
    bindir.mkdir(exist_ok=True)
    exe = bindir / name
    exe.write_text(f"#!/usr/bin/env bash\ncat >/dev/null\ncat {FIX / fixture}\nexit {code}\n")
    exe.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bindir}:/usr/bin:/bin")


def test_claude_cli_streams_steps_and_still_answers(tmp_path, monkeypatch):
    fake_stream_cli(tmp_path, monkeypatch, "claude", "claude_stream_coder.jsonl")
    got: list[Step] = []
    r = ClaudeCli().call(ProviderRequest(model="m", prompt="p", timeout_s=10, on_step=got.append))
    assert (r.text, r.input_tokens, r.output_tokens) == ("Done: the handler is fixed.", 120, 45)
    assert [s.tool for s in got] == ["Read", "Edit", "Write", "Bash", "Grep"]


def test_claude_cli_without_a_watcher_reads_the_same_stream(tmp_path, monkeypatch):
    fake_stream_cli(tmp_path, monkeypatch, "claude", "claude_stream_coder.jsonl")
    r = ClaudeCli().call(ProviderRequest(model="m", prompt="p", timeout_s=10))
    assert r.text == "Done: the handler is fixed."


def test_a_stream_without_an_answer_is_malformed_and_a_limit_notice_in_it_is_not_a_limit(
    tmp_path, monkeypatch
):
    # the stream mentions a rate limit early on; the CLI then crashed without a result event
    lines = '{"type":"rate_limit_event","info":"rate limit status"}\n{"type":"system"}\n'
    (tmp_path / "s.jsonl").write_text(lines)
    bindir = tmp_path / "bin"
    bindir.mkdir()
    exe = bindir / "claude"
    exe.write_text(f"#!/usr/bin/env bash\ncat >/dev/null\ncat {tmp_path / 's.jsonl'}\nexit 1\n")
    exe.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bindir}:/usr/bin:/bin")
    with pytest.raises(ProviderError) as e:
        ClaudeCli().call(ProviderRequest(model="m", prompt="p", timeout_s=10))
    assert e.value.kind == "malformed_output"


def test_codex_cli_streams_steps_and_still_answers(tmp_path, monkeypatch):
    fake_stream_cli(tmp_path, monkeypatch, "codex", "codex_stream.jsonl")
    got: list[Step] = []
    r = CodexCli().call(ProviderRequest(model="m", prompt="p", timeout_s=10, on_step=got.append))
    assert (r.text, r.input_tokens, r.output_tokens) == ("The review is done.", 30, 9)
    assert [s.tool for s in got] == ["Bash", "Bash", "Edit"]


def test_a_watcher_that_raises_never_breaks_the_call(tmp_path, monkeypatch):
    fake_stream_cli(tmp_path, monkeypatch, "claude", "claude_stream_coder.jsonl")

    def boom(_: Step) -> None:
        raise RuntimeError("watcher bug")

    r = ClaudeCli().call(ProviderRequest(model="m", prompt="p", timeout_s=10, on_step=boom))
    assert r.text == "Done: the handler is fixed."


def test_steps_arrive_while_the_cli_is_still_running(tmp_path, monkeypatch):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    exe = bindir / "claude"
    block = '{"type":"tool_use","id":"a","name":"Read","input":{"file_path":"f.py"}}'
    use = '{"type":"assistant","message":{"content":[' + block + "]}}"
    res = '{"type":"user","message":{"content":[{"type":"tool_result","tool_use_id":"a"}]}}'
    fin = '{"type":"result","is_error":false,"result":"ok"}'
    exe.write_text(
        f"#!/usr/bin/env bash\ncat >/dev/null\necho '{use}'\necho '{res}'\nsleep 2\necho '{fin}'\n"
    )
    exe.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bindir}:/usr/bin:/bin")
    seen_at: list[float] = []
    t0 = time.monotonic()
    ClaudeCli().call(
        ProviderRequest(
            model="m", prompt="p", timeout_s=10, on_step=lambda s: seen_at.append(time.monotonic())
        )
    )
    assert seen_at and seen_at[0] - t0 < 1.5  # before the CLI's 2 s sleep ended


# ---------- batching ----------
def test_batcher_sends_at_most_one_event_per_interval():
    sent: list[tuple[list[dict], int]] = []
    now = [100.0]
    b = StepBatcher(lambda s, d: sent.append((s, d)), clock=lambda: now[0], interval=1.0)
    for i in range(50):  # 50 steps inside one second
        b.add(Step("Read", f"f{i}.py", 1, True))
    assert len(sent) == 1 and len(sent[0][0]) == 1  # the first goes out at once
    now[0] += 0.9
    b.add(Step("Read", "late.py", 1, True))
    assert len(sent) == 1  # still inside the second
    now[0] += 0.2
    b.add(Step("Read", "later.py", 1, True))
    assert len(sent) == 2 and len(sent[1][0]) == 51  # 49 + late + later, in one event
    b.close()
    assert len(sent) == 2  # nothing left to send


def test_batcher_close_sends_the_rest_and_ignores_later_steps():
    sent: list[tuple[list[dict], int]] = []
    b = StepBatcher(lambda s, d: sent.append((s, d)), clock=lambda: 5.0, interval=1.0)
    b.add(Step("A", "", 1, True))
    b.add(Step("B", "", 1, True))
    b.close()
    assert [len(s) for s, _ in sent] == [1, 1]
    b.add(Step("C", "", 1, True))
    b.close()
    assert len(sent) == 2


def test_batcher_timer_flushes_steps_that_stop_arriving():
    sent: list[list[dict]] = []
    done = threading.Event()

    def flush(steps, dropped):
        sent.append(steps)
        if len(sent) == 2:
            done.set()

    b = StepBatcher(flush, interval=0.2)
    b.add(Step("A", "", 1, True))
    b.add(Step("B", "", 1, True))  # inside the interval: held, then sent by the timer
    assert done.wait(2)
    b.close()
    assert [len(s) for s in sent] == [1, 1]


def test_batcher_caps_a_call_and_counts_the_rest():
    sent: list[tuple[list[dict], int]] = []
    b = StepBatcher(lambda s, d: sent.append((s, d)), clock=lambda: 1.0, interval=1.0)
    for _ in range(MAX_PER_CALL + 25):
        b.add(Step("Read", "x", 1, True))
    b.close()
    assert sum(len(s) for s, _ in sent) == MAX_PER_CALL
    assert sum(d for _, d in sent) == 25


def test_batcher_survives_a_failing_writer():
    def boom(steps, dropped):
        raise RuntimeError("database down")

    b = StepBatcher(boom, clock=lambda: 1.0)
    b.add(Step("A", "", 1, True))
    b.close()
