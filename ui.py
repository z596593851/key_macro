from __future__ import annotations

import os
import sys
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk
from typing import Callable

from models import (
    ACTION_KEY,
    ACTION_MOUSE,
    INPUT_MODE_BACKGROUND,
    INPUT_MODE_FOREGROUND,
    INPUT_MODE_LABELS,
    MOUSE_BUTTON_LABELS,
    ActionStep,
    AppConfigStore,
    ConfigFilePreview,
    MacroProfile,
)
from overlays import (
    MousePositionRecorderOverlay,
    RecordedMousePoint,
    WindowPickerOverlay,
)
from runner import STATE_IDLE, STATE_PAUSED, STATE_RUNNING, MacroRunner
from skill_ui import MacroImportDialog, QuickSkillEntryDialog, SkillLibraryDialog
from win32_engine import (
    GlobalHotkeyPoller,
    InputInjector,
    WindowInfo,
    get_physically_pressed_keys,
    get_root_window,
    get_window_info,
    is_admin,
    is_window_valid,
    key_name_to_vk,
    list_windows,
    relaunch_as_admin,
    set_window_ime_enabled,
    tk_event_to_key_name,
    user32,
)

# Color Palette (Modern Dark Slate)
BG_APP = "#0F172A"
BG_CARD = "#1E293B"
BG_INPUT = "#0B1220"
BG_HOVER = "#334155"
BORDER_SUBTLE = "#334155"
FG_PRIMARY = "#F8FAFC"
FG_SECONDARY = "#94A3B8"
ACCENT_BLUE = "#2563EB"
ACCENT_BLUE_HOVER = "#1D4ED8"
ACCENT_CYAN = "#0284C7"
ACCENT_CYAN_HOVER = "#0369A1"
ACCENT_GREEN = "#16A34A"
ACCENT_GREEN_HOVER = "#15803D"
ACCENT_AMBER = "#D97706"
ACCENT_AMBER_HOVER = "#B45309"
ACCENT_RED = "#DC2626"
ACCENT_RED_HOVER = "#B91C1C"

FONT_UI = ("Microsoft YaHei UI", 9)
FONT_UI_BOLD = ("Microsoft YaHei UI", 9, "bold")
FONT_TITLE = ("Microsoft YaHei UI", 10, "bold")
FONT_MONO = ("Consolas", 9)

MOUSE_LABEL_TO_KEY = {v: k for k, v in MOUSE_BUTTON_LABELS.items()}
INPUT_LABEL_TO_KEY = {v: k for k, v in INPUT_MODE_LABELS.items()}


def _make_btn(
    parent: tk.Misc,
    text: str,
    command: Callable[[], None],
    bg: str = BG_HOVER,
    hover_bg: str = "#475569",
    fg: str = FG_PRIMARY,
    font: tuple = FONT_UI_BOLD,
    padx: int = 10,
    pady: int = 5,
    width: int | None = None,
) -> tk.Button:
    btn = tk.Button(
        parent,
        text=text,
        command=command,
        bg=bg,
        fg=fg,
        activebackground=hover_bg,
        activeforeground=fg,
        disabledforeground="#64748B",
        relief="flat",
        bd=0,
        cursor="hand2",
        font=font,
        padx=padx,
        pady=pady,
    )
    if width is not None:
        btn.configure(width=width)
    btn.bind("<Enter>", lambda _e: btn.configure(bg=hover_bg) if str(btn["state"]) != "disabled" else None)
    btn.bind("<Leave>", lambda _e: btn.configure(bg=bg) if str(btn["state"]) != "disabled" else None)
    return btn


MODIFIER_ORDER = ("Ctrl", "Alt", "Shift", "Win")


def _normalize_chord(keys: list[str]) -> tuple[list[str], str]:
    """Order a recorded key chord into (modifiers, main_key)."""
    unique: list[str] = []
    for k in keys:
        if k and k not in unique:
            unique.append(k)
    if not unique:
        return [], ""
    mods = [m for m in MODIFIER_ORDER if m in unique]
    others = [k for k in unique if k not in MODIFIER_ORDER]
    ordered = mods + others
    return ordered[:-1], ordered[-1]


def _format_chord(modifiers: list[str], key: str) -> str:
    if not key:
        return ""
    return " + ".join(list(modifiers) + [key])


