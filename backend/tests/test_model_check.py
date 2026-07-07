"""Tests for the Claude model-availability check."""

from __future__ import annotations

from unittest.mock import MagicMock, patch


def _models(ids):
    return [MagicMock(id=i) for i in ids]


class TestModelCheck:
    @patch("anthropic.Anthropic")
    @patch("app.services.ai.model_check.settings")
    def test_all_required_present_and_new_surfaced(self, mock_settings, mock_anthropic):
        mock_settings.ANTHROPIC_API_KEY = "k"
        mock_anthropic.return_value.models.list.return_value = _models(
            ["claude-sonnet-4-6", "claude-opus-4-8", "claude-sonnet-5"]
        )
        from app.services.ai.model_check import check_claude_models

        r = check_claude_models()
        assert r["ok"] is True
        assert r["missing"] == []
        assert "claude-sonnet-5" in r["new_models"]  # genuinely new family

    @patch("anthropic.Anthropic")
    @patch("app.services.ai.model_check.settings")
    def test_missing_required_model_flagged(self, mock_settings, mock_anthropic):
        mock_settings.ANTHROPIC_API_KEY = "k"
        mock_anthropic.return_value.models.list.return_value = _models(["claude-opus-4-8"])
        from app.services.ai.model_check import check_claude_models

        r = check_claude_models()
        assert r["ok"] is False
        assert "claude-sonnet-4-6" in r["missing"]

    @patch("anthropic.Anthropic")
    @patch("app.services.ai.model_check.settings")
    def test_dated_variant_of_known_is_not_new(self, mock_settings, mock_anthropic):
        mock_settings.ANTHROPIC_API_KEY = "k"
        mock_anthropic.return_value.models.list.return_value = _models(
            ["claude-sonnet-4-6", "claude-haiku-4-5-20251001"]
        )
        from app.services.ai.model_check import check_claude_models

        assert check_claude_models()["new_models"] == []

    @patch("app.services.ai.model_check.settings")
    def test_no_api_key_reports_error_not_crash(self, mock_settings):
        mock_settings.ANTHROPIC_API_KEY = ""
        from app.services.ai.model_check import check_claude_models

        r = check_claude_models()
        assert r["ok"] is None
        assert "ANTHROPIC_API_KEY" in r["error"]

    @patch("anthropic.Anthropic")
    @patch("app.services.ai.model_check.settings")
    def test_api_failure_is_swallowed(self, mock_settings, mock_anthropic):
        mock_settings.ANTHROPIC_API_KEY = "k"
        mock_anthropic.return_value.models.list.side_effect = RuntimeError("boom")
        from app.services.ai.model_check import check_claude_models

        r = check_claude_models()
        assert r["ok"] is None
        assert "boom" in r["error"]
