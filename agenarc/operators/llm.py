"""
LLM Operators

LLM Task operator for calling language model APIs.
Supports OpenAI-compatible APIs and native Anthropic with streaming,
provider fallback, tool calling, thinking on/off, and thinking effort controls.
"""

import copy
import inspect
import json
import urllib.error
import urllib.request
from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from typing import Any

from agenarc.engine.state import ExecutionContext
from agenarc.operators.operator import IOperator
from agenarc.operators.tool_schema import resolve_tool_schemas
from agenarc.protocol.schema import Port

_EFFORT_LEVELS = ("none", "minimal", "low", "medium", "high", "xhigh")
_EFFORT_TO_BUDGET: dict[str, int] = {
    "minimal": 1024,
    "low": 2048,
    "medium": 8192,
    "high": 16384,
    "xhigh": 32768,
}

_BUILTIN_PROVIDER_BASE_URLS: dict[str, str] = {
    "deepseek": "https://api.deepseek.com",
    "openai": "https://api.openai.com/v1",
    "anthropic": "https://api.anthropic.com",
    "groq": "https://api.groq.com/openai/v1",
    "openrouter": "https://openrouter.ai/api/v1",
    "ollama": "http://localhost:11434/v1",
    "opencode-go": "https://opencode.ai/zen/go/v1",
    "qwen": "https://dashscope.aliyuncs.com/compatible-mode/v1",
    "dashscope": "https://dashscope.aliyuncs.com/compatible-mode/v1",
    "zhipu": "https://open.bigmodel.cn/api/paas/v4",
    "moonshot": "https://api.moonshot.cn/v1",
}

_BUILTIN_FALLBACK_MODELS: dict[str, list[str]] = {
    "deepseek": ["deepseek-chat", "deepseek-reasoner"],
    "openai": ["gpt-4o", "gpt-4o-mini"],
    "anthropic": ["claude-sonnet-4-20250514", "claude-haiku-3-5-20250514"],
    "groq": ["llama-3.3-70b-versatile", "mixtral-8x7b-32768"],
    "openrouter": ["openai/gpt-4o", "anthropic/claude-sonnet-4"],
    "ollama": ["llama3", "qwen2.5"],
    "opencode-go": ["deepseek-v4.1-flash", "deepseek-v4-pro", "claude-haiku-5-5", "gpt-6-luna"],
    "qwen": ["qwen-plus", "qwen-max"],
    "dashscope": ["qwen-plus", "qwen-max"],
    "zhipu": ["glm-4", "glm-4-flash"],
    "moonshot": ["moonshot-v1-8k", "moonshot-v1-32k"],
}


def _is_opencode_target(provider: str, base_url: str | None) -> bool:
    p = (provider or "").strip().lower()
    u = (base_url or "").strip().lower()
    return p in ("opencode", "opencode-go") or "opencode.ai" in u


def _opencode_headers(
    provider: str,
    base_url: str | None,
    session_id: str | None = None,
    execution_id: str | None = None,
) -> dict[str, str]:
    """Return required routing headers when targeting OpenCode Go / Zen endpoints."""
    if not _is_opencode_target(provider, base_url):
        return {}
    sid = str(session_id or execution_id or "agenarc-default").strip() or "agenarc-default"
    return {
        "x-opencode-client": "agenarc",
        "x-opencode-session": sid,
    }


def fetch_provider_models(
    provider: str = "",
    *,
    base_url: str | None = None,
    api_key: str | None = None,
    config: Any = None,
    timeout: float = 10.0,
) -> dict[str, Any]:
    """
    Fetch available model IDs and metadata from a configured or preset LLM provider.

    Falls back to configured default_model and known defaults if the remote endpoint
    is unreachable or unconfigured.
    """
    cfg = config if config is not None else _get_llm_config()
    p_name = (provider or "").strip()
    p_cfg = cfg.get_provider_config(p_name) if p_name else {}

    eff_base = (base_url or p_cfg.get("base_url") or _BUILTIN_PROVIDER_BASE_URLS.get(p_name.lower(), "") or "").strip()
    eff_base = eff_base.rstrip("/")
    eff_key = api_key if api_key is not None else (p_cfg.get("api_key") or "")
    default_model = str(p_cfg.get("default_model") or "").strip()

    def _fallback_result(err: str | None = None) -> dict[str, Any]:
        fb: list[str] = []
        if default_model:
            fb.append(default_model)
        for m in _BUILTIN_FALLBACK_MODELS.get(p_name.lower(), []):
            if m not in fb:
                fb.append(m)
        return {
            "provider": p_name,
            "baseUrl": eff_base,
            "defaultModel": default_model or (fb[0] if fb else ""),
            "models": fb,
            "details": [{"id": m, "name": m} for m in fb],
            "source": "fallback",
            "error": err,
        }

    if not eff_base:
        return _fallback_result("No base_url configured for provider")

    is_ollama = p_name.lower() == "ollama" or ":11434" in eff_base.lower()
    is_anthropic = (p_name.lower() == "anthropic" or "anthropic.com" in eff_base.lower()) and not _is_opencode_target(
        p_name, eff_base
    )

    try:
        if is_ollama:
            root = eff_base[: -len("/v1")] if eff_base.endswith("/v1") else eff_base
            url = f"{root}/api/tags"
            req = urllib.request.Request(url, method="GET", headers={"User-Agent": "agenarc/0.8"})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            raw_entries = data.get("models") if isinstance(data, dict) else []
            details: list[dict[str, Any]] = []
            models: list[str] = []
            for entry in raw_entries or []:
                if not isinstance(entry, dict):
                    continue
                name = str(entry.get("name") or "").replace(":latest", "").strip()
                if name and name not in models:
                    models.append(name)
                    details.append({"id": name, "name": name, "type": "chat"})
        else:
            url = f"{eff_base}/models"
            req_headers: dict[str, str] = {
                "Content-Type": "application/json",
                "User-Agent": "agenarc/0.8",
            }
            if is_anthropic:
                if eff_key:
                    req_headers["x-api-key"] = eff_key
                req_headers["anthropic-version"] = "2023-06-01"
            elif eff_key:
                req_headers["Authorization"] = f"Bearer {eff_key}"
            if _is_opencode_target(p_name, eff_base):
                req_headers["x-opencode-client"] = "agenarc"

            req = urllib.request.Request(url, method="GET", headers=req_headers)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            raw_entries = data.get("data") if isinstance(data, dict) else []
            if not raw_entries and isinstance(data, dict) and isinstance(data.get("models"), list):
                raw_entries = data["models"]
            details = []
            models = []
            for entry in raw_entries or []:
                if isinstance(entry, str):
                    mid = entry.strip()
                    mname = mid
                    mtype = "chat"
                elif isinstance(entry, dict):
                    mid = str(entry.get("id") or entry.get("name") or "").strip()
                    mname = str(entry.get("name") or entry.get("display_name") or mid).strip()
                    mtype = str(entry.get("type") or "chat").strip()
                else:
                    continue
                if mid and mid not in models:
                    models.append(mid)
                    details.append({"id": mid, "name": mname, "type": mtype})

        if default_model and default_model not in models:
            models.insert(0, default_model)
            details.insert(0, {"id": default_model, "name": default_model, "type": "chat"})

        if not models:
            return _fallback_result("Provider returned an empty model list")

        return {
            "provider": p_name,
            "baseUrl": eff_base,
            "defaultModel": default_model or models[0],
            "models": models,
            "details": details,
            "source": "remote",
            "error": None,
        }
    except (urllib.error.URLError, urllib.error.HTTPError, OSError, ValueError, json.JSONDecodeError) as exc:
        return _fallback_result(str(exc))


