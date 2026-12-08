"""
Template Resolver

Resolves {{key}} placeholders and {% %} control flow in strings with values from context.
Supports nested attribute access ({{user.name}}), recursive resolution,
VFS path resolution (agrc://...), and Jinja2-style control flow:

- {% if key %}...{% else %}...{% endif %}
- {% for var in list_key %}...{{ var }}...{% endfor %}
"""

import re
from collections.abc import Callable
from pathlib import Path
from typing import Any


class TemplateError(Exception):
    """Raised when template resolution fails."""

    pass


# ============================================================
# Control Flow Resolution ({% if %}, {% for %})
# ============================================================


def _get_context_value(key: str, context_getter: Callable[[str], Any]) -> Any:
    """Get value from context, handling dot access (shared helper)."""
    key = key.strip()
    if "." in key:
        parts = key.split(".")
        obj = context_getter(parts[0])
        for part in parts[1:]:
            if obj is None:
                return None
            obj = obj.get(part) if isinstance(obj, dict) else getattr(obj, part, None)
        return obj
    return context_getter(key)


def resolve_control_flow(
    text: str,
    context_getter: Callable[[str], Any],
) -> str:
    """
    Resolve {% if %}...{% endif %} and {% for %}...{% endfor %} control blocks.

    This runs BEFORE {{key}} template resolution. Supports:
    - {% if key %}content{% else %}alt{% endif %}
    - {% if key %}content{% endif %}
    - {% for var in list_key %}...{{ var }}...{% endfor %}

    Args:
        text: String with control flow tags
        context_getter: Callable to get context values

    Returns:
        String with control flow blocks resolved to their rendered content.
    """
    if not isinstance(text, str) or ("{%" not in text):
        return text

    # Process for loops first (they may contain if blocks inside)
    text = _resolve_for_loops(text, context_getter)
    # Process if/else blocks
    text = _resolve_if_blocks(text, context_getter)

    return text


def _resolve_if_blocks(text: str, context_getter: Callable[[str], Any]) -> str:
    """Process nested {% if KEY %}...{% else %}...{% endif %} blocks via linear stack parser."""
    tag_re = re.compile(r"\{%\s*(if\s+.+?|else|endif)\s*%\}", re.DOTALL)
    tokens: list[tuple[str, str, int, int]] = []
    for m in tag_re.finditer(text):
        body = m.group(1).strip()
        if body.startswith("if "):
            tokens.append(("if", body[3:].strip(), m.start(), m.end()))
        elif body == "else":
            tokens.append(("else", "", m.start(), m.end()))
        elif body == "endif":
            tokens.append(("endif", "", m.start(), m.end()))

    if not tokens:
        return text

    # Build AST tree of text / if-blocks to handle arbitrary nesting cleanly
    def parse_seq(idx: int, stop_on: set[str]) -> tuple[list[Any], int, str | None]:
        nodes: list[Any] = []
        pos = idx
        while pos < len(tokens):
            kind, arg, start, end = tokens[pos]
            if kind in stop_on:
                return nodes, pos, kind
            if kind == "if":
                # Find text between prev pos and this tag is handled by caller cursor
                raise AssertionError("unreachable")
            pos += 1
        return nodes, pos, None

    # Recursive descent using character cursor + token index
    def eval_range(tok_idx: int, char_start: int, stop_kinds: set[str]) -> tuple[str, int, int, str | None]:
        out: list[str] = []
        cursor = char_start
        while tok_idx < len(tokens):
            kind, arg, start, end = tokens[tok_idx]
            out.append(text[cursor:start])
            if kind in stop_kinds:
                return "".join(out), tok_idx, end, kind
            if kind == "if":
                true_str, tok_idx, after_end, stop_kind = eval_range(tok_idx + 1, end, {"else", "endif"})
                false_str = ""
                if stop_kind == "else":
                    false_str, tok_idx, after_end, stop_kind = eval_range(tok_idx + 1, after_end, {"endif"})
                if stop_kind != "endif":
                    # Unclosed {% if %} — return literal slice safely
                    out.append(text[start:after_end])
                    cursor = after_end
                    continue
                val = _get_context_value(arg, context_getter)
                out.append(true_str if val else false_str)
                cursor = after_end
                tok_idx += 1
            else:
                # Stray tag outside expected context
                out.append(text[start:end])
                cursor = end
                tok_idx += 1
        out.append(text[cursor:])
        return "".join(out), tok_idx, len(text), None

    del parse_seq
    rendered, _, _, _ = eval_range(0, 0, set())
    return rendered


