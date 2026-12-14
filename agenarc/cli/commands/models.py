"""
Command: models — List configured LLM providers and fetch available models.
"""

from __future__ import annotations

import json

from agenarc.cli.style import bold, cyan, dim, print_header, print_kv, print_section, yellow
from agenarc.config import get_config
from agenarc.operators.llm import fetch_provider_models


def command_models(provider: str | None = None, *, as_json: bool = False) -> int:
    """List configured providers or fetch models for the specified/all configured providers."""
    cfg = get_config()
    configured = cfg.list_providers()

    targets = [provider] if provider else list(configured.keys())
    if not targets:
        if as_json:
            print(json.dumps({"providers": []}, ensure_ascii=False, indent=2))
            return 0
        print(yellow("No providers configured in ~/.agenarc/config.yaml. Run `agenarc init` first."))
        return 0

    results = [fetch_provider_models(name, config=cfg) for name in targets]

    if as_json:
        payload = results[0] if provider else {"providers": results}
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0

    print()
    print_header("Models", subtitle=f"{len(results)} provider(s)")
    for res in results:
        pname = res["provider"]
        print_section(pname, len(res["models"]))
        if res["baseUrl"]:
            print_kv("Base URL", res["baseUrl"])
        print_kv("Source", res["source"])
        if res["error"] and res["source"] != "remote":
            print_kv("Note", yellow(str(res["error"])))
        default_m = res["defaultModel"]
        for entry in res["details"]:
            mid = entry["id"]
            tag_parts = []
            if mid == default_m:
                tag_parts.append("default")
            if entry.get("type") and entry["type"] != "chat":
                tag_parts.append(str(entry["type"]))
            if entry.get("name") and entry["name"] != mid:
                tag_parts.append(str(entry["name"]))
            suffix = f"  {dim('(' + ', '.join(tag_parts) + ')')}" if tag_parts else ""
            marker = cyan("*") if mid == default_m else " "
            print(f"  {marker} {bold(mid) if mid == default_m else mid}{suffix}")
    print()
    return 0