class KeyStepDialog(tk.Toplevel):
    """Unified modal dialog for recording a keyboard key/combo OR a mouse click position."""

    def __init__(
        self,
        parent: tk.Misc,
        step: ActionStep | None = None,
        default_delay_ms: int = 500,
        record_mouse_callback: Callable[
            [str, Callable[[RecordedMousePoint], None], Callable[[], None] | None],
            None,
        ]
        | None = None,
    ) -> None:
        super().__init__(parent)
        self.title("编辑动作" if step else "录入动作（键盘 / 鼠标）")
        self.configure(bg=BG_APP)
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()

        self.result: ActionStep | None = None
        self._base_step = step
        self._record_mouse_callback = record_mouse_callback

        init_type = step.action_type if step else ACTION_KEY
        self._action_type_var = tk.StringVar(value=init_type)
        self._mouse_btn_var = tk.StringVar(
            value=MOUSE_BUTTON_LABELS.get(step.button if step else "left", MOUSE_BUTTON_LABELS["left"])
        )

        # Keyboard state
        self._recorded_key: str = step.key if (step and step.action_type == ACTION_KEY) else ""
        self._recorded_mods: list[str] = list(step.modifiers) if (step and step.action_type == ACTION_KEY) else []
        # Mouse state
        self._recorded_point: RecordedMousePoint | None = (
            RecordedMousePoint(
                x=step.x,
                y=step.y,
                screen_x=step.screen_x,
                screen_y=step.screen_y,
                coord_mode=step.coord_mode,
            )
            if (step and step.action_type == ACTION_MOUSE)
            else None
        )

        initial_hold = step.hold_ms if step else 40
        initial_delay = step.delay_after_ms if step else default_delay_ms
        initial_note = step.note if step else ""

        self._hold_var = tk.StringVar(value=str(initial_hold))
        self._delay_var = tk.StringVar(value=str(initial_delay))
        self._note_var = tk.StringVar(value=initial_note)

        self._listening = False
        self._held_keys: set[str] = set()
        self._chord_buffer: list[str] = []
        self._ignored_preheld: set[str] = set()
        self._seen_physical_press = False
        self._poll_after_id: str | None = None

        body = tk.Frame(self, bg=BG_APP, padx=18, pady=16)
        body.pack(fill="both", expand=True)

        # Action type switcher (Keyboard vs Mouse — consistent with SkillEditDialog)
        type_bar = tk.Frame(body, bg=BG_CARD, padx=10, pady=8, highlightbackground=BORDER_SUBTLE, highlightthickness=1)
        type_bar.pack(fill="x", pady=(0, 10))
        tk.Label(type_bar, text="录入类型：", bg=BG_CARD, fg=FG_PRIMARY, font=FONT_UI_BOLD).pack(side="left", padx=(0, 10))

        for val, label in ((ACTION_KEY, "⌨ 键盘按键 / 组合键"), (ACTION_MOUSE, "🖱 鼠标点击位置")):
            rb = tk.Radiobutton(
                type_bar,
                text=label,
                value=val,
                variable=self._action_type_var,
                command=self._on_action_type_changed,
                bg=BG_CARD,
                fg=FG_PRIMARY,
                selectcolor=BG_INPUT,
                activebackground=BG_CARD,
                activeforeground="#38BDF8",
                font=FONT_UI_BOLD,
                cursor="hand2",
            )
            rb.pack(side="left", padx=(0, 14))

        # Swappable container for Keyboard / Mouse panels
        self._action_container = tk.Frame(body, bg=BG_APP)
        self._action_container.pack(fill="x", pady=(0, 12))

        # --- Panel A: Keyboard Recorder ---
        self._key_panel = tk.Frame(self._action_container, bg=BG_APP)

        hdr = tk.Frame(self._key_panel, bg=BG_APP)
        hdr.pack(fill="x")
        tk.Label(
            hdr,
            text="⌨ 键盘按键 / 组合键录入：",
            bg=BG_APP,
            fg=FG_PRIMARY,
            font=FONT_UI_BOLD,
        ).pack(side="left")
        _make_btn(
            hdr,
            "🔄 重新录入",
            self._start_listening,
            bg=ACCENT_CYAN,
            hover_bg=ACCENT_CYAN_HOVER,
            pady=3,
        ).pack(side="right")

        self._capture_card = tk.Frame(
            self._key_panel,
            bg=BG_INPUT,
            highlightbackground="#38BDF8",
            highlightthickness=2,
            padx=16,
            pady=14,
            cursor="hand2",
        )
        self._capture_card.pack(fill="x", pady=(8, 0))

        self._key_display_lbl = tk.Label(
            self._capture_card,
            text="",
            bg=BG_INPUT,
            fg="#38BDF8",
            font=("Consolas", 16, "bold"),
            cursor="hand2",
        )
        self._key_display_lbl.pack(fill="x")

        self._hint_lbl = tk.Label(
            self._capture_card,
            text="",
            bg=BG_INPUT,
            fg=FG_SECONDARY,
            font=("Microsoft YaHei UI", 8),
            cursor="hand2",
        )
        self._hint_lbl.pack(fill="x", pady=(6, 0))

        for w in (self._capture_card, self._key_display_lbl, self._hint_lbl):
            w.bind("<Button-1>", lambda _e: self._start_listening())

        # --- Panel B: Mouse Click Recorder ---
        self._mouse_panel = tk.Frame(
            self._action_container,
            bg=BG_CARD,
            padx=12,
            pady=10,
            highlightbackground=BORDER_SUBTLE,
            highlightthickness=1,
        )

        m_row1 = tk.Frame(self._mouse_panel, bg=BG_CARD)
        m_row1.pack(fill="x", pady=(0, 8))
        tk.Label(m_row1, text="鼠标点击方式：", bg=BG_CARD, fg=FG_PRIMARY, font=FONT_UI_BOLD).pack(side="left")
        ttk.Combobox(
            m_row1,
            textvariable=self._mouse_btn_var,
            values=list(MOUSE_BUTTON_LABELS.values()),
            state="readonly",
            width=18,
        ).pack(side="left", padx=(8, 0))

        tk.Label(
            self._mouse_panel,
            text="已录制的点击位置（无需手填坐标）：",
            bg=BG_CARD,
            fg=FG_SECONDARY,
            font=FONT_UI,
        ).pack(anchor="w")

        self._mouse_pos_lbl = tk.Label(
            self._mouse_panel,
            text="",
            bg=BG_CARD,
            fg="#4ADE80",
            font=("Consolas", 10, "bold"),
            justify="left",
        )
        self._mouse_pos_lbl.pack(anchor="w", pady=(4, 8))

        _make_btn(
            self._mouse_panel,
            "🎯 进入录制模式，点击选取鼠标位置",
            self._on_record_mouse_position,
            bg=ACCENT_CYAN,
            hover_bg=ACCENT_CYAN_HOVER,
        ).pack(anchor="w")

        # Timing settings
        time_frame = tk.Frame(body, bg=BG_CARD, padx=12, pady=10)
        time_frame.pack(fill="x", pady=(0, 12))

        t1 = tk.Frame(time_frame, bg=BG_CARD)
        t1.pack(fill="x", pady=(0, 6))
        tk.Label(t1, text="与下一步间隔 (ms)：", bg=BG_CARD, fg=FG_PRIMARY, font=FONT_UI, width=18, anchor="w").pack(side="left")
        self._delay_entry = tk.Entry(
            t1,
            textvariable=self._delay_var,
            bg=BG_INPUT,
            fg=FG_PRIMARY,
            insertbackground=FG_PRIMARY,
            relief="flat",
            width=12,
            font=FONT_MONO,
        )
        self._delay_entry.pack(side="left", padx=(4, 8))
        tk.Label(t1, text="1000 ms = 1 秒", bg=BG_CARD, fg=FG_SECONDARY, font=("Microsoft YaHei UI", 8)).pack(side="left")

        t2 = tk.Frame(time_frame, bg=BG_CARD)
        t2.pack(fill="x")
        tk.Label(t2, text="按下持续时长 (ms)：", bg=BG_CARD, fg=FG_PRIMARY, font=FONT_UI, width=18, anchor="w").pack(side="left")
        self._hold_entry = tk.Entry(
            t2,
            textvariable=self._hold_var,
            bg=BG_INPUT,
            fg=FG_PRIMARY,
            insertbackground=FG_PRIMARY,
            relief="flat",
            width=12,
            font=FONT_MONO,
        )
        self._hold_entry.pack(side="left", padx=(4, 8))
        tk.Label(t2, text="游戏建议 35~60 ms", bg=BG_CARD, fg=FG_SECONDARY, font=("Microsoft YaHei UI", 8)).pack(side="left")

        # Note
        note_row = tk.Frame(body, bg=BG_APP)
        note_row.pack(fill="x", pady=(0, 14))
        tk.Label(note_row, text="备注（可选）：", bg=BG_APP, fg=FG_SECONDARY, font=FONT_UI).pack(side="left")
        self._note_entry = tk.Entry(
            note_row,
            textvariable=self._note_var,
            bg=BG_INPUT,
            fg=FG_PRIMARY,
            insertbackground=FG_PRIMARY,
            relief="flat",
            font=FONT_UI,
        )
        self._note_entry.pack(side="left", fill="x", expand=True, padx=(8, 0), ipady=4)

        for entry in (self._delay_entry, self._hold_entry, self._note_entry):
            entry.bind("<FocusIn>", lambda _e: self._stop_listening())

        # Action buttons
        btn_row = tk.Frame(body, bg=BG_APP)
        btn_row.pack(fill="x")
        _make_btn(btn_row, "取消", self.destroy, bg=BG_HOVER, hover_bg="#475569", width=10).pack(side="right")
        _make_btn(btn_row, "确定保存", self._on_confirm, bg=ACCENT_BLUE, hover_bg=ACCENT_BLUE_HOVER, width=12).pack(
            side="right", padx=(0, 8)
        )

        self.bind("<KeyPress>", self._on_key_press)
        self.bind("<KeyRelease>", self._on_key_release)
        self._on_action_type_changed()
        self._refresh_display()
        self._refresh_mouse_label()
        self._center_over_parent(parent)

        # Auto-enter keyboard listening mode when creating a brand new step in keyboard mode
        if step is None and self._action_type_var.get() == ACTION_KEY:
            self._start_listening()

    def _center_over_parent(self, parent: tk.Misc) -> None:
        self.update_idletasks()
        pw = parent.winfo_width()
        ph = parent.winfo_height()
        px = parent.winfo_rootx()
        py = parent.winfo_rooty()
        w = max(470, self.winfo_reqwidth())
        h = self.winfo_reqheight()
        x = px + (pw - w) // 2
        y = py + (ph - h) // 2
        self.geometry(f"{w}x{h}+{max(0, x)}+{max(0, y)}")

    def _on_action_type_changed(self) -> None:
        self._stop_listening()
        self._key_panel.pack_forget()
        self._mouse_panel.pack_forget()
        if self._action_type_var.get() == ACTION_MOUSE:
            self._mouse_panel.pack(fill="x")
        else:
            self._key_panel.pack(fill="x")
        self.update_idletasks()
        self.geometry("")

    def _refresh_mouse_label(self) -> None:
        if self._recorded_point is None:
            self._mouse_pos_lbl.configure(text="尚未录制位置，请点击下方按钮进入录制模式", fg="#FBBF24")
            return
        pt = self._recorded_point
        mode_desc = "目标窗口相对坐标" if pt.coord_mode == "window" else "屏幕绝对坐标"
        self._mouse_pos_lbl.configure(
            text=f"({pt.x}, {pt.y})  [{mode_desc}]\n屏幕参考: ({pt.screen_x}, {pt.screen_y})",
            fg="#4ADE80",
        )

    def _on_record_mouse_position(self) -> None:
        if not self._record_mouse_callback:
            messagebox.showwarning("提示", "当前环境未连接鼠标录制器", parent=self)
            return
        self._stop_listening()
        self.grab_release()

        def _restore() -> None:
            if self.winfo_exists():
                self.deiconify()
                self.lift()
                self.grab_set()

        def _done(pt: RecordedMousePoint) -> None:
            self._recorded_point = pt
            self._refresh_mouse_label()
            _restore()

        self._record_mouse_callback(self._mouse_btn_var.get(), _done, _restore)

    def _refresh_display(self) -> None:
        if self._listening:
            if self._chord_buffer:
                mods, main_key = _normalize_chord(self._chord_buffer)
                live_text = _format_chord(mods, main_key)
                self._capture_card.configure(bg="#172554", highlightbackground="#FACC15")
                self._key_display_lbl.configure(text=f"{live_text}  +", bg="#172554", fg="#FDE047")
                self._hint_lbl.configure(
                    text="可继续按下其他键组成组合键，松开全部按键自动完成录入",
                    bg="#172554",
                    fg="#CBD5E1",
                )
            else:
                self._capture_card.configure(bg="#172554", highlightbackground="#38BDF8")
                self._key_display_lbl.configure(text="请直接按下键盘按键...", bg="#172554", fg="#FDE047")
                self._hint_lbl.configure(
                    text="支持单键与任意组合键（如 Ctrl+A、Shift+1、Alt+F1、W+Space），松开即完成",
                    bg="#172554",
                    fg="#CBD5E1",
                )
        elif self._recorded_key:
            combo_text = _format_chord(self._recorded_mods, self._recorded_key)
            self._capture_card.configure(bg=BG_INPUT, highlightbackground="#22C55E")
            self._key_display_lbl.configure(text=combo_text, bg=BG_INPUT, fg="#4ADE80")
            self._hint_lbl.configure(
                text="已录入！点击此区域或上方「重新录入」可重新按下录制",
                bg=BG_INPUT,
                fg=FG_SECONDARY,
            )
        else:
            self._capture_card.configure(bg=BG_INPUT, highlightbackground=BORDER_SUBTLE)
            self._key_display_lbl.configure(text="尚未录入按键", bg=BG_INPUT, fg="#FBBF24")
            self._hint_lbl.configure(
                text="点击此区域开始键盘录入（支持单键与组合键）",
                bg=BG_INPUT,
                fg=FG_SECONDARY,
            )

    def _set_dialog_ime(self, enabled: bool) -> None:
        """Disable Windows Chinese IME while capturing keys; restore when editing notes."""
        try:
            handles = {self.winfo_id(), self._capture_card.winfo_id()}
            handles.add(get_root_window(self.winfo_id()))
            for hwnd in handles:
                set_window_ime_enabled(hwnd, enabled)
        except Exception:
            pass

    def _cancel_poll(self) -> None:
        if self._poll_after_id is not None:
            try:
                self.after_cancel(self._poll_after_id)
            except Exception:
                pass
            self._poll_after_id = None

    def _start_listening(self) -> None:
        if self._action_type_var.get() != ACTION_KEY:
            return
        self._cancel_poll()
        self._listening = True
        self._held_keys.clear()
        self._chord_buffer.clear()
        self._seen_physical_press = False
        self._ignored_preheld = set(get_physically_pressed_keys())
        self._capture_card.focus_set()
        self._set_dialog_ime(False)
        self._refresh_display()
        self._poll_after_id = self.after(15, self._poll_physical_keys)

    def _stop_listening(self) -> None:
        self._cancel_poll()
        self._set_dialog_ime(True)
        if not self._listening:
            return
        if self._chord_buffer:
            mods, main_key = _normalize_chord(self._chord_buffer)
            if main_key:
                self._recorded_mods = mods
                self._recorded_key = main_key
        self._listening = False
        self._held_keys.clear()
        self._chord_buffer.clear()
        self._seen_physical_press = False
        self._refresh_display()

    def _commit_chord(self) -> None:
        mods, main_key = _normalize_chord(self._chord_buffer)
        if main_key:
            self._recorded_mods = mods
            self._recorded_key = main_key
        self._cancel_poll()
        self._set_dialog_ime(True)
        self._listening = False
        self._held_keys.clear()
        self._chord_buffer.clear()
        self._seen_physical_press = False
        self._refresh_display()

    def _poll_physical_keys(self) -> None:
        self._poll_after_id = None
        if not self._listening:
            return
        try:
            if not self.winfo_exists():
                return
        except Exception:
            return

        phys_down = set(get_physically_pressed_keys())
        self._ignored_preheld &= phys_down
        active_phys = phys_down - self._ignored_preheld

        changed = False
        if active_phys:
            self._seen_physical_press = True
            for k in active_phys:
                if k not in self._held_keys:
                    self._held_keys.add(k)
                    changed = True
                if k not in self._chord_buffer:
                    self._chord_buffer.append(k)
                    changed = True
        elif self._seen_physical_press and self._chord_buffer:
            self._commit_chord()
            return

        if changed:
            self._refresh_display()

        if self._listening:
            self._poll_after_id = self.after(15, self._poll_physical_keys)

    def _is_vk_physically_down(self, key_name: str) -> bool:
        vk = key_name_to_vk(key_name)
        if vk is None:
            return False
        return bool(user32.GetAsyncKeyState(vk) & 0x8000)

    def _on_key_press(self, event: tk.Event) -> str | None:
        if not self._listening:
            if event.keysym == "Return":
                self._on_confirm()
                return "break"
            return None

        detected: list[str] = []
        key_name = tk_event_to_key_name(event.keysym, event.keycode)
        if key_name:
            detected.append(key_name)
        else:
            phys_now = [k for k in get_physically_pressed_keys() if k not in self._ignored_preheld]
            if phys_now:
                self._seen_physical_press = True
                detected.extend(phys_now)

        if not detected:
            return "break"

        for k in detected:
            self._held_keys.add(k)
            if k not in self._chord_buffer:
                self._chord_buffer.append(k)
        self._refresh_display()
        return "break"

    def _on_key_release(self, event: tk.Event) -> str | None:
        if not self._listening:
            return None

        key_name = tk_event_to_key_name(event.keysym, event.keycode)
        if key_name:
            self._held_keys.discard(key_name)

        still_down = {k for k in self._held_keys if self._is_vk_physically_down(k)}
        self._held_keys = still_down

        if not self._held_keys and self._chord_buffer:
            self._commit_chord()
        return "break"

    def _on_confirm(self) -> None:
        if self._listening and self._chord_buffer:
            self._stop_listening()
        try:
            delay_ms = max(0, int(self._delay_var.get().strip()))
            hold_ms = max(10, int(self._hold_var.get().strip()))
        except ValueError:
            messagebox.showwarning("提示", "时间间隔和按住时长必须为非负整数（毫秒）", parent=self)
            return

        action_type = self._action_type_var.get()
        if action_type == ACTION_MOUSE:
            if self._recorded_point is None:
                messagebox.showwarning("提示", "请先点击「进入录制模式」选取鼠标点击位置", parent=self)
                return
            btn_key = MOUSE_LABEL_TO_KEY.get(self._mouse_btn_var.get(), "left")
            pt = self._recorded_point
            kwargs = dict(
                action_type=ACTION_MOUSE,
                button=btn_key,
                x=pt.x,
                y=pt.y,
                screen_x=pt.screen_x,
                screen_y=pt.screen_y,
                coord_mode=pt.coord_mode,
                hold_ms=hold_ms,
                delay_after_ms=delay_ms,
                note=self._note_var.get().strip(),
            )
        else:
            if not self._recorded_key:
                messagebox.showwarning("提示", "请先按下键盘录入按键或组合键", parent=self)
                self._start_listening()
                return
            kwargs = dict(
                action_type=ACTION_KEY,
                key=self._recorded_key,
                modifiers=list(self._recorded_mods),
                hold_ms=hold_ms,
                delay_after_ms=delay_ms,
                note=self._note_var.get().strip(),
            )

        if self._base_step:
            kwargs["id"] = self._base_step.id
        self.result = ActionStep(**kwargs)
        self.destroy()

    def destroy(self) -> None:
        self._cancel_poll()
        self._set_dialog_ime(True)
        super().destroy()


