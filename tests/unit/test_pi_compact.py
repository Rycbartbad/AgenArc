"""Unit tests for pi.agrc compact_guard and compaction assembly."""

from __future__ import annotations

import importlib.util
from pathlib import Path

_PI_DIR = Path(__file__).resolve().parents[2] / "examples" / "pi.agrc"


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_guard = _load_module("pi_compact_guard", _PI_DIR / "scripts" / "compact_guard.py")
_ops = _load_module("pi_compact_ops", _PI_DIR / "sub" / "compact.agrc" / "scripts" / "compact_ops.py")


def _tool_step(idx: int, body: str = "x" * 600) -> list[dict]:
    return [
        {
            "role": "assistant",
            "content": "",
            "reasoning_content": f"thought_{idx} " + body,
            "tool_calls": [
                {"id": f"call_{idx}", "type": "function", "function": {"name": "bash", "arguments": "{}"}}
            ],
        },
        {"role": "tool", "tool_call_id": f"call_{idx}", "content": f"out_{idx} " + body},
    ]


def test_single_turn_long_tool_loop_triggers_compact_at_assistant_boundary():
    msgs: list[dict] = [{"role": "user", "content": "Investigate and fix the bug"}]
    for i in range(12):
        msgs.extend(_tool_step(i))

    res = _guard.evaluate_guard(msgs, threshold=1200, keep_recent=400)
    assert res["need_compact"] == "yes"

    payload = res["compact_payload"]
    old_msgs = payload["old_messages"]
    recent_msgs = payload["recent_messages"]

    assert old_msgs[0]["role"] == "user"
    assert recent_msgs[0]["role"] == "assistant"
    # Tool-call pairing is intact in both slices
    assert old_msgs[-1]["role"] == "tool"
    assert recent_msgs[1]["role"] == "tool"

    assembled = _ops.assemble_compaction("Summary of progress", payload)["messages"]
    assert assembled[0]["role"] == "user"
    assert _guard.SUMMARY_MARKER in assembled[0]["content"]
    assert assembled[1]["role"] == "assistant"


def test_zero_user_corrupted_history_triggers_compact_and_restores_user_head():
    msgs: list[dict] = []
    for i in range(10):
        msgs.extend(_tool_step(i))

    res = _guard.evaluate_guard(msgs, threshold=1000, keep_recent=400)
    assert res["need_compact"] == "yes"
    payload = res["compact_payload"]
    assert payload["recent_messages"][0]["role"] == "assistant"

    assembled = _ops.assemble_compaction("Recovered summary", payload)["messages"]
    assert assembled[0]["role"] == "user"
    assert assembled[1]["role"] == "assistant"


def test_summary_head_is_not_recompacted_as_noop():
    msgs: list[dict] = [{"role": "user", "content": f"{_guard.SUMMARY_MARKER}\n\n" + ("s" * 5000)}]
    msgs.extend(_tool_step(0, body="y" * 200))

    # Even if total_tokens > threshold because the summary itself is large, there is only one
    # assistant step after the summary so split_idx must not cut at index 1 with empty old_slice.
    res = _guard.evaluate_guard(msgs, threshold=500, keep_recent=1000)
    assert res["need_compact"] == "no"


def test_heavy_last_turn_in_multi_turn_history_prefers_bounded_assistant_cut():
    msgs: list[dict] = [
        {"role": "user", "content": "turn 1"},
        {"role": "assistant", "content": "reply 1"},
        {"role": "user", "content": "turn 2"},
    ]
    for i in range(10):
        msgs.extend(_tool_step(i))

    res = _guard.evaluate_guard(msgs, threshold=1500, keep_recent=400)
    assert res["need_compact"] == "yes"
    # Cutting at turn 2 ("user") would leave all 10 tool steps (> threshold) in recent_messages,
    # so it must cut at an assistant boundary inside turn 2 instead.
    recent = res["compact_payload"]["recent_messages"]
    assert recent[0]["role"] == "assistant"
    assert len(recent) < 10


def test_recoverable_length_detection_and_single_retry_guard():
    history = [{"role": "user", "content": "q0"}, *_tool_step(0), *_tool_step(1)]

    # completion_tokens < desired_max_tokens -> recoverable via overflow compact
    res = _guard.evaluate_recoverable_length(
        {"usage": {"completion_tokens": 120}},
        history,
        desired_max_tokens=65536,
        keep_recent=200,
    )
    assert res["action"] == "compact"
    assert res["compact_payload"]["old_messages"]
    assert res["compact_payload"]["recent_messages"][0]["role"] == "assistant"

    # completion_tokens >= desired_max_tokens -> genuine output cap, do not compact/retry
    non_rec = _guard.evaluate_recoverable_length(
        {"usage": {"completion_tokens": 65536}},
        history,
        desired_max_tokens=65536,
        keep_recent=200,
    )
    assert non_rec["action"] == "done"

    # already_attempted=True -> at most one compact-and-retry attempt
    second = _guard.evaluate_recoverable_length(
        {"usage": {"completion_tokens": 0}},
        history,
        already_attempted=True,
        desired_max_tokens=65536,
        keep_recent=200,
    )
    assert second["action"] == "done"