def _safe_str(obj: Any, *attrs: str) -> str:
    """Safely extract the first real string attribute/key from obj (ignores MagicMock)."""
    for attr in attrs:
        val = obj.get(attr) if isinstance(obj, dict) else getattr(obj, attr, None)
        if isinstance(val, str):
            return val
    return ""


def _safe_int(obj: Any, *attrs: str) -> int | None:
    """Safely extract the first real integer attribute/key from obj (ignores bool/MagicMock)."""
    for attr in attrs:
        val = obj.get(attr) if isinstance(obj, dict) else getattr(obj, attr, None)
        if isinstance(val, int) and not isinstance(val, bool):
            return val
    return None


def _coerce_int(value: Any) -> int | None:
    """Convert int/numeric-string config values to int, returning None if invalid."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip():
        try:
            return int(value.strip())
        except ValueError:
            return None
    return None


def _normalize_thinking_mode(value: Any) -> str:
    """Normalize thinking flag into 'auto', 'on', or 'off'."""
    if value is None:
        return "auto"
    if isinstance(value, bool):
        return "on" if value else "off"
    s = str(value).strip().lower()
    if s in ("", "auto", "default"):
        return "auto"
    if s in ("on", "true", "1", "yes", "enable", "enabled"):
        return "on"
    if s in ("off", "false", "0", "no", "disable", "disabled", "none"):
        return "off"
    return "auto"


def _normalize_thinking_effort(value: Any) -> str | None:
    """Normalize thinking effort string into supported level or None."""
    if value is None:
        return None
    s = str(value).strip().lower()
    if not s:
        return None
    if s in _EFFORT_LEVELS:
        return s
    return s


def _infer_dialect(provider: str, base_url: str | None, model: str, explicit: str | None = None) -> str:
    """Infer API dialect from explicit override, provider name, base_url, or model."""
    if explicit and explicit.lower() != "auto":
        return explicit.lower()
    p = (provider or "").lower()
    u = (base_url or "").lower()
    m = (model or "").lower()

    if p == "anthropic" or "anthropic.com" in u:
        return "anthropic"
    if p == "deepseek" or "deepseek.com" in u or m.startswith("deepseek"):
        return "deepseek"
    if p in ("qwen", "dashscope") or "dashscope" in u:
        return "qwen"
    if p == "openrouter" or "openrouter.ai" in u:
        return "openrouter"
    if p in ("gemini", "google") or "generativelanguage.googleapis.com" in u:
        return "gemini"
    if p == "ollama" or ":11434" in u:
        return "ollama"
    return "openai"


def _deep_merge_dicts(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    """Recursively merge override dict into a copy of base dict."""
    merged = copy.deepcopy(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(merged.get(k), dict):
            merged[k] = _deep_merge_dicts(merged[k], v)
        else:
            merged[k] = copy.deepcopy(v)
    return merged


def _extract_usage_dict(usage_obj: Any, provider_name: str, streaming: bool = False) -> dict[str, Any]:
    """Extract normalized token usage dictionary safely."""
    prompt_tokens = _safe_int(usage_obj, "prompt_tokens", "input_tokens") or 0
    completion_tokens = _safe_int(usage_obj, "completion_tokens", "output_tokens") or 0
    total_tokens = _safe_int(usage_obj, "total_tokens")
    if total_tokens is None:
        total_tokens = prompt_tokens + completion_tokens

    usage: dict[str, Any] = {
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "total_tokens": total_tokens,
        "provider": provider_name,
    }
    if streaming:
        usage["streaming"] = True

    details = (
        usage_obj.get("completion_tokens_details")
        if isinstance(usage_obj, dict)
        else getattr(usage_obj, "completion_tokens_details", None)
    )
    reasoning_tokens = _safe_int(details, "reasoning_tokens") if details is not None else None
    if reasoning_tokens is None:
        reasoning_tokens = _safe_int(usage_obj, "reasoning_tokens")
    if reasoning_tokens is not None:
        usage["reasoning_tokens"] = reasoning_tokens

    return usage


def _extract_openai_tool_calls(raw_tool_calls: Any) -> list[dict[str, Any]]:
    """Normalize OpenAI chat completion tool_calls into JSON-serializable dicts."""
    if not isinstance(raw_tool_calls, (list, tuple)):
        return []
    normalized: list[dict[str, Any]] = []
    for idx, tc in enumerate(raw_tool_calls):
        if isinstance(tc, dict):
            fn = tc.get("function") or {}
            tc_id = tc.get("id") or f"call_{idx}"
            tc_type = tc.get("type") or "function"
            fn_name = fn.get("name") or ""
            fn_args = fn.get("arguments")
        else:
            fn_obj = getattr(tc, "function", None)
            tc_id = _safe_str(tc, "id") or f"call_{idx}"
            tc_type = _safe_str(tc, "type") or "function"
            fn_name = _safe_str(fn_obj, "name") if fn_obj is not None else ""
            raw_args = getattr(fn_obj, "arguments", None) if fn_obj is not None else None
            fn_args = raw_args if isinstance(raw_args, (str, dict)) else ""

        if not isinstance(fn_args, str):
            fn_args = json.dumps(fn_args, ensure_ascii=False) if fn_args is not None else "{}"

        if fn_name:
            normalized.append(
                {
                    "id": tc_id,
                    "type": tc_type,
                    "function": {
                        "name": fn_name,
                        "arguments": fn_args,
                    },
                }
            )
    return normalized


def _build_assistant_message(
    content: str,
    tool_calls: list[dict[str, Any]],
    reasoning: str = "",
    anthropic_blocks: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Build a normalized assistant message dict ready for Prompt_Builder / multi-turn history."""
    msg: dict[str, Any] = {
        "role": "assistant",
        "content": content,
    }
    if tool_calls:
        msg["tool_calls"] = copy.deepcopy(tool_calls)
    if reasoning:
        msg["reasoning_content"] = reasoning
    if anthropic_blocks:
        msg["_anthropic_blocks"] = copy.deepcopy(anthropic_blocks)
    return msg


_NON_TOOL_FINISH_REASONS = {"", "stop", "end_turn", "eos", "null", "none"}


def _normalize_finish_reason(finish_reason: str, tool_calls: list[dict[str, Any]] | None) -> str:
    """
    Keep `finish_reason` a reliable branch signal for Router `matchRegex` conditions.

    Some providers report `stop` (or nothing) next to a populated `tool_calls` array, and
    empty tool calls can arrive with `tool_calls` as the reason. Normalizing here means
    graphs no longer need a dedicated `has_tool_calls` flag to detect tool turns.
    """
    reason = (finish_reason or "").strip().lower()
    if tool_calls:
        if reason in _NON_TOOL_FINISH_REASONS:
            return "tool_calls"
        return reason
    if reason == "tool_calls":
        return "stop"
    return reason or "stop"