class KeyMacroApp:
    """Main Tkinter GUI Application for the Gaming Key Macro Tool (按键精灵)."""

    def __init__(self, root: tk.Tk, data_dir: Path, entry_script: str) -> None:
        self.root = root
        self._entry_script = entry_script
        self.root.title("游戏按键精灵 — 后台定向宏编排工具")
        self.root.configure(bg=BG_APP)
        self.root.geometry("1220x780")
        self.root.minsize(1020, 660)

        self.config_store = AppConfigStore(data_dir / "config.json")
        # Both profile & skill views share the single unified config.json store
        self.store = self.config_store
        self.skill_store = self.config_store
        self.injector = InputInjector()
        self.runner = MacroRunner(
            injector=self.injector,
            on_state_change=self._threadsafe_on_state_change,
            on_progress=self._threadsafe_on_progress,
            on_log=self._threadsafe_on_log,
        )
        self.hotkeys = GlobalHotkeyPoller(self.injector)

        # Window tracking state
        self._windows: list[WindowInfo] = []
        self._bound_window: WindowInfo | None = None
        self._is_admin = is_admin()
        self._active_step_idx: int | None = None

        # Tk Variables
        self._window_var = tk.StringVar()
        self._input_mode_var = tk.StringVar(value=INPUT_MODE_LABELS[INPUT_MODE_BACKGROUND])
        self._all_delay_var = tk.StringVar(value="500")
        self._single_delay_var = tk.StringVar(value="500")
        self._loop_count_var = tk.StringVar(value="1")
        self._infinite_loop_var = tk.BooleanVar(value=False)
        self._hotkeys_enabled_var = tk.BooleanVar(value=True)

        self._configure_ttk_styles()
        self._build_ui()
        self._refresh_window_list(auto_match_profile=True)
        self._refresh_profile_list()
        self._load_active_profile_into_ui()

        # Global hotkeys: F9 = Start / Pause / Resume, F10 = Stop
        self.hotkeys.register("F9", lambda: self.root.after(0, self._on_hotkey_f9))
        self.hotkeys.register("F10", lambda: self.root.after(0, self._on_stop))
        self.hotkeys.start()

        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self._append_log(
            f"程序已启动（{'管理员模式' if self._is_admin else '普通权限模式'}）| 配置文件：{self.config_store.path.name}"
        )

    # ------------------------------------------------------------------
    # Styling & Layout
    # ------------------------------------------------------------------

    def _configure_ttk_styles(self) -> None:
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except Exception:
            pass

        style.configure(
            "TCombobox",
            fieldbackground=BG_INPUT,
            background=BG_HOVER,
            foreground=FG_PRIMARY,
            arrowcolor=FG_PRIMARY,
            bordercolor=BORDER_SUBTLE,
            lightcolor=BORDER_SUBTLE,
            darkcolor=BORDER_SUBTLE,
            padding=4,
            font=FONT_UI,
        )
        style.map(
            "TCombobox",
            fieldbackground=[("readonly", BG_INPUT)],
            foreground=[("readonly", FG_PRIMARY)],
            selectbackground=[("readonly", BG_INPUT)],
            selectforeground=[("readonly", FG_PRIMARY)],
        )

        style.configure(
            "Macro.Treeview",
            background=BG_INPUT,
            foreground=FG_PRIMARY,
            fieldbackground=BG_INPUT,
            bordercolor=BORDER_SUBTLE,
            rowheight=30,
            font=FONT_UI,
        )
        style.configure(
            "Macro.Treeview.Heading",
            background=BG_CARD,
            foreground="#CBD5E1",
            bordercolor=BORDER_SUBTLE,
            relief="flat",
            font=FONT_UI_BOLD,
            padding=(6, 6),
        )
        style.map(
            "Macro.Treeview",
            background=[("selected", "#1D4ED8")],
            foreground=[("selected", "#FFFFFF")],
        )
        style.map(
            "Macro.Treeview.Heading",
            background=[("active", BG_HOVER)],
        )

    def _build_ui(self) -> None:
        # 1. Top Target Window & Mode Card
        top_card = tk.Frame(self.root, bg=BG_CARD, padx=14, pady=10, highlightbackground=BORDER_SUBTLE, highlightthickness=1)
        top_card.pack(fill="x", padx=12, pady=(12, 8))

        row1 = tk.Frame(top_card, bg=BG_CARD)
        row1.pack(fill="x")

        tk.Label(row1, text="目标主程序窗口：", bg=BG_CARD, fg=FG_PRIMARY, font=FONT_TITLE).pack(side="left")

        self._window_combo = ttk.Combobox(
            row1,
            textvariable=self._window_var,
            state="readonly",
            width=48,
        )
        self._window_combo.pack(side="left", padx=(6, 8), fill="x", expand=True)
        self._window_combo.bind("<<ComboboxSelected>>", self._on_window_selected)

        _make_btn(row1, "🔄 刷新", lambda: self._refresh_window_list(auto_match_profile=False)).pack(side="left", padx=(0, 6))
        _make_btn(
            row1,
            "🎯 屏幕拾取窗口",
            self._on_pick_window,
            bg=ACCENT_CYAN,
            hover_bg=ACCENT_CYAN_HOVER,
        ).pack(side="left", padx=(0, 6))
        _make_btn(
            row1,
            "⚡ 测试选中动作",
            self._on_test_selected_step,
            bg="#4F46E5",
            hover_bg="#4338CA",
        ).pack(side="left")

        row2 = tk.Frame(top_card, bg=BG_CARD)
        row2.pack(fill="x", pady=(8, 0))

        tk.Label(row2, text="发送模式：", bg=BG_CARD, fg=FG_SECONDARY, font=FONT_UI).pack(side="left")
        self._mode_combo = ttk.Combobox(
            row2,
            textvariable=self._input_mode_var,
            values=list(INPUT_MODE_LABELS.values()),
            state="readonly",
            width=42,
        )
        self._mode_combo.pack(side="left", padx=(6, 14))
        self._mode_combo.bind("<<ComboboxSelected>>", self._on_input_mode_changed)

        self._target_status_lbl = tk.Label(
            row2,
            text="⚠ 尚未绑定目标窗口",
            bg=BG_CARD,
            fg="#FBBF24",
            font=FONT_UI_BOLD,
            anchor="w",
        )
        self._target_status_lbl.pack(side="left", fill="x", expand=True)

        self._admin_btn = _make_btn(
            row2,
            "🛡 以管理员重启",
            self._on_relaunch_admin,
            bg=ACCENT_AMBER,
            hover_bg=ACCENT_AMBER_HOVER,
            pady=3,
        )
        if not self._is_admin:
            self._admin_btn.pack(side="right", padx=(8, 0))

        # 2. Middle Split Container (Left: Profiles, Right: Action Sequence Editor)
        middle = tk.Frame(self.root, bg=BG_APP)
        middle.pack(fill="both", expand=True, padx=12, pady=4)

        # Left Panel: Profile Management
        left_panel = tk.Frame(
            middle,
            bg=BG_CARD,
            width=245,
            padx=10,
            pady=10,
            highlightbackground=BORDER_SUBTLE,
            highlightthickness=1,
        )
        left_panel.pack(side="left", fill="y", padx=(0, 10))
        left_panel.pack_propagate(False)

        tk.Label(left_panel, text="📂 按键方案管理", bg=BG_CARD, fg=FG_PRIMARY, font=FONT_TITLE).pack(anchor="w", pady=(0, 8))

        list_frame = tk.Frame(left_panel, bg=BG_INPUT, highlightbackground=BORDER_SUBTLE, highlightthickness=1)
        list_frame.pack(fill="both", expand=True)

        self._profile_listbox = tk.Listbox(
            list_frame,
            bg=BG_INPUT,
            fg=FG_PRIMARY,
            selectbackground=ACCENT_BLUE,
            selectforeground="#FFFFFF",
            activestyle="none",
            borderwidth=0,
            highlightthickness=0,
            font=FONT_UI,
            exportselection=False,
        )
        self._profile_listbox.pack(side="left", fill="both", expand=True, padx=4, pady=4)
        self._profile_listbox.bind("<<ListboxSelect>>", self._on_profile_selected)
        self._profile_listbox.bind("<Double-Button-1>", lambda _e: self._on_rename_profile())

        p_scroll = tk.Scrollbar(list_frame, command=self._profile_listbox.yview)
        p_scroll.pack(side="right", fill="y")
        self._profile_listbox.configure(yscrollcommand=p_scroll.set)

        p_btn_grid = tk.Frame(left_panel, bg=BG_CARD)
        p_btn_grid.pack(fill="x", pady=(10, 0))
        p_btn_grid.columnconfigure(0, weight=1)
        p_btn_grid.columnconfigure(1, weight=1)

        _make_btn(p_btn_grid, "+ 新建方案", self._on_new_profile, bg=ACCENT_BLUE, hover_bg=ACCENT_BLUE_HOVER, pady=5).grid(
            row=0, column=0, sticky="ew", padx=(0, 4), pady=(0, 6)
        )
        _make_btn(p_btn_grid, "📋 复制方案", self._on_duplicate_profile, pady=5).grid(
            row=0, column=1, sticky="ew", padx=(4, 0), pady=(0, 6)
        )
        _make_btn(p_btn_grid, "✏ 重命名", self._on_rename_profile, pady=5).grid(
            row=1, column=0, sticky="ew", padx=(0, 4)
        )
        _make_btn(p_btn_grid, "🗑 删除方案", self._on_delete_profile, bg="#7F1D1D", hover_bg=ACCENT_RED, pady=5).grid(
            row=1, column=1, sticky="ew", padx=(4, 0)
        )

        # Config file sharing / one-click import & export
        tk.Frame(left_panel, bg=BORDER_SUBTLE, height=1).pack(fill="x", pady=(10, 8))
        tk.Label(
            left_panel,
            text="📦 配置文件（方案 + 技能库）",
            bg=BG_CARD,
            fg=FG_SECONDARY,
            font=("Microsoft YaHei UI", 8, "bold"),
        ).pack(anchor="w", pady=(0, 6))

        io_grid = tk.Frame(left_panel, bg=BG_CARD)
        io_grid.pack(fill="x")
        io_grid.columnconfigure(0, weight=1)
        io_grid.columnconfigure(1, weight=1)

        _make_btn(
            io_grid,
            "📥 一键导入",
            self._on_import_config,
            bg="#0F766E",
            hover_bg="#115E59",
            pady=5,
        ).grid(row=0, column=0, sticky="ew", padx=(0, 4))
        _make_btn(
            io_grid,
            "📤 导出配置",
            self._on_export_config,
            bg=BG_HOVER,
            hover_bg="#475569",
            pady=5,
        ).grid(row=0, column=1, sticky="ew", padx=(4, 0))

        # Right Panel: Action Sequence Editor
        right_panel = tk.Frame(
            middle,
            bg=BG_CARD,
            padx=12,
            pady=10,
            highlightbackground=BORDER_SUBTLE,
            highlightthickness=1,
        )
        right_panel.pack(side="left", fill="both", expand=True)

        header_row = tk.Frame(right_panel, bg=BG_CARD)
        header_row.pack(fill="x", pady=(0, 8))

        self._profile_header_lbl = tk.Label(
            header_row,
            text="当前方案：",
            bg=BG_CARD,
            fg=FG_PRIMARY,
            font=FONT_TITLE,
        )
        self._profile_header_lbl.pack(side="left")

        self._step_count_lbl = tk.Label(
            header_row,
            text="共 0 步",
            bg=BG_CARD,
            fg=FG_SECONDARY,
            font=FONT_UI,
        )
        self._step_count_lbl.pack(side="right")

        _make_btn(
            header_row,
            "📚 技能映射库",
            self._on_open_skill_library,
            bg="#4F46E5",
            hover_bg="#4338CA",
            pady=3,
        ).pack(side="right", padx=(0, 10))

        # Action creation & reorder toolbar
        action_bar = tk.Frame(right_panel, bg=BG_CARD)
        action_bar.pack(fill="x", pady=(0, 8))

        _make_btn(
            action_bar,
            "+ 录入按键 / 鼠标",
            self._on_add_key_step,
            bg=ACCENT_BLUE,
            hover_bg=ACCENT_BLUE_HOVER,
        ).pack(side="left", padx=(0, 8))

        _make_btn(
            action_bar,
            "⚡ 快捷技能模式",
            self._on_open_quick_skill_mode,
            bg="#0F766E",
            hover_bg="#115E59",
        ).pack(side="left", padx=(0, 6))

        _make_btn(
            action_bar,
            "📜 宏导入",
            self._on_open_macro_import,
            bg="#6D28D9",
            hover_bg="#5B21B6",
        ).pack(side="left", padx=(0, 10))

        _make_btn(action_bar, "✏ 编辑", self._on_edit_step).pack(side="left", padx=(0, 4))
        _make_btn(action_bar, "复制", self._on_duplicate_step).pack(side="left", padx=(0, 4))
        _make_btn(action_bar, "⏫ 置顶", self._on_move_step_top).pack(side="left", padx=(0, 4))
        _make_btn(action_bar, "⬆ 上移", lambda: self._on_move_step(-1)).pack(side="left", padx=(0, 4))
        _make_btn(action_bar, "⬇ 下移", lambda: self._on_move_step(1)).pack(side="left", padx=(0, 4))
        _make_btn(action_bar, "🗑 删除", self._on_delete_step, bg="#7F1D1D", hover_bg=ACCENT_RED).pack(side="left")

        # Interval quick-control bar
        interval_bar = tk.Frame(right_panel, bg="#162032", padx=10, pady=7, highlightbackground=BORDER_SUBTLE, highlightthickness=1)
        interval_bar.pack(fill="x", pady=(0, 8))

        tk.Label(interval_bar, text="⏱ 一键统一所有间隔：", bg="#162032", fg="#38BDF8", font=FONT_UI_BOLD).pack(side="left")
        tk.Entry(
            interval_bar,
            textvariable=self._all_delay_var,
            bg=BG_INPUT,
            fg=FG_PRIMARY,
            insertbackground=FG_PRIMARY,
            relief="flat",
            width=8,
            font=FONT_MONO,
            justify="center",
        ).pack(side="left", padx=(4, 4), ipady=3)
        tk.Label(interval_bar, text="ms", bg="#162032", fg=FG_SECONDARY, font=FONT_UI).pack(side="left", padx=(0, 6))
        _make_btn(
            interval_bar,
            "应用到全部",
            self._on_apply_all_delays,
            bg=ACCENT_BLUE,
            hover_bg=ACCENT_BLUE_HOVER,
            pady=3,
        ).pack(side="left", padx=(0, 18))

        tk.Label(interval_bar, text="单独调整选中步骤间隔：", bg="#162032", fg=FG_PRIMARY, font=FONT_UI).pack(side="left")
        self._single_delay_entry = tk.Entry(
            interval_bar,
            textvariable=self._single_delay_var,
            bg=BG_INPUT,
            fg=FG_PRIMARY,
            insertbackground=FG_PRIMARY,
            relief="flat",
            width=8,
            font=FONT_MONO,
            justify="center",
        )
        self._single_delay_entry.pack(side="left", padx=(4, 4), ipady=3)
        self._single_delay_entry.bind("<Return>", lambda _e: self._on_apply_single_delay())
        tk.Label(interval_bar, text="ms", bg="#162032", fg=FG_SECONDARY, font=FONT_UI).pack(side="left", padx=(0, 6))
        _make_btn(
            interval_bar,
            "修改此间隔",
            self._on_apply_single_delay,
            pady=3,
        ).pack(side="left")

        # Treeview Sequence Table
        tree_wrap = tk.Frame(right_panel, bg=BG_INPUT, highlightbackground=BORDER_SUBTLE, highlightthickness=1)
        tree_wrap.pack(fill="both", expand=True)

        cols = ("idx", "type", "detail", "hold", "delay", "note")
        self._tree = ttk.Treeview(
            tree_wrap,
            columns=cols,
            show="headings",
            style="Macro.Treeview",
            selectmode="browse",
        )
        self._tree.heading("idx", text="序号")
        self._tree.heading("type", text="动作类型")
        self._tree.heading("detail", text="按键 / 鼠标位置")
        self._tree.heading("hold", text="按住(ms)")
        self._tree.heading("delay", text="与下一步间隔(ms)")
        self._tree.heading("note", text="备注")

        self._tree.column("idx", width=55, anchor="center", stretch=False)
        self._tree.column("type", width=120, anchor="center", stretch=False)
        self._tree.column("detail", width=220, anchor="center")
        self._tree.column("hold", width=85, anchor="center", stretch=False)
        self._tree.column("delay", width=135, anchor="center", stretch=False)
        self._tree.column("note", width=180, anchor="w")

        self._tree.tag_configure("running_row", background="#14532D", foreground="#DCFCE7")
        self._tree.tag_configure("odd_row", background="#0F172A")
        self._tree.tag_configure("even_row", background="#0B1220")

        self._tree.pack(side="left", fill="both", expand=True)
        self._tree.bind("<<TreeviewSelect>>", self._on_tree_select)
        self._tree.bind("<Double-1>", lambda _e: self._on_edit_step())
        self._tree.bind("<Delete>", lambda _e: self._on_delete_step())

        t_scroll = tk.Scrollbar(tree_wrap, command=self._tree.yview)
        t_scroll.pack(side="right", fill="y")
        self._tree.configure(yscrollcommand=t_scroll.set)

        # 3. Bottom Execution Control & Log Card
        bottom_card = tk.Frame(self.root, bg=BG_CARD, padx=14, pady=10, highlightbackground=BORDER_SUBTLE, highlightthickness=1)
        bottom_card.pack(fill="x", padx=12, pady=(4, 12))

        ctrl_row = tk.Frame(bottom_card, bg=BG_CARD)
        ctrl_row.pack(fill="x")

        # Loop settings
        tk.Label(ctrl_row, text="循环次数：", bg=BG_CARD, fg=FG_PRIMARY, font=FONT_UI_BOLD).pack(side="left")
        self._loop_spin = tk.Spinbox(
            ctrl_row,
            from_=1,
            to=999999,
            textvariable=self._loop_count_var,
            width=8,
            bg=BG_INPUT,
            fg=FG_PRIMARY,
            buttonbackground=BG_HOVER,
            insertbackground=FG_PRIMARY,
            relief="flat",
            font=FONT_MONO,
            command=self._on_loop_setting_changed,
        )
        self._loop_spin.pack(side="left", padx=(4, 10), ipady=3)
        self._loop_spin.bind("<FocusOut>", lambda _e: self._on_loop_setting_changed())
        self._loop_spin.bind("<Return>", lambda _e: self._on_loop_setting_changed())

        tk.Checkbutton(
            ctrl_row,
            text="无限循环",
            variable=self._infinite_loop_var,
            command=self._on_infinite_toggled,
            bg=BG_CARD,
            fg=FG_PRIMARY,
            selectcolor=BG_INPUT,
            activebackground=BG_CARD,
            activeforeground=FG_PRIMARY,
            font=FONT_UI,
        ).pack(side="left", padx=(0, 14))

        tk.Checkbutton(
            ctrl_row,
            text="全局快捷键（F9 开始/暂停，F10 停止）",
            variable=self._hotkeys_enabled_var,
            command=self._on_hotkeys_toggled,
            bg=BG_CARD,
            fg=FG_SECONDARY,
            selectcolor=BG_INPUT,
            activebackground=BG_CARD,
            activeforeground=FG_PRIMARY,
            font=FONT_UI,
        ).pack(side="left")

        # Playback controls (right-aligned)
        self._stop_btn = _make_btn(
            ctrl_row,
            "⏹ 停止 (F10)",
            self._on_stop,
            bg=ACCENT_RED,
            hover_bg=ACCENT_RED_HOVER,
            padx=14,
            pady=7,
        )
        self._stop_btn.pack(side="right")

        self._pause_btn = _make_btn(
            ctrl_row,
            "⏸ 暂停 (F9)",
            self._on_pause_resume,
            bg=ACCENT_AMBER,
            hover_bg=ACCENT_AMBER_HOVER,
            padx=14,
            pady=7,
        )
        self._pause_btn.pack(side="right", padx=(0, 8))

        self._start_btn = _make_btn(
            ctrl_row,
            "▶ 开始执行 (F9)",
            self._on_start,
            bg=ACCENT_GREEN,
            hover_bg=ACCENT_GREEN_HOVER,
            padx=16,
            pady=7,
        )
        self._start_btn.pack(side="right", padx=(0, 8))

        # Status & compact log console
        status_row = tk.Frame(bottom_card, bg=BG_CARD)
        status_row.pack(fill="x", pady=(8, 4))

        self._run_status_lbl = tk.Label(
            status_row,
            text="● 就绪",
            bg=BG_CARD,
            fg="#94A3B8",
            font=FONT_UI_BOLD,
        )
        self._run_status_lbl.pack(side="left")

        self._progress_lbl = tk.Label(
            status_row,
            text="进度：未运行",
            bg=BG_CARD,
            fg=FG_SECONDARY,
            font=FONT_UI,
        )
        self._progress_lbl.pack(side="right")

        self._log_text = tk.Text(
            bottom_card,
            height=4,
            bg=BG_INPUT,
            fg="#CBD5E1",
            relief="flat",
            font=FONT_MONO,
            state="disabled",
            wrap="word",
            padx=8,
            pady=4,
        )
        self._log_text.pack(fill="x")

        self._update_run_buttons(STATE_IDLE)

    # ------------------------------------------------------------------
    # Active Profile Helpers
    # ------------------------------------------------------------------

    @property
    def current_profile(self) -> MacroProfile:
        profile = self.store.get_profile(self.store.active_profile_id)
        if profile is None:
            profile = self.store.profiles[0]
            self.store.active_profile_id = profile.id
        return profile

    def _refresh_profile_list(self) -> None:
        self._profile_listbox.delete(0, tk.END)
        active_idx = 0
        for i, p in enumerate(self.store.profiles):
            self._profile_listbox.insert(tk.END, f"  {p.name}  ({len(p.steps)}步)")
            if p.id == self.store.active_profile_id:
                active_idx = i
        if self.store.profiles:
            self._profile_listbox.selection_clear(0, tk.END)
            self._profile_listbox.selection_set(active_idx)
            self._profile_listbox.see(active_idx)

    def _load_active_profile_into_ui(self) -> None:
        p = self.current_profile
        self._profile_header_lbl.configure(text=f"当前方案：{p.name}")
        self._step_count_lbl.configure(text=f"共 {len(p.steps)} 步")

        # Sync mode & loop count
        self._input_mode_var.set(INPUT_MODE_LABELS.get(p.input_mode, INPUT_MODE_LABELS[INPUT_MODE_BACKGROUND]))
        if p.loop_count == 0:
            self._infinite_loop_var.set(True)
            self._loop_spin.configure(state="disabled")
        else:
            self._infinite_loop_var.set(False)
            self._loop_spin.configure(state="normal")
            self._loop_count_var.set(str(p.loop_count))

        self._refresh_steps_tree()

    def _refresh_steps_tree(self, select_index: int | None = None) -> None:
        self._tree.delete(*self._tree.get_children())
        p = self.current_profile
        total = len(p.steps)
        for idx, step in enumerate(p.steps):
            delay_label = f"{step.delay_after_ms}"
            if idx == total - 1:
                delay_label = f"{step.delay_after_ms} (轮末)"
            tag = "running_row" if self._active_step_idx == idx else ("odd_row" if idx % 2 else "even_row")
            self._tree.insert(
                "",
                tk.END,
                iid=str(idx),
                values=(
                    f"#{idx + 1}",
                    step.display_type(),
                    step.display_detail(),
                    step.hold_ms,
                    delay_label,
                    step.note,
                ),
                tags=(tag,),
            )
        self._step_count_lbl.configure(text=f"共 {total} 步")
        self._refresh_profile_list()

        if select_index is not None and 0 <= select_index < total:
            self._tree.selection_set(str(select_index))
            self._tree.see(str(select_index))
            self._single_delay_var.set(str(p.steps[select_index].delay_after_ms))

    def _get_selected_step_index(self) -> int | None:
        sel = self._tree.selection()
        if not sel:
            return None
        try:
            idx = int(sel[0])
            if 0 <= idx < len(self.current_profile.steps):
                return idx
        except ValueError:
            pass
        return None

    # ------------------------------------------------------------------
    # Target Window Selection & Binding
    # ------------------------------------------------------------------

    def _refresh_window_list(self, auto_match_profile: bool = False) -> None:
        self._windows = list_windows()
        labels = [w.display_label for w in self._windows]
        self._window_combo.configure(values=labels)

        # Keep current bound window if still valid
        if self._bound_window and is_window_valid(self._bound_window.hwnd):
            refreshed = get_window_info(self._bound_window.hwnd)
            if refreshed:
                self._bound_window = refreshed
                self._window_var.set(refreshed.display_label)
                self._update_target_status_banner()
                return

        # Try matching saved profile's target window hint on startup
        if auto_match_profile:
            p = self.current_profile
            if p.target_process_name or p.target_window_title:
                for w in self._windows:
                    if (
                        p.target_process_name
                        and w.process_name.lower() == p.target_process_name.lower()
                    ) or (
                        p.target_window_title and p.target_window_title in w.title
                    ):
                        self._bind_window(w, log=False)
                        return

        self._bound_window = None
        self._window_var.set("")
        self._update_target_status_banner()

    def _bind_window(self, info: WindowInfo, log: bool = True) -> None:
        self._bound_window = info
        # Ensure it's visible in the combobox
        if not any(w.hwnd == info.hwnd for w in self._windows):
            self._windows.insert(0, info)
            self._window_combo.configure(values=[w.display_label for w in self._windows])
        self._window_var.set(info.display_label)

        p = self.current_profile
        p.target_window_title = info.title
        p.target_process_name = info.process_name
        self.store.save()

        self._update_target_status_banner()
        if log:
            self._append_log(f"已绑定目标窗口：{info.title} [{info.process_name or info.class_name}] (0x{info.hwnd:X})")

    def _update_target_status_banner(self) -> None:
        if not self._bound_window or not is_window_valid(self._bound_window.hwnd):
            self._target_status_lbl.configure(text="⚠ 未绑定目标窗口（请从下拉框选择或点击「屏幕拾取窗口」）", fg="#FBBF24")
            return
        w = self._bound_window
        if w.is_elevated and not self._is_admin:
            self._target_status_lbl.configure(
                text=f"⚠ 目标窗口 [{w.process_name}] 以管理员权限运行！请点击右侧「以管理员重启」否则输入会被系统拦截",
                fg="#F87171",
            )
        else:
            title_short = w.title if len(w.title) <= 28 else w.title[:25] + "..."
            self._target_status_lbl.configure(
                text=f"✓ 已锁定：{title_short} [{w.process_name or w.class_name}]",
                fg="#4ADE80",
            )

    def _on_window_selected(self, _event: tk.Event) -> None:
        idx = self._window_combo.current()
        if 0 <= idx < len(self._windows):
            self._bind_window(self._windows[idx])

    def _on_pick_window(self) -> None:
        if self.runner.is_active:
            messagebox.showinfo("提示", "请先停止当前正在执行的方案，再切换目标窗口", parent=self.root)
            return
        self.root.withdraw()

        def _picked(info: WindowInfo) -> None:
            self.root.deiconify()
            self.root.lift()
            self._bind_window(info)

        def _cancel() -> None:
            self.root.deiconify()
            self.root.lift()

        self.root.after(150, lambda: WindowPickerOverlay(self.root, on_picked=_picked, on_cancel=_cancel))

    def _on_relaunch_admin(self) -> None:
        self.store.save()
        self.skill_store.save()
        if relaunch_as_admin(self._entry_script):
            self.hotkeys.stop()
            self.runner.stop()
            self.root.destroy()
        else:
            messagebox.showwarning("提示", "未能获取管理员权限（可能取消了 UAC 确认框）", parent=self.root)

    def _on_input_mode_changed(self, _event: tk.Event) -> None:
        mode = INPUT_LABEL_TO_KEY.get(self._input_mode_var.get(), INPUT_MODE_BACKGROUND)
        self.current_profile.input_mode = mode
        self.store.save()
        self._append_log(f"已切换发送模式：{INPUT_MODE_LABELS[mode]}")

    def _on_test_selected_step(self) -> None:
        if not self._bound_window or not is_window_valid(self._bound_window.hwnd):
            messagebox.showwarning("提示", "请先绑定一个有效的目标主程序窗口", parent=self.root)
            return
        idx = self._get_selected_step_index()
        if idx is None:
            if self.current_profile.steps:
                idx = 0
            else:
                messagebox.showwarning("提示", "当前方案没有可测试的动作步骤", parent=self.root)
                return
        step = self.current_profile.steps[idx]
        ok, msg = self.runner.execute_single_step(
            self._bound_window.hwnd, step, self.current_profile.input_mode
        )
        if ok:
            self._append_log(f"测试发送成功：步骤 #{idx + 1} [{step.display_type()} {step.display_detail()}]")
            if step.action_type == ACTION_MOUSE and self.current_profile.input_mode == INPUT_MODE_BACKGROUND:
                self._append_log(
                    "提示：DirectX 3D 游戏（如最终幻想）通常不响应后台鼠标消息；若无反应请切为「自动前置+硬件模拟」或「混合模式」，并确认以管理员身份运行。"
                )
        else:
            self._append_log(f"测试发送失败：{msg}")
            messagebox.showwarning("测试失败", msg, parent=self.root)

    # ------------------------------------------------------------------
    # Profile CRUD Handlers
    # ------------------------------------------------------------------

    def _on_profile_selected(self, _event: tk.Event) -> None:
        sel = self._profile_listbox.curselection()
        if not sel:
            return
        idx = sel[0]
        if 0 <= idx < len(self.store.profiles):
            chosen = self.store.profiles[idx]
            if chosen.id != self.store.active_profile_id:
                if self.runner.is_active:
                    messagebox.showinfo("提示", "执行中无法切换方案，请先停止执行", parent=self.root)
                    self._refresh_profile_list()
                    return
                self.store.active_profile_id = chosen.id
                self.store.save()
                self._load_active_profile_into_ui()

    def _on_new_profile(self) -> None:
        if self.runner.is_active:
            messagebox.showinfo("提示", "请先停止当前执行再新建方案", parent=self.root)
            return
        name = simpledialog.askstring("新建方案", "请输入新方案名称：", initialvalue="新按键方案", parent=self.root)
        if not name or not name.strip():
            return
        p = self.store.create_profile(name.strip())
        self._load_active_profile_into_ui()
        self._append_log(f"已新建方案「{p.name}」")

    def _on_duplicate_profile(self) -> None:
        if self.runner.is_active:
            messagebox.showinfo("提示", "请先停止当前执行再复制方案", parent=self.root)
            return
        src = self.current_profile
        name = simpledialog.askstring(
            "复制方案",
            "请输入副本方案名称：",
            initialvalue=f"{src.name} - 副本",
            parent=self.root,
        )
        if not name or not name.strip():
            return
        cloned = self.store.duplicate_profile(src.id, name.strip())
        if cloned:
            self._load_active_profile_into_ui()
            self._append_log(f"已复制方案「{src.name}」->「{cloned.name}」")

    def _on_rename_profile(self) -> None:
        p = self.current_profile
        name = simpledialog.askstring("重命名方案", "请输入新的方案名称：", initialvalue=p.name, parent=self.root)
        if not name or not name.strip():
            return
        old_name = p.name
        self.store.rename_profile(p.id, name.strip())
        self._load_active_profile_into_ui()
        self._append_log(f"方案已重命名：「{old_name}」->「{p.name}」")

    def _on_delete_profile(self) -> None:
        if self.runner.is_active:
            messagebox.showinfo("提示", "请先停止当前执行再删除方案", parent=self.root)
            return
        p = self.current_profile
        if not messagebox.askyesno("确认删除", f"确定要删除方案「{p.name}」吗？此操作不可撤销。", parent=self.root):
            return
        self.store.delete_profile(p.id)
        self._load_active_profile_into_ui()
        self._append_log(f"已删除方案「{p.name}」")

    # ------------------------------------------------------------------
    # Step Editing & Mouse Recording Handlers
    # ------------------------------------------------------------------

    def _default_delay_value(self) -> int:
        try:
            return max(0, int(self._all_delay_var.get().strip()))
        except ValueError:
            return 500

    def _on_add_key_step(self) -> None:
        if self.runner.is_active:
            messagebox.showinfo("提示", "执行中无法修改步骤，请先停止", parent=self.root)
            return
        dlg = KeyStepDialog(
            self.root,
            step=None,
            default_delay_ms=self._default_delay_value(),
            record_mouse_callback=self._launch_mouse_recorder,
        )
        self.root.wait_window(dlg)
        if dlg.result is not None:
            p = self.current_profile
            p.steps.append(dlg.result)
            self.store.save()
            self._refresh_steps_tree(select_index=len(p.steps) - 1)
            self._append_log(f"已添加动作：{dlg.result.display_type()} {dlg.result.display_detail()}")

    def _collect_visible_app_windows(self) -> list[tk.Wm]:
        """Return root and any currently visible child Toplevels (in parent-first order)."""
        visible: list[tk.Wm] = []

        def _walk(widget: tk.Misc) -> None:
            if isinstance(widget, (tk.Tk, tk.Toplevel)):
                try:
                    if widget.winfo_exists() and widget.state() != "withdrawn":
                        visible.append(widget)
                except Exception:
                    pass
            for child in widget.winfo_children():
                if isinstance(child, tk.Toplevel):
                    _walk(child)

        _walk(self.root)
        return visible

    def _launch_mouse_recorder(
        self,
        prompt_label: str,
        on_captured: Callable[[RecordedMousePoint], None],
        on_cancel: Callable[[], None] | None = None,
    ) -> None:
        """Hide all open app windows, enter fullscreen coordinate capture mode, then restore."""
        target_hwnd = (
            self._bound_window.hwnd
            if (self._bound_window and is_window_valid(self._bound_window.hwnd))
            else None
        )
        hidden_windows = self._collect_visible_app_windows()
        for win in reversed(hidden_windows):
            try:
                win.withdraw()
            except Exception:
                pass

        def _restore_all() -> None:
            for win in hidden_windows:
                try:
                    if win.winfo_exists():
                        win.deiconify()
                        win.lift()
                except Exception:
                    pass

        def _done(pt: RecordedMousePoint) -> None:
            _restore_all()
            on_captured(pt)

        def _cancelled() -> None:
            _restore_all()
            if on_cancel:
                on_cancel()

        self.root.after(
            150,
            lambda: MousePositionRecorderOverlay(
                self.root,
                target_hwnd=target_hwnd,
                on_captured=_done,
                on_cancel=_cancelled,
                prompt_label=prompt_label,
            ),
        )

    def _on_edit_step(self) -> None:
        if self.runner.is_active:
            messagebox.showinfo("提示", "执行中无法修改步骤，请先停止", parent=self.root)
            return
        idx = self._get_selected_step_index()
        if idx is None:
            return
        step = self.current_profile.steps[idx]
        dlg = KeyStepDialog(
            self.root,
            step=step,
            record_mouse_callback=self._launch_mouse_recorder,
        )
        self.root.wait_window(dlg)
        if dlg.result is not None:
            self.current_profile.steps[idx] = dlg.result
            self.store.save()
            self._refresh_steps_tree(select_index=idx)

    def _on_duplicate_step(self) -> None:
        if self.runner.is_active:
            return
        idx = self._get_selected_step_index()
        if idx is None:
            return
        p = self.current_profile
        p.steps.insert(idx + 1, p.steps[idx].clone())
        self.store.save()
        self._refresh_steps_tree(select_index=idx + 1)

    def _on_move_step_top(self) -> None:
        if self.runner.is_active:
            return
        idx = self._get_selected_step_index()
        if idx is None or idx == 0:
            return
        p = self.current_profile
        step = p.steps.pop(idx)
        p.steps.insert(0, step)
        self.store.save()
        self._refresh_steps_tree(select_index=0)

    def _on_move_step(self, delta: int) -> None:
        if self.runner.is_active:
            return
        idx = self._get_selected_step_index()
        if idx is None:
            return
        p = self.current_profile
        new_idx = idx + delta
        if not (0 <= new_idx < len(p.steps)):
            return
        p.steps[idx], p.steps[new_idx] = p.steps[new_idx], p.steps[idx]
        self.store.save()
        self._refresh_steps_tree(select_index=new_idx)

    def _on_delete_step(self) -> None:
        if self.runner.is_active:
            return
        idx = self._get_selected_step_index()
        if idx is None:
            return
        p = self.current_profile
        p.steps.pop(idx)
        self.store.save()
        next_sel = min(idx, len(p.steps) - 1) if p.steps else None
        self._refresh_steps_tree(select_index=next_sel)

    def _on_tree_select(self, _event: tk.Event) -> None:
        idx = self._get_selected_step_index()
        if idx is not None:
            self._single_delay_var.set(str(self.current_profile.steps[idx].delay_after_ms))

    def _on_apply_all_delays(self) -> None:
        if self.runner.is_active:
            messagebox.showinfo("提示", "请先停止当前执行再批量修改间隔", parent=self.root)
            return
        try:
            delay_ms = max(0, int(self._all_delay_var.get().strip()))
        except ValueError:
            messagebox.showwarning("提示", "请输入有效的毫秒数（非负整数）", parent=self.root)
            return
        p = self.current_profile
        if not p.steps:
            return
        p.set_all_delays(delay_ms)
        self.store.save()
        sel = self._get_selected_step_index()
        self._refresh_steps_tree(select_index=sel)
        self._append_log(f"已一键将全部 {len(p.steps)} 个步骤的间隔统一设置为 {delay_ms} ms")

    def _on_apply_single_delay(self) -> None:
        if self.runner.is_active:
            messagebox.showinfo("提示", "请先停止当前执行再修改间隔", parent=self.root)
            return
        idx = self._get_selected_step_index()
        if idx is None:
            messagebox.showinfo("提示", "请先在下方列表中点击选中一个步骤", parent=self.root)
            return
        try:
            delay_ms = max(0, int(self._single_delay_var.get().strip()))
        except ValueError:
            messagebox.showwarning("提示", "请输入有效的毫秒数（非负整数）", parent=self.root)
            return
        self.current_profile.steps[idx].delay_after_ms = delay_ms
        self.store.save()
        self._refresh_steps_tree(select_index=idx)
        self._append_log(f"已修改步骤 #{idx + 1} 与下一步之间的间隔为 {delay_ms} ms")

    # ------------------------------------------------------------------
    # Execution Controls & Callbacks
    # ------------------------------------------------------------------

    def _on_loop_setting_changed(self) -> None:
        if self._infinite_loop_var.get():
            self.current_profile.loop_count = 0
        else:
            try:
                val = max(1, int(self._loop_count_var.get().strip()))
            except ValueError:
                val = 1
                self._loop_count_var.set("1")
            self.current_profile.loop_count = val
        self.store.save()

    def _on_infinite_toggled(self) -> None:
        if self._infinite_loop_var.get():
            self._loop_spin.configure(state="disabled")
            self.current_profile.loop_count = 0
        else:
            self._loop_spin.configure(state="normal")
            try:
                val = max(1, int(self._loop_count_var.get().strip()))
            except ValueError:
                val = 1
                self._loop_count_var.set("1")
            self.current_profile.loop_count = val
        self.store.save()

    def _on_hotkeys_toggled(self) -> None:
        self.hotkeys.set_enabled(self._hotkeys_enabled_var.get())

    def _on_hotkey_f9(self) -> None:
        if self.runner.state == STATE_IDLE:
            self._on_start()
        else:
            self._on_pause_resume()

    def _on_start(self) -> None:
        self._on_loop_setting_changed()
        if not self._bound_window or not is_window_valid(self._bound_window.hwnd):
            messagebox.showwarning("提示", "请先选择或拾取一个有效的目标主程序窗口！", parent=self.root)
            return
        p = self.current_profile
        ok, msg = self.runner.start(
            hwnd=self._bound_window.hwnd,
            steps=p.steps,
            loop_count=p.loop_count,
            input_mode=p.input_mode,
            profile_name=p.name,
        )
        if not ok:
            messagebox.showwarning("无法启动", msg, parent=self.root)

    def _on_pause_resume(self) -> None:
        self.runner.toggle_pause()

    def _on_stop(self) -> None:
        self.runner.stop()

    def _threadsafe_on_state_change(self, state: str) -> None:
        self.root.after(0, lambda: self._update_run_buttons(state))

    def _threadsafe_on_progress(self, current_loop: int, total_loops: int, step_idx: int | None) -> None:
        self.root.after(0, lambda: self._update_progress_ui(current_loop, total_loops, step_idx))

    def _threadsafe_on_log(self, text: str) -> None:
        self.root.after(0, lambda: self._append_log(text))

    def _update_run_buttons(self, state: str) -> None:
        if state == STATE_IDLE:
            self._start_btn.configure(state="normal", bg=ACCENT_GREEN)
            self._pause_btn.configure(state="disabled", text="⏸ 暂停 (F9)", bg=BG_HOVER)
            self._stop_btn.configure(state="disabled", bg=BG_HOVER)
            self._run_status_lbl.configure(text="● 就绪", fg="#94A3B8")
            self._active_step_idx = None
            self._refresh_steps_tree(select_index=self._get_selected_step_index())
        elif state == STATE_RUNNING:
            self._start_btn.configure(state="disabled", bg=BG_HOVER)
            self._pause_btn.configure(state="normal", text="⏸ 暂停 (F9)", bg=ACCENT_AMBER)
            self._stop_btn.configure(state="normal", bg=ACCENT_RED)
            self._run_status_lbl.configure(text="● 运行中", fg="#4ADE80")
        elif state == STATE_PAUSED:
            self._start_btn.configure(state="disabled", bg=BG_HOVER)
            self._pause_btn.configure(state="normal", text="▶ 继续 (F9)", bg=ACCENT_GREEN)
            self._stop_btn.configure(state="normal", bg=ACCENT_RED)
            self._run_status_lbl.configure(text="● 已暂停", fg="#FBBF24")

    def _update_progress_ui(self, current_loop: int, total_loops: int, step_idx: int | None) -> None:
        if step_idx is None:
            self._progress_lbl.configure(text=f"上次完成：第 {current_loop} 轮")
        else:
            loop_str = f"第 {current_loop} 轮（无限）" if total_loops == 0 else f"第 {current_loop} / {total_loops} 轮"
            self._progress_lbl.configure(text=f"执行进度：{loop_str}  |  步骤 #{step_idx + 1}")

        # Highlight currently running step row
        prev = self._active_step_idx
        self._active_step_idx = step_idx
        if prev != step_idx:
            if prev is not None and self._tree.exists(str(prev)):
                self._tree.item(str(prev), tags=("odd_row" if prev % 2 else "even_row",))
            if step_idx is not None and self._tree.exists(str(step_idx)):
                self._tree.item(str(step_idx), tags=("running_row",))
                self._tree.see(str(step_idx))

    def _append_log(self, text: str) -> None:
        self._log_text.configure(state="normal")
        self._log_text.insert(tk.END, text + "\n")
        # Keep log buffer tidy
        lines = int(self._log_text.index("end-1c").split(".")[0])
        if lines > 200:
            self._log_text.delete("1.0", f"{lines - 200}.0")
        self._log_text.see(tk.END)
        self._log_text.configure(state="disabled")

    # ------------------------------------------------------------------
    # Skill Mapping Library & Quick Skill Entry Popup Mode
    # ------------------------------------------------------------------

    def _on_open_skill_library(self) -> None:
        dlg = SkillLibraryDialog(
            self.root,
            skill_store=self.skill_store,
            record_mouse_callback=self._launch_mouse_recorder,
        )
        self.root.wait_window(dlg)

    def _import_steps_into_active_profile(
        self,
        steps: list[ActionStep],
        insert_after_selected: bool = False,
        replace_all: bool = False,
        source_label: str = "快捷模式",
    ) -> None:
        if not steps:
            return
        p = self.current_profile
        if replace_all:
            p.steps = list(steps)
            last_idx = len(p.steps) - 1
        elif insert_after_selected:
            sel_idx = self._get_selected_step_index()
            if sel_idx is not None:
                insert_pos = sel_idx + 1
                p.steps[insert_pos:insert_pos] = steps
                last_idx = insert_pos + len(steps) - 1
            else:
                p.steps.extend(steps)
                last_idx = len(p.steps) - 1
        else:
            p.steps.extend(steps)
            last_idx = len(p.steps) - 1

        self.store.save()
        self._refresh_steps_tree(select_index=last_idx)
        self._append_log(f"已从{source_label}导入 {len(steps)} 个技能动作到方案「{p.name}」")

    def _on_open_quick_skill_mode(self) -> None:
        if self.runner.is_active:
            messagebox.showinfo("提示", "执行中无法修改步骤，请先停止", parent=self.root)
            return
        p = self.current_profile
        dlg = QuickSkillEntryDialog(
            self.root,
            skill_store=self.skill_store,
            profile_name=p.name,
            default_delay_ms=self._default_delay_value(),
            record_mouse_callback=self._launch_mouse_recorder,
        )
        self.root.wait_window(dlg)
        if dlg.result is not None:
            imported_steps, insert_after = dlg.result
            self._import_steps_into_active_profile(
                imported_steps,
                insert_after_selected=insert_after,
                source_label="快捷模式",
            )

    def _on_open_macro_import(self) -> None:
        if self.runner.is_active:
            messagebox.showinfo("提示", "执行中无法修改步骤，请先停止", parent=self.root)
            return
        p = self.current_profile
        dlg = MacroImportDialog(
            self.root,
            skill_store=self.skill_store,
            profile_name=p.name,
            default_delay_ms=self._default_delay_value(),
            record_mouse_callback=self._launch_mouse_recorder,
        )
        self.root.wait_window(dlg)
        if dlg.result is not None:
            imported_steps, import_mode = dlg.result
            self._import_steps_into_active_profile(
                imported_steps,
                insert_after_selected=(import_mode == "insert_after"),
                replace_all=(import_mode == "replace"),
                source_label="宏导入",
            )

    def _ask_import_mode(self, file_name: str, preview: ConfigFilePreview) -> str | None:
        """Show a clear choice dialog: Merge (keep existing) vs Replace (overwrite all) vs Cancel."""
        dlg = tk.Toplevel(self.root)
        dlg.title("一键导入配置文件")
        dlg.configure(bg=BG_APP)
        dlg.resizable(False, False)
        dlg.transient(self.root)
        dlg.grab_set()

        choice: dict[str, str | None] = {"mode": None}

        body = tk.Frame(dlg, bg=BG_APP, padx=18, pady=16)
        body.pack(fill="both", expand=True)

        tk.Label(
            body,
            text=f"📄 配置文件：{file_name}",
            bg=BG_APP,
            fg="#38BDF8",
            font=FONT_TITLE,
            anchor="w",
        ).pack(fill="x", pady=(0, 8))

        summary_card = tk.Frame(body, bg=BG_CARD, padx=12, pady=10, highlightbackground=BORDER_SUBTLE, highlightthickness=1)
        summary_card.pack(fill="x", pady=(0, 12))
        tk.Label(
            summary_card,
            text=(
                f"检测到以下内容：\n"
                f"  • 按键方案：{preview.profile_count} 个\n"
                f"  • 技能映射：{preview.skill_count} 个（自定义分类 {preview.category_count} 个）"
            ),
            bg=BG_CARD,
            fg=FG_PRIMARY,
            font=FONT_UI,
            justify="left",
            anchor="w",
        ).pack(fill="x")

        tk.Label(
            body,
            text="请选择导入方式：",
            bg=BG_APP,
            fg=FG_SECONDARY,
            font=FONT_UI,
            anchor="w",
        ).pack(fill="x", pady=(0, 8))

        def _pick(mode: str) -> None:
            choice["mode"] = mode
            dlg.destroy()

        btn_row = tk.Frame(body, bg=BG_APP)
        btn_row.pack(fill="x")
        _make_btn(btn_row, "取消", dlg.destroy, bg=BG_HOVER, hover_bg="#475569", width=8).pack(side="right")
        _make_btn(
            btn_row,
            "完全覆盖导入",
            lambda: _pick("replace"),
            bg="#B45309",
            hover_bg="#92400E",
            padx=12,
        ).pack(side="right", padx=(0, 8))
        _make_btn(
            btn_row,
            "✅ 合并导入（推荐）",
            lambda: _pick("merge"),
            bg=ACCENT_GREEN,
            hover_bg=ACCENT_GREEN_HOVER,
            padx=14,
        ).pack(side="right", padx=(0, 8))

        dlg.update_idletasks()
        pw, ph = self.root.winfo_width(), self.root.winfo_height()
        px, py = self.root.winfo_rootx(), self.root.winfo_rooty()
        w = max(440, dlg.winfo_reqwidth())
        h = dlg.winfo_reqheight()
        dlg.geometry(f"{w}x{h}+{max(0, px + (pw - w) // 2)}+{max(0, py + (ph - h) // 2)}")

        self.root.wait_window(dlg)
        return choice["mode"]

    def _on_import_config(self) -> None:
        if self.runner.is_active:
            messagebox.showinfo("提示", "执行中无法导入配置，请先停止当前执行", parent=self.root)
            return
        src = filedialog.askopenfilename(
            parent=self.root,
            title="选择要导入的配置文件",
            filetypes=[("按键精灵配置文件 (*.json)", "*.json"), ("所有文件 (*.*)", "*.*")],
        )
        if not src:
            return
        try:
            preview = AppConfigStore.inspect_file(src)
        except Exception as exc:
            messagebox.showerror("读取失败", f"无法解析所选配置文件：\n{exc}", parent=self.root)
            return

        if preview.profile_count == 0 and preview.skill_count == 0:
            messagebox.showwarning("提示", "该配置文件中不包含任何方案或技能映射", parent=self.root)
            return

        mode = self._ask_import_mode(Path(src).name, preview)
        if not mode:
            return

        try:
            res = self.config_store.import_from_file(src, mode=mode)
        except Exception as exc:
            messagebox.showerror("导入失败", f"导入配置时发生错误：\n{exc}", parent=self.root)
            return

        self._refresh_profile_list()
        self._load_active_profile_into_ui()

        mode_label = "合并导入" if mode == "merge" else "完全覆盖"
        skip_msg = f"（跳过重复技能 {res.skipped_skills} 个）" if res.skipped_skills > 0 else ""
        msg = (
            f"已完成{mode_label}！\n"
            f"• 导入方案：{res.added_profiles} 个\n"
            f"• 导入技能：{res.added_skills} 个{skip_msg}\n"
            f"• 新增分类：{res.added_categories} 个"
        )
        self._append_log(
            f"{mode_label}成功：方案 +{res.added_profiles}，技能 +{res.added_skills}，分类 +{res.added_categories}"
        )
        messagebox.showinfo("导入成功", msg, parent=self.root)

    def _on_export_config(self) -> None:
        dest = filedialog.asksaveasfilename(
            parent=self.root,
            title="导出配置文件（包含全部方案与技能库）",
            defaultextension=".json",
            initialfile="按键精灵配置.json",
            filetypes=[("按键精灵配置文件 (*.json)", "*.json"), ("所有文件 (*.*)", "*.*")],
        )
        if not dest:
            return
        try:
            self.config_store.export_to_file(dest)
        except Exception as exc:
            messagebox.showerror("导出失败", f"导出配置时发生错误：\n{exc}", parent=self.root)
            return
        self._append_log(f"已导出完整配置（方案 + 技能库）至：{dest}")
        messagebox.showinfo(
            "导出成功",
            f"已将全部 {len(self.config_store.profiles)} 个方案与 {len(self.config_store.skills)} 个技能映射导出到：\n{dest}\n\n对方只需点击「📥 一键导入」选择该文件即可使用。",
            parent=self.root,
        )

    def _on_close(self) -> None:
        self.runner.stop()
        self.hotkeys.stop()
        self.config_store.save()
        self.root.destroy()
