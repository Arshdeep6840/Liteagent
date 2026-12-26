"""Screen Understanding & GUI mouse/keyboard MCP server (lazy-loaded)."""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from mcp.server.mcpserver import MCPServer

from liteagent.control.permissions import is_emergency_stopped

mcp = MCPServer("screen_gui")


def _screenshots_dir() -> Path:
    data_dir = Path(os.environ.get("LITEAGENT_DATA_DIR", "data")).resolve()
    out = data_dir / "screenshots"
    out.mkdir(parents=True, exist_ok=True)
    return out


def _check_not_stopped() -> None:
    if is_emergency_stopped():
        raise RuntimeError("Blocked: Emergency stop is currently engaged.")


@mcp.tool()
def get_screen_info() -> str:
    """Return screen dimensions and current mouse cursor coordinates (Tier 0)."""
    import pyautogui

    width, height = pyautogui.size()
    x, y = pyautogui.position()
    return json.dumps(
        {
            "screen_width": width,
            "screen_height": height,
            "cursor_x": x,
            "cursor_y": y,
        },
        indent=2,
    )


@mcp.tool()
def capture_screenshot(
    monitor_index: int = 1,
    region_x: int | None = None,
    region_y: int | None = None,
    width: int | None = None,
    height: int | None = None,
) -> str:
    """Capture a desktop screenshot PNG via mss and save it under data/screenshots (Tier 1)."""
    _check_not_stopped()
    import mss
    import mss.tools

    ts = datetime.now(UTC).strftime("%Y%m%d_%H%M%S_%f")
    out_path = _screenshots_dir() / f"screen_{ts}.png"
    with mss.mss() as sct:
        if all(v is not None for v in (region_x, region_y, width, height)):
            area = {
                "left": int(region_x or 0),
                "top": int(region_y or 0),
                "width": max(1, int(width or 1)),
                "height": max(1, int(height or 1)),
            }
        else:
            idx = max(0, min(monitor_index, len(sct.monitors) - 1))
            area = sct.monitors[idx]
        shot = sct.grab(area)
        mss.tools.to_png(shot.rgb, shot.size, output=str(out_path))
    return json.dumps(
        {
            "path": str(out_path),
            "width": shot.size.width,
            "height": shot.size.height,
        },
        indent=2,
    )


@mcp.tool()
def mouse_action(
    action: Literal["move", "click", "double_click", "right_click", "scroll"],
    x: int | None = None,
    y: int | None = None,
    scroll_amount: int = 0,
) -> str:
    """Move, click, double-click, right-click, or scroll the mouse (Tier 2)."""
    _check_not_stopped()
    import pyautogui

    pyautogui.FAILSAFE = True
    if action == "move":
        if x is None or y is None:
            raise ValueError("x and y are required for move.")
        pyautogui.moveTo(x, y, duration=0.15)
        return f"Moved cursor to ({x}, {y})."
    if action == "click":
        pyautogui.click(x=x, y=y)
        return f"Clicked at ({x}, {y})."
    if action == "double_click":
        pyautogui.doubleClick(x=x, y=y)
        return f"Double-clicked at ({x}, {y})."
    if action == "right_click":
        pyautogui.rightClick(x=x, y=y)
        return f"Right-clicked at ({x}, {y})."
    if action == "scroll":
        pyautogui.scroll(scroll_amount, x=x, y=y)
        return f"Scrolled by {scroll_amount}."
    raise ValueError(f"Unsupported mouse action: {action}")


@mcp.tool()
def keyboard_type(text: str, press_enter: bool = False) -> str:
    """Type text into the currently focused application window (Tier 2)."""
    _check_not_stopped()
    import pyautogui

    pyautogui.FAILSAFE = True
    if len(text) > 2000:
        raise ValueError("Text exceeds 2000-character safety cap.")
    pyautogui.write(text, interval=0.01)
    if press_enter:
        pyautogui.press("enter")
    return f"Typed {len(text)} characters (enter={press_enter})."


@mcp.tool()
def keyboard_hotkey(keys: list[str]) -> str:
    """Send a keyboard shortcut combo such as ['ctrl', 's'] (Tier 2)."""
    _check_not_stopped()
    import pyautogui

    pyautogui.FAILSAFE = True
    cleaned = [k.strip().lower() for k in keys if k.strip()]
    if not cleaned or len(cleaned) > 5:
        raise ValueError("Provide 1 to 5 key names.")
    pyautogui.hotkey(*cleaned)
    return f"Sent hotkey: {'+'.join(cleaned)}."


if __name__ == "__main__":
    mcp.run(transport="stdio")