def _build_llm_output(
    content: str,
    reasoning: str = "",
    tool_calls: list[dict[str, Any]] | None = None,
    finish_reason: str = "stop",
    usage: dict[str, Any] | None = None,
    provider: str = "",
    model: str = "",
    anthropic_blocks: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Build normalized LLM_Task output dictionary containing message and full response."""
    tcs = list(tool_calls or [])
    message = _build_assistant_message(content, tcs, reasoning=reasoning, anthropic_blocks=anthropic_blocks)
    usage_dict = dict(usage or {})
    full_response: dict[str, Any] = {
        "content": content,
        "reasoning": reasoning,
        "tool_calls": tcs,
        "message": message,
        "finish_reason": finish_reason,
        "usage": usage_dict,
    }
    if provider:
        full_response["provider"] = provider
    if model:
        full_response["model"] = model
    return {
        "message": message,
        "response": full_response,
    }


def _prepare_openai_messages(
    messages: list[dict[str, Any]],
    dialect: str,
    thinking_enabled: bool = False,
) -> list[dict[str, Any]]:
    """Sanitize messages for OpenAI-compatible chat.completions APIs (no silent reasoning stripping)."""
    last_user_idx = -1
    if dialect == "deepseek" and thinking_enabled:
        for idx, m in enumerate(messages):
            if isinstance(m, dict) and m.get("role") == "user":
                last_user_idx = idx

    cleaned: list[dict[str, Any]] = []
    for idx, m in enumerate(messages):
        if not isinstance(m, dict):
            continue
        msg_copy = {k: v for k, v in m.items() if k != "_anthropic_blocks"}
        if (
            dialect == "deepseek"
            and thinking_enabled
            and idx > last_user_idx
            and msg_copy.get("role") == "assistant"
            and msg_copy.get("reasoning_content") is None
        ):
            msg_copy["reasoning_content"] = ""
        cleaned.append(msg_copy)
    return cleaned


def _translate_to_anthropic_messages(
    messages: list[dict[str, Any]], base_system_prompt: str = ""
) -> tuple[str, list[dict[str, Any]]]:
    """Convert OpenAI-style conversation messages into Anthropic (system, messages) format."""
    system_parts: list[str] = [base_system_prompt] if base_system_prompt else []
    out: list[dict[str, Any]] = []

    for msg in messages:
        if not isinstance(msg, dict):
            continue
        role = msg.get("role", "user")
        content = msg.get("content")

        if role == "system":
            if isinstance(content, str) and content:
                system_parts.append(content)
            continue

        if role == "tool":
            tool_result_block = {
                "type": "tool_result",
                "tool_use_id": msg.get("tool_call_id", ""),
                "content": content if isinstance(content, str) else json.dumps(content, ensure_ascii=False),
            }
            if out and out[-1].get("role") == "user" and isinstance(out[-1].get("content"), list):
                out[-1]["content"].append(tool_result_block)
            else:
                out.append({"role": "user", "content": [tool_result_block]})
            continue

        if role == "assistant":
            preserved_blocks = msg.get("_anthropic_blocks")
            if isinstance(preserved_blocks, list) and preserved_blocks:
                out.append({"role": "assistant", "content": copy.deepcopy(preserved_blocks)})
                continue

            tool_calls = msg.get("tool_calls") or []
            if tool_calls:
                blocks: list[dict[str, Any]] = []
                if isinstance(content, str) and content:
                    blocks.append({"type": "text", "text": content})
                for tc in tool_calls:
                    fn = tc.get("function") or {}
                    raw_args = fn.get("arguments", "{}")
                    try:
                        parsed_input = json.loads(raw_args) if isinstance(raw_args, str) else (raw_args or {})
                    except (json.JSONDecodeError, TypeError):
                        parsed_input = {"raw": str(raw_args)}
                    if not isinstance(parsed_input, dict):
                        parsed_input = {"value": parsed_input}
                    blocks.append(
                        {
                            "type": "tool_use",
                            "id": tc.get("id", ""),
                            "name": fn.get("name", ""),
                            "input": parsed_input,
                        }
                    )
                out.append({"role": "assistant", "content": blocks})
                continue

        out.append({"role": role, "content": "" if content is None else content})

    return "\n\n".join(system_parts), out


def _translate_tools_to_anthropic(tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Convert OpenAI function tool schemas into Anthropic tool definitions."""
    translated: list[dict[str, Any]] = []
    for tool in tools:
        if not isinstance(tool, dict):
            continue
        fn = tool.get("function") if tool.get("type") == "function" else tool
        if not isinstance(fn, dict) or not fn.get("name"):
            continue
        translated.append(
            {
                "name": fn["name"],
                "description": fn.get("description", ""),
                "input_schema": fn.get("parameters") or {"type": "object", "properties": {}},
            }
        )
    return translated


def _normalize_response_format(raw: Any) -> dict[str, Any] | None:
    """Normalize LLM_Task `response_format` config into OpenAI Chat Completions format."""
    if raw is None:
        return None
    if isinstance(raw, str):
        stripped = raw.strip()
        if not stripped:
            return None
        lowered = stripped.lower()
        if lowered in ("text", "json_object"):
            return {"type": lowered}
        if stripped.startswith("{"):
            parsed = json.loads(stripped)
            if not isinstance(parsed, dict):
                raise ValueError("response_format JSON must be an object")
            raw = parsed
        else:
            raise ValueError(f"Unsupported response_format value: {stripped!r}")

    if not isinstance(raw, dict):
        raise ValueError(f"response_format must be a dict or JSON string, got {type(raw).__name__}")

    fmt_type = raw.get("type")
    if fmt_type in ("text", "json_object"):
        return dict(raw)
    if fmt_type == "json_schema":
        if isinstance(raw.get("json_schema"), dict):
            return dict(raw)
        if isinstance(raw.get("schema"), dict):
            return {
                "type": "json_schema",
                "json_schema": {
                    "name": str(raw.get("name") or "response"),
                    "strict": bool(raw.get("strict", True)),
                    "schema": raw["schema"],
                },
            }
        raise ValueError("response_format with type='json_schema' requires a 'json_schema' or 'schema' dict")

    if isinstance(raw.get("schema"), dict):
        return {
            "type": "json_schema",
            "json_schema": {
                "name": str(raw.get("name") or "response"),
                "strict": bool(raw.get("strict", True)),
                "schema": raw["schema"],
            },
        }
    if fmt_type == "object" or "properties" in raw or "$schema" in raw:
        return {
            "type": "json_schema",
            "json_schema": {
                "name": str(raw.get("title") or "response"),
                "strict": True,
                "schema": raw,
            },
        }
    return dict(raw)


def _translate_tool_choice_to_anthropic(tool_choice: Any) -> dict[str, Any] | None:
    """Convert OpenAI tool_choice to Anthropic tool_choice dict."""
    if tool_choice is None:
        return None
    if isinstance(tool_choice, str):
        mapping = {
            "auto": {"type": "auto"},
            "required": {"type": "any"},
            "any": {"type": "any"},
            "none": {"type": "none"},
        }
        return mapping.get(tool_choice.lower())
    if isinstance(tool_choice, dict):
        if tool_choice.get("type") == "function":
            fn = tool_choice.get("function") or {}
            if fn.get("name"):
                return {"type": "tool", "name": fn["name"]}
        elif "type" in tool_choice:
            return tool_choice
    return None


def _apply_openai_thinking_options(
    kwargs: dict[str, Any],
    dialect: str,
    model: str,
    thinking: str,
    thinking_effort: str | None,
    thinking_budget: int | None,
    explicit_temperature: bool,
) -> None:
    """Apply thinking on/off and thinking effort parameters to OpenAI-compatible kwargs."""
    extra_body: dict[str, Any] = dict(kwargs.get("extra_body") or {})
    has_thinking_cfg = thinking != "auto" or thinking_effort is not None or thinking_budget is not None
    if not has_thinking_cfg:
        return

    if dialect == "deepseek":
        if thinking == "off":
            extra_body = _deep_merge_dicts({"thinking": {"type": "disabled"}}, extra_body)
        elif thinking == "on" or thinking_effort is not None or thinking_budget is not None:
            extra_body = _deep_merge_dicts({"thinking": {"type": "enabled"}}, extra_body)
    elif dialect == "qwen":
        if thinking == "off":
            extra_body = _deep_merge_dicts({"enable_thinking": False}, extra_body)
        else:
            qwen_cfg: dict[str, Any] = {"enable_thinking": True}
            budget = thinking_budget or (_EFFORT_TO_BUDGET.get(thinking_effort) if thinking_effort else None)
            if budget is not None:
                qwen_cfg["thinking_budget"] = budget
            extra_body = _deep_merge_dicts(qwen_cfg, extra_body)
    elif dialect == "openrouter":
        if thinking == "off":
            extra_body = _deep_merge_dicts({"reasoning": {"enabled": False}}, extra_body)
        else:
            or_reasoning: dict[str, Any] = {}
            if thinking_effort and thinking_effort != "none":
                or_reasoning["effort"] = thinking_effort
            if thinking_budget is not None:
                or_reasoning["max_tokens"] = thinking_budget
            if not or_reasoning:
                or_reasoning["enabled"] = True
            extra_body = _deep_merge_dicts({"reasoning": or_reasoning}, extra_body)
    elif dialect == "gemini":
        if thinking == "off":
            kwargs.setdefault("reasoning_effort", "none")
        elif thinking_effort:
            gemini_effort = {"minimal": "low", "xhigh": "high"}.get(thinking_effort, thinking_effort)
            kwargs.setdefault("reasoning_effort", gemini_effort)
        if thinking_budget is not None and thinking != "off":
            extra_body = _deep_merge_dicts(
                {"google": {"thinking_config": {"thinking_budget": thinking_budget}}}, extra_body
            )
    elif dialect == "ollama":
        if thinking == "off":
            extra_body = _deep_merge_dicts({"think": False}, extra_body)
        elif thinking_effort and thinking_effort != "none":
            extra_body = _deep_merge_dicts({"think": thinking_effort}, extra_body)
        elif thinking == "on":
            extra_body = _deep_merge_dicts({"think": True}, extra_body)
    else:
        # Standard OpenAI (and generic compatible servers)
        if thinking == "off":
            kwargs.setdefault("reasoning_effort", "none")
        else:
            effort = thinking_effort or ("medium" if thinking == "on" else None)
            if effort:
                kwargs.setdefault("reasoning_effort", effort)
        # OpenAI reasoning models reject default non-1 temperature when reasoning is active
        model_l = model.lower()
        is_openai_reasoning = model_l.startswith(("o1", "o3", "o4")) or (
            "gpt-5" in model_l and kwargs.get("reasoning_effort") not in (None, "none")
        )
        if is_openai_reasoning and not explicit_temperature:
            kwargs.pop("temperature", None)

    if extra_body:
        kwargs["extra_body"] = extra_body


class ILLMProvider(ABC):
    """Abstract provider interface for LLM inference backends."""

    @abstractmethod
    async def complete(
        self,
        model: str,
        messages: list[dict[str, Any]],
        temperature: float,
        **kwargs: Any,
    ) -> tuple[str, dict[str, Any]]:
        """Execute a non-streaming completion returning (text, usage)."""

    @abstractmethod
    def stream(
        self,
        model: str,
        messages: list[dict[str, Any]],
        temperature: float,
        **kwargs: Any,
    ) -> AsyncIterator[str]:
        """Execute a streaming completion yielding text chunks."""

    async def complete_rich(
        self,
        model: str,
        messages: list[dict[str, Any]],
        temperature: float | None = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        """Execute a non-streaming completion returning structured response metadata."""
        temp = 0.7 if temperature is None else temperature
        text, usage = await self.complete(model, messages, temp, **kwargs)
        return _build_llm_output(content=text, usage=usage, model=model)

    async def stream_rich(
        self,
        model: str,
        messages: list[dict[str, Any]],
        temperature: float | None = None,
        **kwargs: Any,
    ) -> AsyncIterator[dict[str, Any]]:
        """Execute a streaming completion yielding structured token/reasoning/done events."""
        temp = 0.7 if temperature is None else temperature
        chunks: list[str] = []
        async for chunk in self.stream(model, messages, temp, **kwargs):
            chunks.append(chunk)
            yield {"type": "token", "text": chunk}
        text = "".join(chunks)
        yield {"type": "done", **_build_llm_output(content=text, usage={"streaming": True}, model=model)}

    async def close(self) -> None:
        """Release underlying HTTP/network resources."""
        return None


class OpenAICompatibleProvider(ILLMProvider):
    """OpenAI-compatible provider wrapping AsyncOpenAI."""

    def __init__(self, client: Any, provider_name: str = "openai"):
        self._client = client
        self._provider_name = provider_name

    async def complete(
        self,
        model: str,
        messages: list[dict[str, Any]],
        temperature: float,
        **kwargs: Any,
    ) -> tuple[str, dict[str, Any]]:
        res = await self.complete_rich(model, messages, temperature=temperature, **kwargs)
        return res["response"]["content"], res["response"]["usage"]

    async def complete_rich(
        self,
        model: str,
        messages: list[dict[str, Any]],
        temperature: float | None = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        req_kwargs: dict[str, Any] = {"model": model, "messages": messages, **kwargs}
        if temperature is not None:
            req_kwargs["temperature"] = temperature

        response = await self._client.chat.completions.create(**req_kwargs)
        return self._parse_completion_response(response, model=model)

    def _parse_completion_response(self, response: Any, streaming: bool = False, model: str = "") -> dict[str, Any]:
        choice = response.choices[0] if getattr(response, "choices", None) else None
        msg = getattr(choice, "message", None) if choice is not None else None

        content = _safe_str(msg, "content") if msg is not None else ""
        reasoning = _safe_str(msg, "reasoning_content", "reasoning") if msg is not None else ""
        raw_tc = (
            (msg.get("tool_calls") if isinstance(msg, dict) else getattr(msg, "tool_calls", None))
            if msg is not None
            else None
        )
        tool_calls = _extract_openai_tool_calls(raw_tc)
        finish_reason = _normalize_finish_reason(_safe_str(choice, "finish_reason"), tool_calls)
        usage = _extract_usage_dict(getattr(response, "usage", None), self._provider_name, streaming=streaming)
        return _build_llm_output(
            content=content,
            reasoning=reasoning,
            tool_calls=tool_calls,
            finish_reason=finish_reason,
            usage=usage,
            provider=self._provider_name,
            model=model,
        )

    async def stream(
        self,
        model: str,
        messages: list[dict[str, Any]],
        temperature: float,
        **kwargs: Any,
    ) -> AsyncIterator[str]:
        async for ev in self.stream_rich(model, messages, temperature=temperature, **kwargs):
            if ev.get("type") == "token":
                yield ev["text"]

    async def stream_rich(
        self,
        model: str,
        messages: list[dict[str, Any]],
        temperature: float | None = None,
        **kwargs: Any,
    ) -> AsyncIterator[dict[str, Any]]:
        req_kwargs: dict[str, Any] = {"model": model, "messages": messages, "stream": True, **kwargs}
        if temperature is not None:
            req_kwargs["temperature"] = temperature

        stream = await self._client.chat.completions.create(**req_kwargs)
        if not hasattr(stream, "__aiter__") or getattr(stream, "choices", None) is not None:
            parsed = self._parse_completion_response(stream, streaming=False, model=model)
            reasoning_text = str(parsed.get("response", {}).get("reasoning") or "")
            content_text = str(parsed.get("message", {}).get("content") or "")
            if reasoning_text:
                yield {"type": "reasoning", "text": reasoning_text}
            if content_text:
                yield {"type": "token", "text": content_text}
            yield {"type": "done", **parsed}
            return
        content_chunks: list[str] = []
        reasoning_chunks: list[str] = []
        tool_acc: dict[int, dict[str, Any]] = {}
        finish_reason = ""
        usage_obj: Any = None

        async for chunk in stream:
            if getattr(chunk, "usage", None) is not None:
                usage_obj = chunk.usage

            choices = getattr(chunk, "choices", None)
            if not choices:
                continue
            choice = choices[0]
            fr = _safe_str(choice, "finish_reason")
            if fr:
                finish_reason = fr

            delta = getattr(choice, "delta", None)
            if delta is None:
                continue

            reasoning_piece = _safe_str(delta, "reasoning_content", "reasoning")
            if reasoning_piece:
                reasoning_chunks.append(reasoning_piece)
                yield {"type": "reasoning", "text": reasoning_piece}

            content_piece = _safe_str(delta, "content")
            if content_piece:
                content_chunks.append(content_piece)
                yield {"type": "token", "text": content_piece}

            raw_tc_deltas = delta.get("tool_calls") if isinstance(delta, dict) else getattr(delta, "tool_calls", None)
            if isinstance(raw_tc_deltas, (list, tuple)):
                for tc_delta in raw_tc_deltas:
                    idx = _safe_int(tc_delta, "index")
                    if idx is None:
                        idx = len(tool_acc)
                    acc = tool_acc.setdefault(
                        idx,
                        {"id": "", "type": "function", "function": {"name": "", "arguments": []}},
                    )
                    tc_id = _safe_str(tc_delta, "id")
                    if tc_id:
                        acc["id"] = tc_id
                    tc_type = _safe_str(tc_delta, "type")
                    if tc_type:
                        acc["type"] = tc_type
                    fn_delta = (
                        tc_delta.get("function") if isinstance(tc_delta, dict) else getattr(tc_delta, "function", None)
                    )
                    if fn_delta is not None:
                        fn_name = _safe_str(fn_delta, "name")
                        if fn_name:
                            acc["function"]["name"] += fn_name
                        fn_args = _safe_str(fn_delta, "arguments")
                        if fn_args:
                            acc["function"]["arguments"].append(fn_args)

        tool_calls: list[dict[str, Any]] = []
        for idx in sorted(tool_acc):
            entry = tool_acc[idx]
            fn_name = entry["function"]["name"]
            if fn_name:
                tool_calls.append(
                    {
                        "id": entry["id"] or f"call_{idx}",
                        "type": entry["type"] or "function",
                        "function": {
                            "name": fn_name,
                            "arguments": "".join(entry["function"]["arguments"]) or "{}",
                        },
                    }
                )

        full_content = "".join(content_chunks)
        full_reasoning = "".join(reasoning_chunks)
        finish_reason = _normalize_finish_reason(finish_reason, tool_calls)

        usage = (
            _extract_usage_dict(usage_obj, self._provider_name, streaming=True)
            if usage_obj is not None
            else {"streaming": True, "provider": self._provider_name}
        )
        yield {
            "type": "done",
            **_build_llm_output(
                content=full_content,
                reasoning=full_reasoning,
                tool_calls=tool_calls,
                finish_reason=finish_reason,
                usage=usage,
                provider=self._provider_name,
                model=model,
            ),
        }

    async def close(self) -> None:
        close_fn = getattr(self._client, "close", None)
        if callable(close_fn):
            res = close_fn()
            if inspect.isawaitable(res):
                await res


class AnthropicProvider(ILLMProvider):
    """Native Anthropic provider wrapping AsyncAnthropic."""

    def __init__(self, client: Any, provider_name: str = "anthropic"):
        self._client = client
        self._provider_name = provider_name

    async def complete(
        self,
        model: str,
        messages: list[dict[str, Any]],
        temperature: float,
        **kwargs: Any,
    ) -> tuple[str, dict[str, Any]]:
        res = await self.complete_rich(model, messages, temperature=temperature, **kwargs)
        return res["response"]["content"], res["response"]["usage"]

    async def complete_rich(
        self,
        model: str,
        messages: list[dict[str, Any]],
        temperature: float | None = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        req_kwargs = self._build_request_kwargs(model, messages, temperature, **kwargs)
        resp = await self._client.messages.create(**req_kwargs)
        return self._parse_message_response(resp, model=model)

    async def stream(
        self,
        model: str,
        messages: list[dict[str, Any]],
        temperature: float,
        **kwargs: Any,
    ) -> AsyncIterator[str]:
        async for ev in self.stream_rich(model, messages, temperature=temperature, **kwargs):
            if ev.get("type") == "token":
                yield ev["text"]

    async def stream_rich(
        self,
        model: str,
        messages: list[dict[str, Any]],
        temperature: float | None = None,
        **kwargs: Any,
    ) -> AsyncIterator[dict[str, Any]]:
        req_kwargs = self._build_request_kwargs(model, messages, temperature, **kwargs)
        stream_fn = getattr(self._client.messages, "stream", None)
        stream_cm = stream_fn(**req_kwargs) if callable(stream_fn) else None
        if stream_cm is None or not hasattr(stream_cm, "__aenter__"):
            parsed = await self.complete_rich(model, messages, temperature=temperature, **kwargs)
            reasoning_text = str(parsed.get("response", {}).get("reasoning") or "")
            content_text = str(parsed.get("message", {}).get("content") or "")
            if reasoning_text:
                yield {"type": "reasoning", "text": reasoning_text}
            if content_text:
                yield {"type": "token", "text": content_text}
            yield {"type": "done", **parsed}
            return
        async with stream_cm as stream:
            async for event in stream:
                ev_type = getattr(event, "type", "")
                if ev_type == "content_block_delta":
                    delta = getattr(event, "delta", None)
                    delta_type = getattr(delta, "type", "")
                    if delta_type == "thinking_delta":
                        thinking_text = _safe_str(delta, "thinking")
                        if thinking_text:
                            yield {"type": "reasoning", "text": thinking_text}
                    elif delta_type == "text_delta":
                        text_piece = _safe_str(delta, "text")
                        if text_piece:
                            yield {"type": "token", "text": text_piece}
            final_msg = await stream.get_final_message()
        parsed = self._parse_message_response(final_msg, streaming=True, model=model)
        yield {"type": "done", **parsed}

    def _build_request_kwargs(
        self,
        model: str,
        messages: list[dict[str, Any]],
        temperature: float | None,
        system_prompt: str = "",
        thinking: str = "auto",
        thinking_effort: str | None = None,
        thinking_budget: int | None = None,
        max_tokens: int | None = None,
        tools: list[dict[str, Any]] | None = None,
        tool_choice: Any = None,
        top_p: float | None = None,
        extra_body: dict[str, Any] | None = None,
        **_: Any,
    ) -> dict[str, Any]:
        sys_text, anth_messages = _translate_to_anthropic_messages(messages, system_prompt)
        req: dict[str, Any] = {
            "model": model,
            "messages": anth_messages,
            "max_tokens": max_tokens or 4096,
        }
        if sys_text:
            req["system"] = sys_text
        if top_p is not None:
            req["top_p"] = top_p

        if thinking == "off":
            req["thinking"] = {"type": "disabled"}
            if temperature is not None:
                req["temperature"] = temperature
        elif thinking == "on" or thinking_effort is not None or thinking_budget is not None:
            budget = thinking_budget or _EFFORT_TO_BUDGET.get(thinking_effort or "medium", 8192)
            req["thinking"] = {"type": "enabled", "budget_tokens": budget}
            if req["max_tokens"] <= budget:
                req["max_tokens"] = budget + 4096
            # Anthropic forbids non-1 temperature when extended thinking is active
        elif temperature is not None:
            req["temperature"] = temperature

        if tools:
            anth_tools = _translate_tools_to_anthropic(tools)
            if anth_tools:
                req["tools"] = anth_tools
                anth_choice = _translate_tool_choice_to_anthropic(tool_choice)
                if anth_choice is not None:
                    req["tool_choice"] = anth_choice

        if extra_body:
            req["extra_body"] = extra_body

        return req

    def _parse_message_response(self, resp: Any, streaming: bool = False, model: str = "") -> dict[str, Any]:
        text_parts: list[str] = []
        reasoning_parts: list[str] = []
        tool_calls: list[dict[str, Any]] = []
        raw_blocks: list[dict[str, Any]] = []

        for block in getattr(resp, "content", []) or []:
            btype = _safe_str(block, "type")
            if btype == "text":
                t = _safe_str(block, "text")
                if t:
                    text_parts.append(t)
                    raw_blocks.append({"type": "text", "text": t})
            elif btype == "thinking":
                th = _safe_str(block, "thinking")
                sig = _safe_str(block, "signature")
                if th:
                    reasoning_parts.append(th)
                blk_dict: dict[str, Any] = {"type": "thinking", "thinking": th}
                if sig:
                    blk_dict["signature"] = sig
                raw_blocks.append(blk_dict)
            elif btype == "redacted_thinking":
                data = _safe_str(block, "data")
                raw_blocks.append({"type": "redacted_thinking", "data": data})
            elif btype == "tool_use":
                tc_id = _safe_str(block, "id") or f"toolu_{len(tool_calls)}"
                tc_name = _safe_str(block, "name")
                tc_input = block.get("input") if isinstance(block, dict) else getattr(block, "input", {})
                if not isinstance(tc_input, dict):
                    tc_input = {}
                tool_calls.append(
                    {
                        "id": tc_id,
                        "type": "function",
                        "function": {
                            "name": tc_name,
                            "arguments": json.dumps(tc_input, ensure_ascii=False),
                        },
                    }
                )
                raw_blocks.append({"type": "tool_use", "id": tc_id, "name": tc_name, "input": tc_input})

        content = "".join(text_parts)
        reasoning = "".join(reasoning_parts)
        stop_reason = _safe_str(resp, "stop_reason")
        finish_reason = _normalize_finish_reason(
            "tool_calls" if stop_reason == "tool_use" else (stop_reason or "stop"), tool_calls
        )
        usage = _extract_usage_dict(getattr(resp, "usage", None), self._provider_name, streaming=streaming)
        return _build_llm_output(
            content=content,
            reasoning=reasoning,
            tool_calls=tool_calls,
            finish_reason=finish_reason,
            usage=usage,
            provider=self._provider_name,
            model=model,
            anthropic_blocks=raw_blocks if (tool_calls and reasoning_parts) else None,
        )

    async def close(self) -> None:
        close_fn = getattr(self._client, "close", None)
        if callable(close_fn):
            res = close_fn()
            if inspect.isawaitable(res):
                await res


def _get_llm_config():
    """Lazy import config to avoid circular dependency."""
    from agenarc.config import get_config

    return get_config()


def _normalize_error(exc: Exception) -> dict[str, Any]:
    """Convert exception to structured error dict with type classification."""
    exc_str = str(exc)
    exc_type = type(exc).__name__.lower()

    # Classify error type and retryability
    if "api_key" in exc_str.lower() or "auth" in exc_str.lower():
        error_type = "auth_error"
        retryable = False
    elif "rate limit" in exc_str.lower() or "429" in exc_str:
        error_type = "rate_limit"
        retryable = True
    elif "timeout" in exc_str.lower() or "timed out" in exc_str.lower():
        error_type = "timeout"
        retryable = True
    elif "connection" in exc_str.lower() or "network" in exc_str.lower():
        error_type = "connection_error"
        retryable = True
    elif "import" in exc_type or "modulenotfound" in exc_type:
        error_type = "import_error"
        retryable = False
    else:
        error_type = "api_error"
        retryable = True

    return {
        "type": error_type,
        "message": exc_str,
        "retryable": retryable,
    }


class LLM_Task_Operator(IOperator):
    """
    LLM Task operator - execute LLM inference.

    Calls a language model API with the provided messages list and parameters.
    Supports streaming responses, provider fallback, tool calling (for explicit
    graph orchestration), thinking on/off, and thinking effort controls.

    Inputs:
        messages: List of conversation messages [{"role": "user", "content": "..."}]
        tools: Optional list of tool definitions/specs (overrides node config.tools)

    Outputs:
        message: Structured assistant message dict (destructure: .content,
                 .reasoning, .tool_calls)
        response: Full structured response object (content, reasoning,
                  tool_calls, message, finish_reason, usage)
        error: Structured error info (if failed)

    Config:
        model: Model name (e.g., "deepseek-chat")
        temperature: Temperature parameter
        max_tokens: Maximum completion tokens
        top_p: Nucleus sampling parameter
        system_prompt: System prompt for the conversation
        stream: Enable streaming responses (default: true)
        providers: List of providers for fallback (default: ["openai", "deepseek"])
        thinking: Thinking mode ("auto" | "on" | "off", or boolean)
        thinking_effort: Reasoning effort ("minimal" | "low" | "medium" | "high" | "xhigh")
        thinking_budget: Token budget for thinking (for Anthropic/Qwen/OpenRouter/Gemini)
        dialect: Optional API dialect override ("auto" | "openai" | "anthropic" | "deepseek" | ...)
        tools: List/dict of tool schemas or plugin/builtin references
        tool_choice: Tool selection mode ("auto" | "none" | "required" | {"type": "function", ...})
        parallel_tool_calls: Allow parallel tool calls (bool)
        response_format: Structured output format dict
        extra_body: Extra JSON fields merged into provider request
    """

    def __init__(self):
        self._clients: dict[str, Any] = {}

    @property
    def name(self) -> str:
        return "builtin.llm_task"

    @property
    def description(self) -> str:
        return "Execute LLM inference task"

    @property
    def version(self) -> str:
        return "2.0.0"

    def get_input_ports(self) -> list[Port]:
        return [
            Port(name="messages", type="array", description="Conversation messages list", default=[]),
            Port(name="tools", type="array", description="Optional dynamic tool definitions", default=None),
        ]

    def get_output_ports(self) -> list[Port]:
        return [
            Port(
                name="message",
                type="object",
                description="Assistant message (.content, .reasoning, .tool_calls)",
            ),
            Port(name="response", type="object", description="Full structured LLM response"),
            Port(name="error", type="object", description="Error info if request failed"),
        ]

    def _get_client(self, provider: str = None, base_url: str = None, api_key: str = None):
        """Get or create the OpenAI-compatible AsyncOpenAI client."""
        try:
            from openai import AsyncOpenAI

            config = _get_llm_config()

            if not base_url:
                if provider:
                    provider_config = config.get_provider_config(provider)
                    base_url = provider_config.get("base_url")
                    api_key = api_key or provider_config.get("api_key")
                else:
                    base_url = config.get_openai_base_url()
                    api_key = config.get_openai_api_key()

            api_key = api_key or ""

            client_key = f"openai:{base_url}:{api_key[:8] if api_key else ''}"
            if client_key not in self._clients:
                self._clients[client_key] = AsyncOpenAI(
                    api_key=api_key,
                    base_url=base_url,
                )

            return self._clients[client_key]
        except ImportError as e:
            raise ImportError("OpenAI library not installed. Install with: pip install openai") from e

    def _get_anthropic_client(self, api_key: str):
        """Get or create a cached AsyncAnthropic client."""
        try:
            from anthropic import AsyncAnthropic
        except ImportError:
            return None

        api_key = api_key or ""
        client_key = f"anthropic:{api_key[:8] if api_key else ''}"
        if client_key not in self._clients:
            self._clients[client_key] = AsyncAnthropic(api_key=api_key)
        return self._clients[client_key]

    def _get_provider_order(self, node_config: dict[str, Any]) -> list[str]:
        """Get ordered list of providers to try (node config overrides global)."""
        if "providers" in node_config:
            return node_config["providers"]
        if "provider" in node_config:
            return [node_config["provider"]]
        _get_llm_config()
        return ["openai", "deepseek"]

    async def _stream_response(
        self, client, model: str, messages: list[dict], temperature: float, **kwargs: Any
    ) -> AsyncIterator[str]:
        """Yield response chunks via streaming (delegates to OpenAICompatibleProvider)."""
        adapter = OpenAICompatibleProvider(client)
        async for chunk in adapter.stream(model, messages, temperature, **kwargs):
            yield chunk

    async def execute(self, inputs: dict[str, Any], context: ExecutionContext) -> dict[str, Any]:
        """
        Execute LLM inference with streaming, tool calling, thinking control, and provider fallback.
        """
        if context.get("_dry_run"):
            out = _build_llm_output(content="", finish_reason="stop")
            out["message"] = None
            out["response"]["message"] = None
            return out

        config = _get_llm_config()
        messages = inputs.get("messages", [])
        node_config = context.get("_node_config", {})

        stream_enabled = bool(node_config.get("stream", True))
        providers = self._get_provider_order(node_config)
        configured_model = node_config.get("model") or context.get("_llm_model")
        system_prompt = node_config.get("system_prompt", "")
        raise_on_error = bool(node_config.get("raise_on_error", False))
        on_token_chunk = context.get("_on_token_chunk")
        on_reasoning_chunk = context.get("_on_reasoning_chunk")

        if not messages:
            err = {"type": "validation_error", "message": "Empty messages list", "retryable": False}
            out = _build_llm_output(content="", finish_reason="error")
            out["response"]["error"] = err
            out["error"] = err
            return out

        # Resolve tools from input port or node config
        tools_spec = inputs.get("tools")
        if tools_spec is None or tools_spec == "":
            tools_spec = node_config.get("tools")
            if tools_spec is None or tools_spec == "":
                tools_spec = node_config.get("tool_schema") or node_config.get("tool_schemas")
        resolved_tools = resolve_tool_schemas(
            tools_spec,
            plugin_manager=context.get("_plugin_manager"),
            operator_registry=context.get("_operator_registry"),
        )

        # Build base API messages
        base_api_messages: list[dict[str, Any]] = []
        if system_prompt:
            base_api_messages.append({"role": "system", "content": system_prompt})
        base_api_messages.extend(messages)

        last_error: Exception | None = None
        for provider in providers:
            try:
                provider_config = config.get_provider_config(provider)
                if not provider_config:
                    continue

                base_url = provider_config.get("base_url")
                api_key = provider_config.get("api_key", "")
                effective_model = configured_model or provider_config.get("default_model")
                if not effective_model:
                    continue

                # Resolve temperature with explicitness tracking
                raw_temp = node_config.get("temperature")
                explicit_temp = raw_temp is not None
                if raw_temp is None:
                    raw_temp = context.get("_llm_temperature")
                    explicit_temp = explicit_temp or (raw_temp is not None)
                if raw_temp is None:
                    raw_temp = provider_config.get("temperature")
                    if raw_temp is None:
                        raw_temp = provider_config.get("default_temperature")
                    explicit_temp = explicit_temp or (raw_temp is not None)
                temperature = float(raw_temp) if raw_temp is not None else config.get_openai_temperature()

                # Resolve modern inference parameters (node_config > context > provider_config)
                raw_thinking = node_config.get("thinking")
                if raw_thinking is None:
                    raw_thinking = context.get("_llm_thinking")
                if raw_thinking is None:
                    raw_thinking = provider_config.get("thinking")
                raw_thinking_str = str(raw_thinking).strip().lower() if isinstance(raw_thinking, str) else ""
                thinking = _normalize_thinking_mode(raw_thinking)

                raw_effort = (
                    node_config.get("thinking_effort")
                    if node_config.get("thinking_effort") is not None
                    else context.get("_llm_thinking_effort")
                )
                if raw_effort is None:
                    raw_effort = provider_config.get("thinking_effort")
                # Gracefully handle effort shorthand written in `thinking` (e.g. "medium")
                if raw_thinking_str in _EFFORT_LEVELS and raw_thinking_str != "none":
                    thinking = "on"
                    if raw_effort is None:
                        raw_effort = raw_thinking_str
                thinking_effort = _normalize_thinking_effort(raw_effort)
                if thinking_effort == "none" and thinking == "auto":
                    thinking = "off"

                thinking_budget = _coerce_int(
                    node_config.get("thinking_budget")
                    if node_config.get("thinking_budget") is not None
                    else (
                        context.get("_llm_thinking_budget")
                        if context.get("_llm_thinking_budget") is not None
                        else provider_config.get("thinking_budget")
                    )
                )

                max_tokens = _coerce_int(
                    node_config.get("max_tokens")
                    if node_config.get("max_tokens") is not None
                    else provider_config.get("max_tokens")
                )

                raw_top_p = node_config.get("top_p")
                top_p = float(raw_top_p) if raw_top_p is not None else None

                dialect = _infer_dialect(
                    provider,
                    base_url,
                    effective_model,
                    explicit=node_config.get("dialect") or provider_config.get("dialect"),
                )

                # Merge provider & node extra_body
                extra_body: dict[str, Any] = {}
                if isinstance(provider_config.get("extra_body"), dict):
                    extra_body = _deep_merge_dicts(extra_body, provider_config["extra_body"])
                if isinstance(node_config.get("extra_body"), dict):
                    extra_body = _deep_merge_dicts(extra_body, node_config["extra_body"])

                tool_choice = node_config.get("tool_choice")
                parallel_tool_calls = node_config.get("parallel_tool_calls")
                response_format = _normalize_response_format(node_config.get("response_format"))

                if provider == "anthropic" and not base_url:
                    anth_client = self._get_anthropic_client(api_key)
                    if anth_client is not None:
                        anth_provider = AnthropicProvider(anth_client, provider_name="anthropic")
                        anth_kwargs: dict[str, Any] = {
                            "system_prompt": system_prompt,
                            "thinking": thinking,
                            "thinking_effort": thinking_effort,
                            "thinking_budget": thinking_budget,
                            "max_tokens": max_tokens,
                            "top_p": top_p,
                            "tools": resolved_tools or None,
                            "tool_choice": tool_choice,
                            "extra_body": extra_body or None,
                        }
                        if stream_enabled:
                            return await self._collect_stream(
                                anth_provider,
                                effective_model,
                                messages,
                                temperature,
                                on_token_chunk=on_token_chunk,
                                on_reasoning_chunk=on_reasoning_chunk,
                                **anth_kwargs,
                            )
                        return await anth_provider.complete_rich(
                            effective_model, messages, temperature=temperature, **anth_kwargs
                        )

                client = self._get_client(provider=provider, base_url=base_url, api_key=api_key)
                adapter = OpenAICompatibleProvider(client, provider_name=provider)

                req_kwargs: dict[str, Any] = {}
                if max_tokens is not None:
                    req_kwargs["max_tokens"] = max_tokens
                if top_p is not None:
                    req_kwargs["top_p"] = top_p
                if response_format is not None:
                    req_kwargs["response_format"] = response_format
                if resolved_tools:
                    req_kwargs["tools"] = resolved_tools
                    if tool_choice is not None:
                        req_kwargs["tool_choice"] = tool_choice
                    if parallel_tool_calls is not None:
                        req_kwargs["parallel_tool_calls"] = bool(parallel_tool_calls)
                # Let thinking handler inspect/adjust temperature and extra_body (preserving user overrides)
                temp_holder: dict[str, Any] = {"temperature": temperature}
                if extra_body:
                    temp_holder["extra_body"] = extra_body
                _apply_openai_thinking_options(
                    temp_holder,
                    dialect=dialect,
                    model=effective_model,
                    thinking=thinking,
                    thinking_effort=thinking_effort,
                    thinking_budget=thinking_budget,
                    explicit_temperature=explicit_temp,
                )
                effective_temp: float | None = temp_holder.pop("temperature", None)
                if "reasoning_effort" in temp_holder:
                    req_kwargs["reasoning_effort"] = temp_holder["reasoning_effort"]
                if "extra_body" in temp_holder:
                    req_kwargs["extra_body"] = temp_holder["extra_body"]

                resolved_extra = req_kwargs.get("extra_body")
                resolved_thinking = resolved_extra.get("thinking") if isinstance(resolved_extra, dict) else None
                thinking_enabled = (
                    isinstance(resolved_thinking, dict) and resolved_thinking.get("type") == "enabled"
                ) or (dialect == "deepseek" and thinking != "off" and "reasoner" in effective_model.lower())
                api_messages = _prepare_openai_messages(
                    base_api_messages,
                    dialect=dialect,
                    thinking_enabled=thinking_enabled,
                )

                oc_headers = _opencode_headers(
                    provider,
                    base_url,
                    session_id=getattr(context, "session_id", None),
                    execution_id=getattr(context, "execution_id", None),
                )
                if oc_headers:
                    merged_headers = dict(req_kwargs.get("extra_headers") or {})
                    for hk, hv in oc_headers.items():
                        merged_headers.setdefault(hk, hv)
                    req_kwargs["extra_headers"] = merged_headers

                if stream_enabled:
                    return await self._collect_stream(
                        adapter,
                        effective_model,
                        api_messages,
                        effective_temp,
                        on_token_chunk=on_token_chunk,
                        on_reasoning_chunk=on_reasoning_chunk,
                        **req_kwargs,
                    )
                return await adapter.complete_rich(
                    effective_model, api_messages, temperature=effective_temp, **req_kwargs
                )

            except Exception as e:
                last_error = e
                continue

        error_info = (
            _normalize_error(last_error)
            if last_error
            else {
                "type": "unknown_error",
                "message": "All providers failed",
                "retryable": False,
            }
        )

        if raise_on_error:
            raise RuntimeError(error_info["message"]) from last_error

        out = _build_llm_output(content="", finish_reason="error")
        out["response"]["error"] = error_info
        out["error"] = error_info
        return out

    async def _collect_stream(
        self,
        provider_adapter: ILLMProvider,
        model: str,
        messages: list[dict[str, Any]],
        temperature: float | None,
        on_token_chunk: Any = None,
        on_reasoning_chunk: Any = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        """Consume stream_rich events, dispatching token/reasoning hooks and returning final output dict."""
        final_result: dict[str, Any] | None = None
        async for ev in provider_adapter.stream_rich(model, messages, temperature=temperature, **kwargs):
            ev_type = ev.get("type")
            if ev_type == "token":
                if callable(on_token_chunk):
                    res = on_token_chunk(ev["text"])
                    if inspect.isawaitable(res):
                        await res
            elif ev_type == "reasoning":
                if callable(on_reasoning_chunk):
                    res = on_reasoning_chunk(ev["text"])
                    if inspect.isawaitable(res):
                        await res
            elif ev_type == "done":
                final_result = {k: v for k, v in ev.items() if k != "type"}

        if final_result is not None:
            return final_result
        return _build_llm_output(content="", model=model, usage={"streaming": True})

    async def _execute_anthropic(
        self,
        api_key: str,
        model: str,
        system_prompt: str,
        messages: list[dict[str, Any]],
        temperature: float,
        stream_enabled: bool,
        on_token_chunk: Any = None,
        on_reasoning_chunk: Any = None,
        **kwargs: Any,
    ) -> dict[str, Any] | None:
        """Backward-compatible wrapper around AnthropicProvider."""
        client = self._get_anthropic_client(api_key)
        if client is None:
            return None
        adapter = AnthropicProvider(client)
        if stream_enabled:
            return await self._collect_stream(
                adapter,
                model,
                messages,
                temperature,
                on_token_chunk=on_token_chunk,
                on_reasoning_chunk=on_reasoning_chunk,
                system_prompt=system_prompt,
                **kwargs,
            )
        return await adapter.complete_rich(
            model, messages, temperature=temperature, system_prompt=system_prompt, **kwargs
        )

    async def cleanup(self) -> None:
        """Close all cached LLM clients."""
        for client in self._clients.values():
            close_fn = getattr(client, "close", None)
            if callable(close_fn):
                res = close_fn()
                if inspect.isawaitable(res):
                    await res
        self._clients.clear()

    async def validate(self, inputs: dict[str, Any]) -> bool:
        """Validate inputs before execution."""
        return "messages" in inputs
