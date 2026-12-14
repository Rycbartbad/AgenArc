"""Unit tests for config.py."""

import os
from pathlib import Path
from unittest.mock import patch


class TestConfig:
    """Tests for Config class."""

    def test_config_singleton(self):
        """Test Config singleton pattern."""
        from agenarc.config import Config

        # Reset singleton for test
        Config._instance = None

        c1 = Config.get_instance()
        c2 = Config.get_instance()
        assert c1 is c2

    def test_get_instance_creates_instance(self):
        """Test get_instance creates instance if none exists."""
        from agenarc.config import Config

        # Reset singleton for test
        Config._instance = None

        instance = Config.get_instance()
        assert instance is not None
        assert isinstance(instance, Config)

    def test_config_get_with_default(self):
        """Test Config.get with default value."""
        from agenarc.config import Config

        # Reset singleton for test
        Config._instance = None

        config = Config()
        config._config = {}

        assert config.get("nonexistent") is None
        assert config.get("nonexistent", "default") == "default"

    def test_config_get_nested(self):
        """Test Config.get with nested keys."""
        from agenarc.config import Config

        # Reset singleton for test
        Config._instance = None

        config = Config()
        config._config = {"level1": {"level2": {"value": 42}}}

        assert config.get("level1.level2.value") == 42

    def test_config_get_nested_missing(self):
        """Test Config.get with missing nested keys."""
        from agenarc.config import Config

        # Reset singleton for test
        Config._instance = None

        config = Config()
        config._config = {"level1": {}}

        assert config.get("level1.level2.value") is None

    def test_get_openai_api_key_from_config(self):
        """Test getting OpenAI API key from config."""
        from agenarc.config import Config

        # Reset singleton for test
        Config._instance = None

        config = Config()
        config._config = {"openai": {"api_key": "test-key-123"}}

        assert config.get_openai_api_key() == "test-key-123"

    def test_get_openai_api_key_from_env(self):
        """Test getting OpenAI API key from environment."""
        from agenarc.config import Config

        # Reset singleton for test
        Config._instance = None

        config = Config()
        config._config = {"openai": {}}

        with patch.dict(os.environ, {"AGENARC_OPENAI_API_KEY": "env-key"}):
            config._apply_env_overrides()
            assert config.get_openai_api_key() == "env-key"

    def test_get_openai_base_url(self):
        """Test getting OpenAI base URL."""
        from agenarc.config import Config

        # Reset singleton for test
        Config._instance = None

        config = Config()
        config._config = {"openai": {"base_url": "https://custom.api.com"}}

        assert config.get_openai_base_url() == "https://custom.api.com"

    def test_get_openai_model_default(self):
        """Test getting default OpenAI model."""
        from agenarc.config import Config

        # Reset singleton for test
        Config._instance = None

        config = Config()
        config._config = {}

        assert config.get_openai_model() == "gpt-4"

    def test_get_openai_model_custom(self):
        """Test getting custom OpenAI model."""
        from agenarc.config import Config

        # Reset singleton for test
        Config._instance = None

        config = Config()
        config._config = {"openai": {"default_model": "gpt-3.5-turbo"}}

        assert config.get_openai_model() == "gpt-3.5-turbo"

    def test_get_openai_temperature(self):
        """Test getting OpenAI temperature."""
        from agenarc.config import Config

        # Reset singleton for test
        Config._instance = None

        config = Config()
        config._config = {"openai": {"default_temperature": 0.9}}

        assert config.get_openai_temperature() == 0.9

    def test_get_anthropic_api_key(self):
        """Test getting Anthropic API key."""
        from agenarc.config import Config

        # Reset singleton for test
        Config._instance = None

        config = Config()
        config._config = {"anthropic": {"api_key": "anthropic-key"}}

        assert config.get_anthropic_api_key() == "anthropic-key"

    def test_get_anthropic_model_default(self):
        """Test getting default Anthropic model."""
        from agenarc.config import Config

        # Reset singleton for test
        Config._instance = None

        config = Config()
        config._config = {}

        assert config.get_anthropic_model() == "claude-3-sonnet-20240229"

    def test_get_checkpoint_dir_default(self):
        """Test getting default checkpoint directory."""
        from agenarc.config import Config

        # Reset singleton for test
        Config._instance = None

        config = Config()
        config._config = {}

        checkpoint_dir = config.get_checkpoint_dir()
        # On Windows, ~ expands to the user home directory
        assert ".agenarc" in str(checkpoint_dir)
        assert "checkpoints" in str(checkpoint_dir)

    def test_get_checkpoint_dir_custom(self):
        """Test getting custom checkpoint directory."""
        from agenarc.config import Config

        # Reset singleton for test
        Config._instance = None

        config = Config()
        config._config = {"agent": {"checkpoint_dir": "/custom/path"}}

        assert config.get_checkpoint_dir() == Path("/custom/path")

    def test_get_storage_dir_default(self):
        """Test getting default storage directory."""
        from agenarc.config import Config

        # Reset singleton for test
        Config._instance = None

        config = Config()
        config._config = {}

        storage_dir = config.get_storage_dir()
        # On Windows, ~ expands to the user home directory
        assert ".agenarc" in str(storage_dir)
        assert "storage" in str(storage_dir)

    def test_env_overrides_config(self):
        """Test environment variables override config file."""
        from agenarc.config import Config

        # Reset singleton for test
        Config._instance = None

        config = Config()
        config._config = {"openai": {"api_key": "config-key"}}

        with patch.dict(os.environ, {"AGENARC_OPENAI_API_KEY": "env-key"}):
            config._apply_env_overrides()
            assert config.get_openai_api_key() == "env-key"