async def test_pi_agrc_compacts_and_retries_once_on_recoverable_length(monkeypatch, tmp_path):
    from unittest.mock import AsyncMock, MagicMock

    from agenarc.config import Config
    from agenarc.engine.executor import ExecutionEngine
    from agenarc.plugins.manager import PluginManager

    cfg = Config(
        config_dict={
            "providers": {
                "deepseek": {
                    "api_key": "k",
                    "base_url": "https://api.deepseek.com",
                    "default_model": "deepseek-flash",
                }
            }
        },
        env_overrides=False,
    )
    monkeypatch.setattr("agenarc.operators.llm._get_llm_config", lambda: cfg)
    monkeypatch.setenv("AGENARC_MEMORY_DIR", str(tmp_path / "memory"))
    monkeypatch.setenv("PI_COMPACT_KEEP_RECENT_TOKENS", "200")

    main_calls: list[list[dict]] = []
    compact_calls: list[list[dict]] = []
    turn = {"n": 0}

    class FakeFn:
        def __init__(self, name, arguments):
            self.name = name
            self.arguments = arguments

    class FakeTC:
        def __init__(self, tid, name, arguments):
            self.id = tid
            self.type = "function"
            self.function = FakeFn(name, arguments)

    class FakeMsg:
        def __init__(self, content, reasoning_content="", tool_calls=None):
            self.content = content
            self.reasoning_content = reasoning_content
            self.tool_calls = tool_calls

    def fake_resp(msg, finish_reason, completion_tokens=50):
        return MagicMock(
            choices=[MagicMock(message=msg, finish_reason=finish_reason)],
            usage=MagicMock(
                prompt_tokens=100,
                completion_tokens=completion_tokens,
                total_tokens=100 + completion_tokens,
            ),
        )

    main_client = MagicMock()

    async def fake_main_create(**kwargs):
        main_calls.append([dict(m) for m in kwargs["messages"]])
        turn["n"] += 1
        if turn["n"] == 1:
            return fake_resp(
                FakeMsg(
                    "",
                    reasoning_content="step 1 " + ("a" * 800),
                    tool_calls=[FakeTC("c1", "ls", f'{{"path": "{tmp_path.as_posix()}"}}')],
                ),
                "tool_calls",
            )
        if turn["n"] == 2:
            # Squeezed by context: completion_tokens=150 < 65536
            return fake_resp(
                FakeMsg("truncated partial", reasoning_content="squeezed"),
                "length",
                completion_tokens=150,
            )
        return fake_resp(FakeMsg("Recovered answer.", reasoning_content="done"), "stop")

    main_client.chat.completions.create = fake_main_create
    main_client.close = AsyncMock()

    compact_client = MagicMock()

    async def fake_compact_create(**kwargs):
        compact_calls.append([dict(m) for m in kwargs["messages"]])
        return fake_resp(FakeMsg("## Goal\nCheck dir"), "stop", completion_tokens=20)

    compact_client.chat.completions.create = fake_compact_create
    compact_client.close = AsyncMock()

    engine = ExecutionEngine(plugin_manager=PluginManager(), enable_checkpoint=False)
    engine.register_default_operators()
    engine.load_protocol(_PI_DIR)
    llm_op = engine.get_operator(engine.graph.get_node("llm"))
    monkeypatch.setattr(llm_op, "_get_client", lambda **kw: main_client)

    # Pre-mount compact subgraph engine? SubGraph executes dynamically; patch LLM_Task_Operator._get_client via class
    from agenarc.operators.llm import LLM_Task_Operator

    orig_get_client = LLM_Task_Operator._get_client

    def routed_get_client(self, **kw):
        # Differentiate main agent vs compact summarizer by looking up active clients or checking temperature?
        # Easier: check call stack or patch LLM_Task_Operator._get_client per call
        return main_client

    monkeypatch.setattr(
        LLM_Task_Operator,
        "_get_client",
        lambda self, **kw: main_client if self is llm_op else compact_client,
    )

    result = await engine.execute({"payload": "check dir"}, session_id=f"rec_{tmp_path.name}")
    assert result.status == "success"
    assert turn["n"] == 3
    assert len(compact_calls) == 1
    # After overflow compaction, retried main LLM received the summary head and omitted the truncated attempt
    retried_msgs = main_calls[2]
    assert _guard.SUMMARY_MARKER in retried_msgs[1]["content"]
    assert all("truncated partial" not in str(m.get("content", "")) for m in retried_msgs)
    assert result.final_outputs["display_15"]["content"] == "Recovered answer."
    await engine.close()
    _ = orig_get_client, routed_get_client


