from __future__ import annotations

import os
import tkinter as tk
from dataclasses import dataclass
from typing import Callable

from win32_engine import (
    WindowInfo,
    get_client_screen_rect,
    get_cursor_pos,
    get_virtual_screen_rect,
    get_window_at_point,
    get_window_info,
    is_window_valid,
    screen_to_client,
    user32,
)

VK_LBUTTON = 0x01
VK_RBUTTON = 0x02
VK_TAB = 0x09
VK_ESCAPE = 0x1B
VK_SPACE = 0x20


@dataclass
class RecordedMousePoint:
    x: int
    y: int
    screen_x: int
    screen_y: int
    coord_mode: str  # "window" | "screen"


class MousePositionRecorderOverlay:
    """Fullscreen translucent crosshair overlay for recording a mouse click point."""

    def __init__(
        self,
        parent: tk.Misc,
        target_hwnd: int | None,
        on_captured: Callable[[RecordedMousePoint], None],
        on_cancel: Callable[[], None] | None = None,
        prompt_label: str = "鼠标点击",
    ) -> None:
        self._parent = parent
        self._target_hwnd = target_hwnd if is_window_valid(target_hwnd) else None
        self._on_captured = on_captured
        self._on_cancel = on_cancel
        self._prompt_label = prompt_label
        self._closed = False

        self._vx, self._vy, self._vw, self._vh = get_virtual_screen_rect()
        self._target_rect = (
            get_client_screen_rect(self._target_hwnd) if self._target_hwnd else None
        )

        self._win = tk.Toplevel(parent)
        self._win.overrideredirect(True)
        self._win.attributes("-topmost", True)
        self._win.attributes("-alpha", 0.28)
        self._win.geometry(f"{self._vw}x{self._vh}+{self._vx}+{self._vy}")
        self._win.configure(bg="#0B1120", cursor="crosshair")

        self._canvas = tk.Canvas(
            self._win,
            width=self._vw,
            height=self._vh,
            bg="#0B1120",
            highlightthickness=0,
            bd=0,
            cursor="crosshair",
        )
        self._canvas.pack(fill="both", expand=True)

        # Draw target window highlight box if bound
        if self._target_rect:
            l, t, r, b = self._target_rect
            rl, rt = l - self._vx, t - self._vy
            rr, rb = r - self._vx, b - self._vy
            self._canvas.create_rectangle(
                rl,
                rt,
                rr,
                rb,
                outline="#22C55E",
                width=3,
                dash=(8, 4),
            )
            self._canvas.create_text(
                rl + 10,
                max(14, rt - 16),
                text="目标窗口客户区（绿色虚线框）",
                fill="#4ADE80",
                anchor="w",
                font=("Microsoft YaHei UI", 10, "bold"),
            )

        # Crosshair graphics
        self._hline = self._canvas.create_line(0, 0, self._vw, 0, fill="#38BDF8", width=1, dash=(4, 4))
        self._vline = self._canvas.create_line(0, 0, 0, self._vh, fill="#38BDF8", width=1, dash=(4, 4))
        self._dot = self._canvas.create_oval(0, 0, 0, 0, outline="#F43F5E", width=2)

        # Top centered instruction banner (solid dark box for high readability)
        banner_w = 560
        banner_x = (self._vw - banner_w) // 2
        self._canvas.create_rectangle(
            banner_x, 20, banner_x + banner_w, 72,
            fill="#0F172A", outline="#38BDF8", width=2,
        )
        self._canvas.create_text(
            self._vw // 2,
            46,
            text=f"录制模式（{self._prompt_label}）：移动鼠标到目标位置并【点击左键】确认  |  右键 / ESC 取消",
            fill="#F8FAFC",
            font=("Microsoft YaHei UI", 11, "bold"),
        )

        # Floating coordinate badge near cursor
        self._badge_bg = self._canvas.create_rectangle(
            0, 0, 260, 62, fill="#020617", outline="#38BDF8", width=2
        )
        self._badge_text = self._canvas.create_text(
            0,
            0,
            text="",
            fill="#F8FAFC",
            anchor="nw",
            font=("Consolas", 10, "bold"),
        )

        self._canvas.bind("<Motion>", self._on_motion)
        self._canvas.bind("<Button-1>", self._on_left_click)
        self._canvas.bind("<Button-3>", self._on_right_click)
        self._win.bind("<Escape>", self._on_escape)

        self._win.focus_force()
        self._win.grab_set()
        self._update_cursor_visual()

    def _on_motion(self, _event: tk.Event) -> None:
        self._update_cursor_visual()

    def _update_cursor_visual(self) -> None:
        if self._closed:
            return
        sx, sy = get_cursor_pos()
        cx_canvas = sx - self._vx
        cy_canvas = sy - self._vy

        self._canvas.coords(self._hline, 0, cy_canvas, self._vw, cy_canvas)
        self._canvas.coords(self._vline, cx_canvas, 0, cx_canvas, self._vh)
        self._canvas.coords(
            self._dot,
            cx_canvas - 8,
            cy_canvas - 8,
            cx_canvas + 8,
            cy_canvas + 8,
        )

        if self._target_hwnd and is_window_valid(self._target_hwnd):
            rx, ry = screen_to_client(self._target_hwnd, sx, sy)
            inside = ""
            if self._target_rect:
                l, t, r, b = self._target_rect
                inside = " ✓在窗口内" if (l <= sx <= r and t <= sy <= b) else " ⚠在窗口外"
            info = f"窗口相对: ({rx}, {ry}){inside}\n屏幕坐标: ({sx}, {sy})"
        else:
            info = f"屏幕坐标: ({sx}, {sy})\n(未绑定窗口，将保存屏幕绝对坐标)"

        box_w, box_h = 275, 56
        bx = cx_canvas + 20
        by = cy_canvas + 20
        if bx + box_w > self._vw - 10:
            bx = cx_canvas - box_w - 20
        if by + box_h > self._vh - 10:
            by = cy_canvas - box_h - 20

        self._canvas.coords(self._badge_bg, bx, by, bx + box_w, by + box_h)
        self._canvas.coords(self._badge_text, bx + 10, by + 9)
        self._canvas.itemconfigure(self._badge_text, text=info)

    def _on_left_click(self, _event: tk.Event) -> None:
        if self._closed:
            return
        sx, sy = get_cursor_pos()
        if self._target_hwnd and is_window_valid(self._target_hwnd):
            rx, ry = screen_to_client(self._target_hwnd, sx, sy)
            result = RecordedMousePoint(
                x=rx, y=ry, screen_x=sx, screen_y=sy, coord_mode="window"
            )
        else:
            result = RecordedMousePoint(
                x=sx, y=sy, screen_x=sx, screen_y=sy, coord_mode="screen"
            )
        self._close()
        self._on_captured(result)

    def _on_right_click(self, _event: tk.Event) -> None:
        self._cancel()

    def _on_escape(self, _event: tk.Event) -> None:
        self._cancel()

    def _cancel(self) -> None:
        if self._closed:
            return
        self._close()
        if self._on_cancel:
            self._on_cancel()

    def _close(self) -> None:
        self._closed = True
        try:
            self._win.grab_release()
        except Exception:
            pass
        try:
            self._win.destroy()
        except Exception:
            pass


