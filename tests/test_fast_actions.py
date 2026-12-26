"""Unit tests for fast-path PC actions and browser web-app fallback."""

from __future__ import annotations

from unittest.mock import patch

import pytest

from liteagent.control.fast_actions import resolve_web_url, try_fast_action
from liteagent.control.permissions import reset_emergency_stop, trigger_emergency_stop


def test_resolve_web_url_maps_youtube_and_urls() -> None:
    assert resolve_web_url("youtube") == "https://www.youtube.com"
    assert resolve_web_url("YouTube") == "https://www.youtube.com"
    assert resolve_web_url("github") == "https://github.com"
    assert resolve_web_url("https://example.com") == "https://example.com"
    assert resolve_web_url("example.org") == "https://example.org"
    assert resolve_web_url("notepad") is None


def test_try_fast_action_opens_youtube_in_browser_and_respects_stop(
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LITEAGENT_DATA_DIR", str(tmp_path))
    reset_emergency_stop(tmp_path)

    with patch("liteagent.control.fast_actions.webbrowser.open", return_value=True) as mock_open:
        res = try_fast_action("open youtube on pc")
        assert res is not None
        assert res.tool_name == "launch_application"
        assert "https://www.youtube.com" in res.reply
        mock_open.assert_called_once_with("https://www.youtube.com", new=2)

    status = try_fast_action("pc status")
    assert status is not None
    assert status.tool_name == "get_system_status"
    assert "CPU" in status.reply

    trigger_emergency_stop(tmp_path)
    assert try_fast_action("open youtube") is None
    reset_emergency_stop(tmp_path)