async def test_pi_agrc_does_not_retry_when_output_hits_full_max_tokens_or_after_one_attempt(monkeypatch, tmp_path):
    from unittest.mock import AsyncMock, MagicMock

    from agenarc.config import Config
    from agenarc.engine.executor import ExecutionEngine
    from agenarc.operators.llm import LLM_Task_Operator
    from agenarc.plugins.manager import PluginManager

    cfg = Config(
        config_dict={
            "providers": {
                "deepseek": {
                    "api_key": "k",
                    "base_url": "https://api.deepseek.com",
                    "default_model": "deepseek-flash",
                }
            }
        },
        env_overrides=False,
    )
    monkeypatch.setattr("agenarc.operators.llm._get_llm_config", lambda: cfg)
    monkeypatch.setenv("AGENARC_MEMORY_DIR", str(tmp_path / "memory"))
    monkeypatch.setenv("PI_COMPACT_KEEP_RECENT_TOKENS", "200")

    # 1) Full max_tokens hit (completion_tokens == 65536) -> NOT recoverable, 1 call and stop
    calls = {"n": 0}
    full_client = MagicMock()

    async def fake_full_create(**kwargs):
        calls["n"] += 1
        return MagicMock(
            choices=[
                MagicMock(
                    message=MagicMock(content="full cap", reasoning_content="t", tool_calls=None),
                    finish_reason="length",
                )
            ],
            usage=MagicMock(prompt_tokens=100, completion_tokens=65536, total_tokens=65636),
        )

    full_client.chat.completions.create = fake_full_create
    full_client.close = AsyncMock()

    engine = ExecutionEngine(plugin_manager=PluginManager(), enable_checkpoint=False)
    engine.register_default_operators()
    engine.load_protocol(_PI_DIR)
    monkeypatch.setattr(LLM_Task_Operator, "_get_client", lambda self, **kw: full_client)

    res1 = await engine.execute({"payload": "go"}, session_id=f"full_{tmp_path.name}")
    assert res1.status == "success"
    assert calls["n"] == 1
    assert res1.final_outputs["display_15"]["content"] == "full cap"
    await engine.close()

    # 2) Recoverable length twice in a row -> compact + retry only ONCE (2 main calls, 1 compact call)
    main_calls = {"n": 0}
    compact_calls = {"n": 0}
    rec_client = MagicMock()
    compact_client = MagicMock()

    class FakeFn:
        def __init__(self, name, arguments):
            self.name = name
            self.arguments = arguments

    class FakeTC:
        def __init__(self, tid, name, arguments):
            self.id = tid
            self.type = "function"
            self.function = FakeFn(name, arguments)

    async def fake_rec_create(**kwargs):
        main_calls["n"] += 1
        if main_calls["n"] == 1:
            return MagicMock(
                choices=[
                    MagicMock(
                        message=MagicMock(
                            content="",
                            reasoning_content="r" * 800,
                            tool_calls=[FakeTC("c1", "ls", f'{{"path": "{tmp_path.as_posix()}"}}')],
                        ),
                        finish_reason="tool_calls",
                    )
                ],
                usage=MagicMock(prompt_tokens=100, completion_tokens=50, total_tokens=150),
            )
        return MagicMock(
            choices=[
                MagicMock(
                    message=MagicMock(content="still squeezed", reasoning_content="t", tool_calls=None),
                    finish_reason="length",
                )
            ],
            usage=MagicMock(prompt_tokens=100, completion_tokens=10, total_tokens=110),
        )

    async def fake_compact_create(**kwargs):
        compact_calls["n"] += 1
        return MagicMock(
            choices=[
                MagicMock(
                    message=MagicMock(content="## Goal\nSummary", reasoning_content=""),
                    finish_reason="stop",
                )
            ],
            usage=MagicMock(prompt_tokens=50, completion_tokens=20, total_tokens=70),
        )

    rec_client.chat.completions.create = fake_rec_create
    rec_client.close = AsyncMock()
    compact_client.chat.completions.create = fake_compact_create
    compact_client.close = AsyncMock()

    engine2 = ExecutionEngine(plugin_manager=PluginManager(), enable_checkpoint=False)
    engine2.register_default_operators()
    engine2.load_protocol(_PI_DIR)
    llm_op2 = engine2.get_operator(engine2.graph.get_node("llm"))
    monkeypatch.setattr(
        LLM_Task_Operator,
        "_get_client",
        lambda self, **kw: rec_client if self is llm_op2 else compact_client,
    )

    res2 = await engine2.execute({"payload": "go"}, session_id=f"once_{tmp_path.name}")
    assert res2.status == "success"
    assert main_calls["n"] == 3  # 1 tool_calls + 1 squeezed length + 1 retry length (then stops)
    assert compact_calls["n"] == 1
    assert res2.final_outputs["display_15"]["content"] == "still squeezed"
    await engine2.close()