class WindowPickerOverlay:
    """Floating cursor-tracking HUD that lets the user point and click/space to pick a window."""

    def __init__(
        self,
        parent: tk.Misc,
        on_picked: Callable[[WindowInfo], None],
        on_cancel: Callable[[], None] | None = None,
    ) -> None:
        self._parent = parent
        self._on_picked = on_picked
        self._on_cancel = on_cancel
        self._closed = False
        self._own_pid = os.getpid()
        self._top_level_mode = True
        self._current_info: WindowInfo | None = None
        self._waiting_release = True
        self._prev_tab = False
        self._prev_space = False

        self._vx, self._vy, self._vw, self._vh = get_virtual_screen_rect()

        self._hud = tk.Toplevel(parent)
        self._hud.overrideredirect(True)
        self._hud.attributes("-topmost", True)
        self._hud.attributes("-alpha", 0.94)
        self._hud.configure(bg="#0F172A", highlightbackground="#38BDF8", highlightthickness=2)

        frame = tk.Frame(self._hud, bg="#0F172A", padx=12, pady=8)
        frame.pack(fill="both", expand=True)

        self._title_lbl = tk.Label(
            frame,
            text="🎯 拾取目标窗口模式",
            fg="#38BDF8",
            bg="#0F172A",
            font=("Microsoft YaHei UI", 10, "bold"),
            anchor="w",
        )
        self._title_lbl.pack(fill="x")

        self._win_lbl = tk.Label(
            frame,
            text="请将鼠标移动到目标游戏/程序窗口上...",
            fg="#F8FAFC",
            bg="#0F172A",
            font=("Microsoft YaHei UI", 9),
            anchor="w",
            justify="left",
        )
        self._win_lbl.pack(fill="x", pady=(4, 2))

        self._hint_lbl = tk.Label(
            frame,
            text="左键点击 或 按空格 锁定  |  Tab 切换顶层/子控件  |  右键/ESC 取消",
            fg="#94A3B8",
            bg="#0F172A",
            font=("Microsoft YaHei UI", 8),
            anchor="w",
        )
        self._hint_lbl.pack(fill="x")

        self._hud.update_idletasks()
        self._poll()

    def _is_key_down(self, vk: int) -> bool:
        return bool(user32.GetAsyncKeyState(vk) & 0x8000)

    def _poll(self) -> None:
        if self._closed:
            return

        # Wait for the initial button-click mouse release before listening for pick clicks
        if self._waiting_release:
            if not self._is_key_down(VK_LBUTTON):
                self._waiting_release = False
            self._hud.after(25, self._poll)
            return

        if self._is_key_down(VK_ESCAPE) or self._is_key_down(VK_RBUTTON):
            self._close()
            if self._on_cancel:
                self._on_cancel()
            return

        tab_down = self._is_key_down(VK_TAB)
        if tab_down and not self._prev_tab:
            self._top_level_mode = not self._top_level_mode
        self._prev_tab = tab_down

        sx, sy = get_cursor_pos()
        hwnd = get_window_at_point(sx, sy, top_level=self._top_level_mode)
        info = get_window_info(hwnd) if hwnd else None
        if info and info.pid != self._own_pid:
            self._current_info = info

        mode_str = "顶层窗口" if self._top_level_mode else "精确子控件"
        self._title_lbl.configure(text=f"🎯 拾取目标窗口（当前：{mode_str}）")
        if self._current_info:
            w = self._current_info
            elev_str = "  ⚠管理员权限窗口" if w.is_elevated else ""
            title_short = w.title if len(w.title) <= 38 else w.title[:35] + "..."
            self._win_lbl.configure(
                text=f"窗口：{title_short}\n进程：{w.process_name or f'PID {w.pid}'}  |  HWND: 0x{w.hwnd:X}  |  类：{w.class_name}{elev_str}"
            )
        else:
            self._win_lbl.configure(text="请将鼠标移动到目标程序窗口上...")

        # Position HUD offset from cursor so cursor never lands on HUD itself
        self._hud.update_idletasks()
        hw = self._hud.winfo_reqwidth()
        hh = self._hud.winfo_reqheight()
        hx = sx + 28
        hy = sy + 28
        if hx + hw > self._vx + self._vw - 12:
            hx = sx - hw - 28
        if hy + hh > self._vy + self._vh - 12:
            hy = sy - hh - 28
        self._hud.geometry(f"+{hx}+{hy}")

        space_down = self._is_key_down(VK_SPACE)
        picked = self._is_key_down(VK_LBUTTON) or (space_down and not self._prev_space)
        self._prev_space = space_down

        if picked and self._current_info:
            chosen = self._current_info
            self._close()
            self._on_picked(chosen)
            return

        self._hud.after(25, self._poll)

    def _close(self) -> None:
        self._closed = True
        try:
            self._hud.destroy()
        except Exception:
            pass