def _resolve_for_loops(text: str, context_getter: Callable[[str], Any]) -> str:
    """Process {% for VAR in LIST_KEY %}...{% endfor %} blocks iteratively."""
    pattern = re.compile(r"\{%\s+for\s+(\w+)\s+in\s+(.+?)\s*%\}(.*?)\{%\s+endfor\s*%\}", re.DOTALL)

    while pattern.search(text):

        def _replace_for(m):
            var_name = m.group(1).strip()
            list_key = m.group(2).strip()
            content = m.group(3)

            items = _get_context_value(list_key, context_getter)
            if items is None:
                return ""
            if isinstance(items, (str, bytes, dict)):
                return ""
            try:
                items = list(items)
            except TypeError:
                return ""

            results = []
            for idx, item in enumerate(items):
                item_text = content
                # Replace {{ var }} and {{var}} with item value
                item_text = item_text.replace("{{ " + var_name + " }}", str(item))
                item_text = item_text.replace("{{" + var_name + "}}", str(item))
                # Loop variables
                item_text = item_text.replace("{{loop.iteration}}", str(idx + 1))
                item_text = item_text.replace("{{ loop.iteration }}", str(idx + 1))
                item_text = item_text.replace("{{loop.current_item}}", str(item))
                item_text = item_text.replace("{{ loop.current_item }}", str(item))
                results.append(item_text)

            return "".join(results)

        text = pattern.sub(_replace_for, text, count=1)

    return text


def resolve_template(
    text: str | Any,
    context_getter: Callable[[str], Any],
    allow_missing: bool = False,
    max_depth: int = 10,
    recursive: bool = True,
) -> str | Any:
    """
    Resolve {{key}} placeholders in text with values from context.

    Template format: {{key}} - resolved from context_getter(key)
    Nested access supported: {{user.name}} -> context_getter("user").name
    Recursive resolution: If resolved value contains more {{...}}, resolution continues.

    Args:
        text: String with {{key}} placeholders (or any non-string value)
        context_getter: Callable that takes a key and returns value from context
        allow_missing: If True, missing keys are replaced with empty string.
                       If False, raises TemplateError.
        max_depth: Maximum recursion depth for nested template resolution.

    Returns:
        String with resolved placeholders. Non-string inputs are returned as-is.

    Examples:
        resolve_template("Hello {{name}}!", lambda k: {"name": "World"}[k])
        # Returns: "Hello World!"

        resolve_template("Model: {{config.model}}", context.get)
        # Returns: "Model: gpt-4" (if config={"model": "gpt-4"})

        # Recursive resolution:
        # context = {"template": "{{name}}", "name": "Alice"}
        resolve_template("Hello {{template}}!", lambda k: context[k])
        # First pass: "{{name}}" -> "Alice"
        # Returns: "Hello Alice!"
    """
    if not isinstance(text, str):
        return text

    # Resolve control flow ({% if %}, {% for %}) before {{key}} placeholders
    text = resolve_control_flow(text, context_getter)

    # Pattern matches {{key}} where key is any characters except }
    pattern = re.compile(r"\{\{([^}]+)\}\}")

    def get_value(key: str) -> Any:
        """Get value from context, handling nested attribute access."""
        return _get_context_value(key, context_getter)

    def replacer(match):
        if max_depth <= 0:
            return match.group(0)  # Return as-is to prevent infinite recursion

        key = match.group(1).strip()

        try:
            value = get_value(key)

            if value is None:
                if allow_missing:
                    return ""
                raise TemplateError(f"Template key not found: {key}")

            # Convert to string for optional recursive template resolution
            resolved = str(value)

            # Pass decremented depth strictly to child recursion so flat siblings do not exhaust depth
            if recursive and "{{" in resolved and "}}" in resolved:
                resolved = resolve_template(
                    resolved,
                    context_getter,
                    allow_missing,
                    max_depth=max_depth - 1,
                    recursive=recursive,
                )

            return resolved

        except (KeyError, AttributeError) as e:
            if allow_missing:
                return ""
            raise TemplateError(f"Template key not found: {key}") from e

    return pattern.sub(replacer, text)