class TestGetConfigFunction:
    """Tests for get_config() function."""

    def test_get_config_returns_singleton(self):
        """Test get_config returns the singleton instance."""
        from agenarc.config import Config, get_config

        # Reset singleton for test
        Config._instance = None

        config = get_config()
        assert config is get_config()

    def test_providers_default_model_without_models_list(self):
        """get_provider_config returns default_model even when 'models' list is absent."""
        from agenarc.config import Config

        cfg = Config(
            config_dict={
                "providers": {
                    "deepseek": {
                        "api_key": "sk-ds",
                        "base_url": "https://api.deepseek.com",
                        "default_model": "deepseek-chat",
                    }
                }
            },
            env_overrides=False,
        )
        ds = cfg.get_provider_config("deepseek")
        assert ds["api_key"] == "sk-ds"
        assert ds["default_model"] == "deepseek-chat"

    def test_env_overrides_providers_nested_config(self):
        """AGENARC_{PROVIDER}_API_KEY must override providers.{provider} in config.yaml."""
        from agenarc.config import Config

        with patch.dict(os.environ, {"AGENARC_DEEPSEEK_API_KEY": "env-ds-key"}):
            cfg = Config(
                config_dict={
                    "providers": {
                        "deepseek": {
                            "api_key": "yaml-ds-key",
                            "base_url": "https://api.deepseek.com",
                            "default_model": "deepseek-chat",
                        }
                    }
                },
                env_overrides=True,
            )
            ds = cfg.get_provider_config("deepseek")
            assert ds["api_key"] == "env-ds-key"
            assert ds["default_model"] == "deepseek-chat"

    def test_env_overrides_thinking_and_max_tokens(self):
        """AGENARC_{PROVIDER}_THINKING, _THINKING_EFFORT, _THINKING_BUDGET, _MAX_TOKENS apply cleanly."""
        from agenarc.config import Config

        with patch.dict(
            os.environ,
            {
                "AGENARC_DEEPSEEK_THINKING": "on",
                "AGENARC_OPENAI_THINKING_EFFORT": "high",
                "AGENARC_ANTHROPIC_THINKING_BUDGET": "16384",
                "AGENARC_ANTHROPIC_MAX_TOKENS": "32768",
            },
        ):
            cfg = Config(
                config_dict={
                    "providers": {
                        "deepseek": {
                            "api_key": "k1",
                            "base_url": "https://api.deepseek.com",
                            "default_model": "deepseek-chat",
                        },
                        "openai": {"api_key": "k2", "base_url": "https://api.openai.com/v1", "default_model": "o3"},
                        "anthropic": {"api_key": "k3", "default_model": "claude-sonnet-4-20250514"},
                    }
                },
                env_overrides=True,
            )
            assert cfg.get_provider_config("deepseek")["thinking"] == "on"
            assert cfg.get_provider_config("openai")["thinking_effort"] == "high"
            assert cfg.get_provider_config("anthropic")["thinking_budget"] == "16384"
            assert cfg.get_provider_config("anthropic")["max_tokens"] == "32768"

    def test_list_providers_collects_nested_legacy_and_env(self):
        from agenarc.config import Config

        with patch.dict(os.environ, {"AGENARC_GROQ_API_KEY": "g-key"}):
            cfg = Config(
                config_dict={
                    "providers": {
                        "opencode-go": {
                            "api_key": "oc_sk_123",
                            "base_url": "https://opencode.ai/zen/go/v1",
                            "default_model": "deepseek-v4.1-flash",
                        }
                    },
                    "openai": {"api_key": "oai-key", "default_model": "gpt-4o"},
                    "agent": {"checkpoint_dir": "/tmp/cp"},
                },
                env_overrides=True,
            )
            listed = cfg.list_providers()
            assert list(listed.keys()) == ["opencode-go", "openai", "groq"]
            assert listed["opencode-go"]["default_model"] == "deepseek-v4.1-flash"
            assert listed["groq"]["api_key"] == "g-key"
