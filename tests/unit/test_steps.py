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


@pytest.mark.parametrize(
    ("command", "shown"),
    [
        ("mysql -u root -pS3cretPassw0rd mydb", "mysql -u root -p[REDACTED:arg] mydb"),
        ("tool --password hunter22 run", "tool --password [REDACTED:arg] run"),
        ("tool --tok" + "en=abc123def456 run", "tool --tok" + "en=[REDACTED:assignment] run"),
        ('tool --password "two words here" run', "tool --password [REDACTED:arg] run"),
        ('mysql -p"S3cret pw" db', "mysql -p[REDACTED:arg] db"),
        ("tool --api_key abc --access-token abc2 --client-secret abc3", None),
        ("mkdir -p build/out && cp -p a b", "mkdir -p build/out && cp -p a b"),  # not secrets
        ("ssh -p2222 host", "ssh -p2222 host"),
        ("mysql -p9xK2secret db", "mysql -p[REDACTED:arg] db"),  # a digit first is not a port
        ('tool --password pa"ss wo"rd x', "tool --password [REDACTED:arg] x"),
        ('tool --password "abc def', "tool --password [REDACTED:arg]"),  # unterminated quote
    ],
)
def test_secret_flags_on_a_command_line_are_redacted(command, shown):
    if shown is None:  # several flags at once: no value may survive
        out = command_target(command)
        assert not any(v in out for v in ("abc ", "abc2", "abc3")) and out.count("[REDACTED") == 3
    else:
        assert command_target(command) == shown


def test_tool_calls_without_an_id_are_ignored_not_merged():
    steps: list[Step] = []
    tracker = StepTracker(steps.append, clock=Tick())
    for name in ("Read", "Edit", "Grep"):
        tracker.feed_claude(
            json.dumps(
                {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": name}]}}
            )
        )
    tracker.feed_claude(
        json.dumps({"type": "user", "message": {"content": [{"type": "tool_result"}]}})
    )
    tracker.close()
    assert steps == []
    # codex: two completions that carry no id are each reported, with no duration
    codex = StepTracker(steps.append, clock=Tick())
    for cmd in ("ls", "pwd"):
        done = {"command": cmd, "type": "command_execution", "exit_code": 0}
        codex.feed_codex(json.dumps({"type": "item.completed", "item": done}))
    assert [(s.target, s.ms) for s in steps] == [("ls", None), ("pwd", None)]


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


@pytest.mark.parametrize("watched", [True, False])
def test_a_transcript_bigger_than_the_capture_cap_still_yields_the_answer(
    tmp_path, monkeypatch, watched
):
    """Review r1: stream-json carries every tool result, so a long session overflows the 5 MB
    capture before the final line; the answer must come from the streamed result event."""
    bindir = tmp_path / "bin"
    bindir.mkdir()
    exe = bindir / "claude"
    final = {
        "type": "result",
        "is_error": False,
        "result": "the answer",
        "usage": {"input_tokens": 4, "output_tokens": 2},
    }
    exe.write_text(
        "#!/usr/bin/env bash\ncat >/dev/null\n"
        "for i in $(seq 70); do head -c 100000 /dev/zero | tr '\\0' x; echo; done\n"
        f"echo '{json.dumps(final)}'\n"
    )
    exe.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bindir}:/usr/bin:/bin")
    got: list[Step] = []
    sink = got.append if watched else None
    r = ClaudeCli().call(ProviderRequest(model="m", prompt="p", timeout_s=60, on_step=sink))
    assert (r.text, r.input_tokens, r.output_tokens) == ("the answer", 4, 2)


def test_the_live_line_feed_keeps_going_after_the_capture_is_full():
    import os
    import threading

    from app.engineering.sandbox import _keep

    r, w = os.pipe()
    seen: list[str] = []
    buf = bytearray()
    t = threading.Thread(target=_keep, args=(os.fdopen(r, "rb"), buf, 10, seen.append))
    t.start()
    with os.fdopen(w, "wb") as out:
        out.write(b"first line that is longer than ten bytes\nsecond\nlast without newline")
    t.join(5)
    assert len(buf) == 10  # the capture is capped
    assert seen == ["first line that is longer than ten bytes", "second", "last without newline"]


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