def resolve_template_dict(
    data: dict[str, Any],
    context_getter: Callable[[str], Any],
    allow_missing: bool = False,
    max_depth: int = 10,
    recursive: bool = True,
) -> dict[str, Any]:
    """
    Recursively resolve {{key}} placeholders in a dictionary.

    Only string values are resolved. Other types are preserved.

    Args:
        data: Dictionary with potential {{key}} placeholders
        context_getter: Callable that takes a key and returns value from context
        allow_missing: If True, missing keys are replaced with empty string.
        max_depth: Maximum recursion depth for nested template resolution.
        recursive: Whether resolved values containing {{...}} should be recursively resolved.

    Returns:
        New dictionary with resolved placeholders.
    """
    result = {}
    for key, value in data.items():
        if isinstance(value, str):
            result[key] = resolve_template(value, context_getter, allow_missing, max_depth, recursive=recursive)
        elif isinstance(value, dict):
            result[key] = resolve_template_dict(value, context_getter, allow_missing, max_depth, recursive=recursive)
        elif isinstance(value, list):
            result[key] = [
                resolve_template(item, context_getter, allow_missing, max_depth, recursive=recursive)
                if isinstance(item, str)
                else item
                for item in value
            ]
        else:
            result[key] = value
    return result


def resolve_template_any(
    value: Any,
    context_getter: Callable[[str], Any],
    allow_missing: bool = False,
    max_depth: int = 10,
    recursive: bool = True,
) -> Any:
    """
    Resolve {{key}} placeholders in any value type.

    Args:
        value: Any value (string, dict, list, etc.)
        context_getter: Callable that takes a key and returns value from context
        allow_missing: If True, missing keys are replaced with empty string.
        max_depth: Maximum recursion depth for nested template resolution.
        recursive: Whether resolved values containing {{...}} should be recursively resolved.

    Returns:
        Value with resolved placeholders.
    """
    if isinstance(value, str):
        return resolve_template(value, context_getter, allow_missing, max_depth, recursive=recursive)
    elif isinstance(value, dict):
        return resolve_template_dict(value, context_getter, allow_missing, max_depth, recursive=recursive)
    elif isinstance(value, list):
        return [
            resolve_template_any(item, context_getter, allow_missing, max_depth, recursive=recursive) for item in value
        ]
    else:
        return value


def resolve_vfs_path(
    value: str,
    bundle_path_getter: Callable[[], Path | None],
    permissions: dict[str, str] | None = None,
) -> str:
    """
    Resolve VFS path (agrc://...) to actual file content.

    Args:
        value: String value that might be a VFS path
        bundle_path_getter: Callable returning the bundle Path
        permissions: Optional permissions dict for VFS access

    Returns:
        File content if value is a VFS path, otherwise original value
    """
    if not isinstance(value, str):
        return value

    if not value.startswith("agrc://"):
        return value

    try:
        from pathlib import Path

        from agenarc.vfs.filesystem import VFS, VFSError

        bundle_path = bundle_path_getter()
        if not bundle_path:
            return value

        vfs = VFS(Path(bundle_path), permissions)
        return vfs.read(value)
    except (VFSError, OSError):
        # If VFS resolution fails, return original value
        return value


def resolve_vfs_and_template(
    value: Any,
    context_getter: Callable[[str], Any],
    bundle_path_getter: Callable[[], Any],
    permissions: dict[str, str] | None = None,
    allow_missing: bool = False,
    max_depth: int = 10,
    recursive: bool = True,
) -> Any:
    """
    Resolve VFS paths and {{key}} templates in any value.

    Flow: VFS path -> file content -> control flow & template resolution

    Args:
        value: Any value (string, dict, list, etc.)
        context_getter: Callable that takes a key and returns value from context
        bundle_path_getter: Callable that returns the bundle Path
        permissions: Optional permissions dict for VFS access
        allow_missing: If True, missing template keys are replaced with empty string.
        max_depth: Maximum recursion depth for nested template resolution.
        recursive: Whether resolved values containing {{...}} should be recursively resolved.

    Returns:
        Value with VFS paths resolved to content and templates resolved.
    """
    if isinstance(value, str):
        # First resolve VFS path, then resolve_template handles control flow + placeholders
        value = resolve_vfs_path(value, bundle_path_getter, permissions)
        return resolve_template(value, context_getter, allow_missing, max_depth, recursive=recursive)
    elif isinstance(value, dict):
        # Recursively resolve dict values
        return {
            k: resolve_vfs_and_template(
                v, context_getter, bundle_path_getter, permissions, allow_missing, max_depth, recursive=recursive
            )
            for k, v in value.items()
        }
    elif isinstance(value, list):
        # Recursively resolve list items
        return [
            resolve_vfs_and_template(
                item, context_getter, bundle_path_getter, permissions, allow_missing, max_depth, recursive=recursive
            )
            for item in value
        ]
    else:
        return value
