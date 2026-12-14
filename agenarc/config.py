"""
Configuration Management

Loads configuration from config.yaml and environment variables.
API keys take precedence over config file values.
"""

import os
import threading
from pathlib import Path
from typing import Any, Optional

try:
    import yaml

    YAML_AVAILABLE = True
except ImportError:
    YAML_AVAILABLE = False


class Config:
    """
    Configuration manager for AgenArc.

    Loads from:
    1. config.yaml in user home or project root (if exists)
    2. Environment variables (take precedence, opt-in via env_overrides=True)

    Environment variable pattern:
    - AGENARC_OPENAI_API_KEY
    - AGENARC_ANTHROPIC_API_KEY
    - AGENARC_OPENAI_MODEL
    - etc.

    Not a strict singleton: tests can construct independent instances
    by passing config_dict and env_overrides=False.
    """

    _instance: Optional["Config"] = None

    def __init__(self, config_dict: dict[str, Any] | None = None, env_overrides: bool = True):
        """
        Initialize Config.

        Args:
            config_dict: Pre-populated config dict (for testing). If provided,
                         no file loading occurs and env_overrides defaults to False.
            env_overrides: Whether to apply environment variable overrides.
        """
        self._config: dict[str, Any] = {}
        self._env_overrides: dict[str, dict[str, Any]] = {}
        if config_dict is not None:
            self._config = config_dict
        else:
            self._load_config()
        if env_overrides:
            self._apply_env_overrides()

    _instance_lock: "threading.Lock | None" = None

    @classmethod
    def get_instance(cls) -> "Config":
        """Get singleton instance with thread safety."""
        if cls._instance is None:
            import threading

            if cls._instance_lock is None:
                cls._instance_lock = threading.Lock()
            with cls._instance_lock:
                if cls._instance is None:
                    cls._instance = Config()
        return cls._instance

    def _load_config(self) -> None:
        """Load configuration from file and environment."""
        # Try to load from config.yaml
        config_path = self._find_config_file()
        if config_path and YAML_AVAILABLE:
            try:
                with open(config_path, encoding="utf-8") as f:
                    self._config = yaml.safe_load(f) or {}
            except (yaml.YAMLError, OSError):
                self._config = {}

    def _find_config_file(self) -> Path | None:
        """Find config.yaml in ~/.agenarc/ or project root."""
        # ~/.agenarc/config.yaml (preferred, user-level)
        user_config = Path("~/.agenarc/config.yaml").expanduser()
        if user_config.exists():
            return user_config

        # config.yaml in project root (legacy)
        current = Path(__file__).parent.parent
        config_path = current / "config.yaml"
        if config_path.exists():
            return config_path

        return None

    def _apply_env_overrides(self) -> None:
        """Apply environment variable overrides."""
        # Generic provider pattern:
        # AGENARC_{NAME}_API_KEY, AGENARC_{NAME}_BASE_URL, AGENARC_{NAME}_MODEL,
        # AGENARC_{NAME}_MAX_TOKENS, AGENARC_{NAME}_THINKING, AGENARC_{NAME}_THINKING_EFFORT,
        # AGENARC_{NAME}_THINKING_BUDGET, AGENARC_{NAME}_DIALECT
        _suffix_map = {
            "api_key": "api_key",
            "base_url": "base_url",
            "model": "default_model",
            "max_tokens": "max_tokens",
            "thinking": "thinking",
            "thinking_effort": "thinking_effort",
            "thinking_budget": "thinking_budget",
            "dialect": "dialect",
        }
        # Match longest suffix first so "thinking_effort" does not get shadowed by shorter suffixes
        _ordered_suffixes = sorted(_suffix_map.items(), key=lambda item: len(item[0]), reverse=True)
        for var_name, val in os.environ.items():
            if var_name.startswith("AGENARC_"):
                var_lower = var_name[len("AGENARC_") :].lower()
                parts = var_lower.split("_")
                for suffix, config_key in _ordered_suffixes:
                    suffix_parts = suffix.split("_")
                    if len(parts) >= len(suffix_parts) and parts[-len(suffix_parts) :] == suffix_parts:
                        provider = "_".join(parts[: -len(suffix_parts)])
                        if provider:
                            self._config.setdefault(provider, {})[config_key] = val
                            self._env_overrides.setdefault(provider, {})[config_key] = val
                        break

        # General
        if os.environ.get("AGENARC_CHECKPOINT_DIR"):
            self._config.setdefault("agent", {})["checkpoint_dir"] = os.environ["AGENARC_CHECKPOINT_DIR"]

    def get(self, key: str, default: Any = None) -> Any:
        """
        Get configuration value by dot-notation key.

        Args:
            key: Dot-notation key, e.g., "openai.api_key"
            default: Default value if key not found

        Returns:
            Configuration value
        """
        keys = key.split(".")
        value: Any = self._config

        for k in keys:
            if isinstance(value, dict):
                value = value.get(k)
                if value is None:
                    return default
            else:
                return default

        return value if value is not None else default

    def get_openai_api_key(self) -> str | None:
        """Get OpenAI API key."""
        return self.get("openai.api_key") or os.environ.get("OPENAI_API_KEY")

    def get_openai_base_url(self) -> str | None:
        """Get OpenAI base URL."""
        return self.get("openai.base_url") or os.environ.get("OPENAI_BASE_URL")

    def get_openai_model(self) -> str:
        """Get default OpenAI model."""
        return self.get("openai.default_model", "gpt-4")

    def get_openai_temperature(self) -> float:
        """Get default OpenAI temperature."""
        return float(self.get("openai.default_temperature", 0.7))

    def get_anthropic_api_key(self) -> str | None:
        """Get Anthropic API key."""
        return self.get("anthropic.api_key") or os.environ.get("ANTHROPIC_API_KEY")

    def get_anthropic_model(self) -> str:
        """Get default Anthropic model."""
        return self.get("anthropic.default_model", "claude-3-sonnet-20240229")

    def get_provider_config(self, provider: str) -> dict[str, Any]:
        """
        Get configuration for a specific provider.

        Args:
            provider: Provider name (e.g., "deepseek", "openrouter", "anthropic")

        Returns:
            Dict with api_key, base_url, and default_model
        """
        env_provider = self._env_overrides.get(provider, {})

        # First check top-level provider config
        provider_config = self.get(f"providers.{provider}", {})
        extra_keys = (
            "temperature",
            "default_temperature",
            "max_tokens",
            "thinking",
            "thinking_effort",
            "thinking_budget",
            "dialect",
            "extra_body",
        )
        if provider_config:
            models = provider_config.get("models") or []
            default_model = provider_config.get("default_model") or (models[0] if models else "")
            result: dict[str, Any] = {
                "api_key": provider_config.get("api_key"),
                "base_url": provider_config.get("base_url"),
                "default_model": default_model,
            }
            for k in extra_keys:
                if k in provider_config and provider_config[k] is not None:
                    result[k] = provider_config[k]
            for k, v in env_provider.items():
                if v is not None:
                    result[k] = v
            return result

        # Fallback to legacy top-level config
        legacy_config = self.get(provider, {})
        if legacy_config or env_provider:
            result = {
                "api_key": legacy_config.get("api_key"),
                "base_url": legacy_config.get("base_url"),
                "default_model": legacy_config.get("default_model"),
            }
            for k in extra_keys:
                if k in legacy_config and legacy_config[k] is not None:
                    result[k] = legacy_config[k]
            for k, v in env_provider.items():
                if v is not None:
                    result[k] = v
            return result

        return {"api_key": None, "base_url": None, "default_model": None}

    def list_providers(self) -> dict[str, dict[str, Any]]:
        """Return all configured providers merged with environment overrides."""
        names: list[str] = []
        seen: set[str] = set()

        def _add(name: str) -> None:
            if name and name not in seen:
                seen.add(name)
                names.append(name)

        providers_block = self._config.get("providers")
        if isinstance(providers_block, dict):
            for k in providers_block:
                _add(str(k))

        for k, v in self._config.items():
            if k in ("providers", "agent", "memory") or not isinstance(v, dict):
                continue
            if any(field in v for field in ("api_key", "base_url", "default_model", "models")):
                _add(str(k))

        for k in self._env_overrides:
            _add(str(k))

        return {name: self.get_provider_config(name) for name in names}

    def get_default_provider(self) -> str:
        """Get default provider name."""
        return self.get("default_provider", "openai")

    def get_checkpoint_dir(self) -> Path:
        """Get checkpoint directory."""
        path = self.get("agent.checkpoint_dir", "~/.agenarc/checkpoints")
        return Path(path).expanduser()

    def get_storage_dir(self) -> Path:
        """Get storage directory."""
        path = self.get("agent.storage_dir", "~/.agenarc/storage")
        return Path(path).expanduser()


def get_config() -> Config:
    """Get configuration singleton."""
    return Config.get_instance()
