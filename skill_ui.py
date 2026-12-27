from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, simpledialog, ttk
from typing import Callable

from models import (
    ACTION_KEY,
    ACTION_MOUSE,
    DEFAULT_SKILL_CATEGORY,
    MOUSE_BUTTON_LABELS,
    ActionStep,
    MacroParseSummary,
    SkillLibraryStore,
    SkillMapping,
    parse_game_macro,
)
from overlays import RecordedMousePoint
from win32_engine import (
    get_physically_pressed_keys,
    get_root_window,
    key_name_to_vk,
    set_window_ime_enabled,
    tk_event_to_key_name,
    user32,
)

# Shared color palette matching ui.py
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
ACCENT_RED = "#DC2626"

FONT_UI = ("Microsoft YaHei UI", 9)
FONT_UI_BOLD = ("Microsoft YaHei UI", 9, "bold")
FONT_TITLE = ("Microsoft YaHei UI", 10, "bold")
FONT_MONO = ("Consolas", 9)

MODIFIER_ORDER = ("Ctrl", "Alt", "Shift", "Win")
MOUSE_LABEL_TO_KEY = {v: k for k, v in MOUSE_BUTTON_LABELS.items()}

RecordMouseCallback = Callable[
    [str, Callable[[RecordedMousePoint], None], Callable[[], None] | None],
    None,
]


def normalize_chord(keys: list[str]) -> tuple[list[str], str]:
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


def format_chord(modifiers: list[str], key: str) -> str:
    if not key:
        return ""
    return " + ".join(list(modifiers) + [key])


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


class SkillEditDialog(tk.Toplevel):
    """Dialog for creating or editing a skill mapped to either a key/combo or a mouse click."""

    def __init__(
        self,
        parent: tk.Misc,
        skill_store: SkillLibraryStore,
        record_mouse_callback: RecordMouseCallback | None = None,
        skill: SkillMapping | None = None,
        default_category: str = DEFAULT_SKILL_CATEGORY,
    ) -> None:
        super().__init__(parent)
        self.title("编辑技能映射" if skill else "新增技能映射")
        self.configure(bg=BG_APP)
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()

        self._store = skill_store
        self._record_mouse_callback = record_mouse_callback
        self._base_skill = skill
        self.result: SkillMapping | None = None

        init_cat = skill.category if skill else (
            default_category if default_category in skill_store.categories else skill_store.categories[0]
        )
        init_type = skill.action_type if skill else ACTION_KEY

        self._name_var = tk.StringVar(value=skill.name if skill else "")
        self._cat_var = tk.StringVar(value=init_cat)
        self._action_type_var = tk.StringVar(value=init_type)
        self._mouse_btn_var = tk.StringVar(
            value=MOUSE_BUTTON_LABELS.get(skill.button if skill else "left", MOUSE_BUTTON_LABELS["left"])
        )
        self._hold_var = tk.StringVar(value=str(skill.hold_ms if skill else 40))
        self._note_var = tk.StringVar(value=skill.note if skill else "")

        # Keyboard recording state
        self._recorded_key: str = skill.key if (skill and skill.action_type == ACTION_KEY) else ""
        self._recorded_mods: list[str] = list(skill.modifiers) if (skill and skill.action_type == ACTION_KEY) else []
        self._listening = False
        self._held_keys: set[str] = set()
        self._chord_buffer: list[str] = []
        self._ignored_preheld: set[str] = set()
        self._seen_physical_press = False
        self._poll_after_id: str | None = None

        # Mouse recording state
        self._recorded_point: RecordedMousePoint | None = (
            RecordedMousePoint(
                x=skill.x,
                y=skill.y,
                screen_x=skill.screen_x,
                screen_y=skill.screen_y,
                coord_mode=skill.coord_mode,
            )
            if (skill and skill.action_type == ACTION_MOUSE)
            else None
        )

        body = tk.Frame(self, bg=BG_APP, padx=18, pady=16)
        body.pack(fill="both", expand=True)

        # 1. Skill name
        r_name = tk.Frame(body, bg=BG_APP)
        r_name.pack(fill="x", pady=(0, 10))
        tk.Label(r_name, text="技能名称：", bg=BG_APP, fg=FG_PRIMARY, font=FONT_UI_BOLD, width=10, anchor="w").pack(side="left")
        self._name_entry = tk.Entry(
            r_name,
            textvariable=self._name_var,
            bg=BG_INPUT,
            fg=FG_PRIMARY,
            insertbackground=FG_PRIMARY,
            relief="flat",
            font=FONT_UI,
        )
        self._name_entry.pack(side="left", fill="x", expand=True, ipady=4)

        # 2. Category selector + quick add category
        r_cat = tk.Frame(body, bg=BG_APP)
        r_cat.pack(fill="x", pady=(0, 12))
        tk.Label(r_cat, text="技能分类：", bg=BG_APP, fg=FG_PRIMARY, font=FONT_UI_BOLD, width=10, anchor="w").pack(side="left")
        self._cat_combo = ttk.Combobox(
            r_cat,
            textvariable=self._cat_var,
            values=list(self._store.categories),
            state="readonly",
            width=22,
        )
        self._cat_combo.pack(side="left", fill="x", expand=True, padx=(0, 6))
        _make_btn(r_cat, "+ 新分类", self._on_quick_add_category, pady=3).pack(side="left")

        # 3. Action type selector (Keyboard vs Mouse)
        type_bar = tk.Frame(body, bg=BG_CARD, padx=10, pady=8, highlightbackground=BORDER_SUBTLE, highlightthickness=1)
        type_bar.pack(fill="x", pady=(0, 10))
        tk.Label(type_bar, text="映射类型：", bg=BG_CARD, fg=FG_PRIMARY, font=FONT_UI_BOLD).pack(side="left", padx=(0, 10))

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

        # Container that swaps between Keyboard recorder and Mouse recorder
        self._action_container = tk.Frame(body, bg=BG_APP)
        self._action_container.pack(fill="x", pady=(0, 12))

        # --- Panel A: Keyboard / Combo Recorder ---
        self._key_panel = tk.Frame(self._action_container, bg=BG_APP)

        hdr = tk.Frame(self._key_panel, bg=BG_APP)
        hdr.pack(fill="x")
        tk.Label(hdr, text="⌨ 按键 / 组合键录入：", bg=BG_APP, fg=FG_PRIMARY, font=FONT_UI_BOLD).pack(side="left")
        _make_btn(
            hdr,
            "🔄 录入按键",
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
            padx=14,
            pady=12,
            cursor="hand2",
        )
        self._capture_card.pack(fill="x", pady=(6, 0))

        self._key_display_lbl = tk.Label(
            self._capture_card,
            text="",
            bg=BG_INPUT,
            fg="#38BDF8",
            font=("Consolas", 15, "bold"),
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
        self._hint_lbl.pack(fill="x", pady=(5, 0))

        for w in (self._capture_card, self._key_display_lbl, self._hint_lbl):
            w.bind("<Button-1>", lambda _e: self._start_listening())

        # --- Panel B: Mouse Click Recorder ---
        self._mouse_panel = tk.Frame(self._action_container, bg=BG_CARD, padx=12, pady=10, highlightbackground=BORDER_SUBTLE, highlightthickness=1)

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

        # 4. Hold duration
        extra = tk.Frame(body, bg=BG_CARD, padx=12, pady=10)
        extra.pack(fill="x", pady=(0, 14))

        r_hold = tk.Frame(extra, bg=BG_CARD)
        r_hold.pack(fill="x")
        tk.Label(r_hold, text="按住时长 (ms)：", bg=BG_CARD, fg=FG_PRIMARY, font=FONT_UI, width=14, anchor="w").pack(side="left")
        self._hold_entry = tk.Entry(
            r_hold,
            textvariable=self._hold_var,
            bg=BG_INPUT,
            fg=FG_PRIMARY,
            insertbackground=FG_PRIMARY,
            relief="flat",
            width=10,
            font=FONT_MONO,
        )
        self._hold_entry.pack(side="left", padx=(4, 8))
        tk.Label(r_hold, text="建议 35~60 ms", bg=BG_CARD, fg=FG_SECONDARY, font=("Microsoft YaHei UI", 8)).pack(side="left")

        for entry in (self._name_entry, self._hold_entry):
            entry.bind("<FocusIn>", lambda _e: self._stop_listening())

        # Action buttons
        btn_row = tk.Frame(body, bg=BG_APP)
        btn_row.pack(fill="x")
        _make_btn(btn_row, "取消", self.destroy, bg=BG_HOVER, hover_bg="#475569", width=10).pack(side="right")
        _make_btn(btn_row, "保存技能", self._on_confirm, bg=ACCENT_BLUE, hover_bg=ACCENT_BLUE_HOVER, width=12).pack(
            side="right", padx=(0, 8)
        )

        self.bind("<KeyPress>", self._on_key_press)
        self.bind("<KeyRelease>", self._on_key_release)
        self._on_action_type_changed()
        self._refresh_display()
        self._refresh_mouse_label()
        self._center_over_parent(parent)
        self._name_entry.focus_set()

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

    def _on_quick_add_category(self) -> None:
        self._stop_listening()
        name = simpledialog.askstring("新建技能分类", "请输入分类名称（如：爆发技能、位移）：", parent=self)
        if not name or not name.strip():
            return
        ok, msg = self._store.add_category(name.strip())
        if not ok:
            messagebox.showwarning("提示", msg, parent=self)
            return
        self._cat_combo.configure(values=list(self._store.categories))
        self._cat_var.set(msg)

    def _set_dialog_ime(self, enabled: bool) -> None:
        try:
            handles = {self.winfo_id(), self._capture_card.winfo_id(), get_root_window(self.winfo_id())}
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

    def _refresh_display(self) -> None:
        if self._listening:
            if self._chord_buffer:
                mods, main_key = normalize_chord(self._chord_buffer)
                live_text = format_chord(mods, main_key)
                self._capture_card.configure(bg="#172554", highlightbackground="#FACC15")
                self._key_display_lbl.configure(text=f"{live_text}  +", bg="#172554", fg="#FDE047")
                self._hint_lbl.configure(
                    text="可继续按下其他键组成组合键，松开全部按键自动完成",
                    bg="#172554",
                    fg="#CBD5E1",
                )
            else:
                self._capture_card.configure(bg="#172554", highlightbackground="#38BDF8")
                self._key_display_lbl.configure(text="请直接按下键盘按键...", bg="#172554", fg="#FDE047")
                self._hint_lbl.configure(
                    text="支持单键与任意组合键（如 Shift+1、Ctrl+Q、Alt+F1），松开即完成",
                    bg="#172554",
                    fg="#CBD5E1",
                )
        elif self._recorded_key:
            combo = format_chord(self._recorded_mods, self._recorded_key)
            self._capture_card.configure(bg=BG_INPUT, highlightbackground="#22C55E")
            self._key_display_lbl.configure(text=combo, bg=BG_INPUT, fg="#4ADE80")
            self._hint_lbl.configure(
                text="已录入！点击此区域可重新按下录制",
                bg=BG_INPUT,
                fg=FG_SECONDARY,
            )
        else:
            self._capture_card.configure(bg=BG_INPUT, highlightbackground=BORDER_SUBTLE)
            self._key_display_lbl.configure(text="点击此处按下键盘录入", bg=BG_INPUT, fg="#FBBF24")
            self._hint_lbl.configure(
                text="支持单键或组合键（中文输入法下亦可正常录入）",
                bg=BG_INPUT,
                fg=FG_SECONDARY,
            )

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
            mods, main_key = normalize_chord(self._chord_buffer)
            if main_key:
                self._recorded_mods = mods
                self._recorded_key = main_key
        self._listening = False
        self._held_keys.clear()
        self._chord_buffer.clear()
        self._seen_physical_press = False
        self._refresh_display()

    def _commit_chord(self) -> None:
        mods, main_key = normalize_chord(self._chord_buffer)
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
        name = self._name_var.get().strip()
        if not name:
            messagebox.showwarning("提示", "请输入技能名称", parent=self)
            self._name_entry.focus_set()
            return
        try:
            hold_ms = max(10, int(self._hold_var.get().strip()))
        except ValueError:
            messagebox.showwarning("提示", "按住时长必须为正整数（毫秒）", parent=self)
            return

        cat = self._cat_var.get().strip() or DEFAULT_SKILL_CATEGORY
        action_type = self._action_type_var.get()

        if action_type == ACTION_MOUSE:
            if self._recorded_point is None:
                messagebox.showwarning("提示", "请先点击「进入录制模式」选取鼠标点击位置", parent=self)
                return
            btn_key = MOUSE_LABEL_TO_KEY.get(self._mouse_btn_var.get(), "left")
            pt = self._recorded_point
            kwargs = dict(
                name=name,
                category=cat,
                action_type=ACTION_MOUSE,
                button=btn_key,
                x=pt.x,
                y=pt.y,
                screen_x=pt.screen_x,
                screen_y=pt.screen_y,
                coord_mode=pt.coord_mode,
                hold_ms=hold_ms,
                note=self._note_var.get().strip(),
            )
        else:
            if not self._recorded_key:
                messagebox.showwarning("提示", "请点击按键录入区域并按下要映射的按键或组合键", parent=self)
                self._start_listening()
                return
            kwargs = dict(
                name=name,
                category=cat,
                action_type=ACTION_KEY,
                key=self._recorded_key,
                modifiers=list(self._recorded_mods),
                hold_ms=hold_ms,
                note=self._note_var.get().strip(),
            )

        if self._base_skill:
            kwargs["id"] = self._base_skill.id
        self.result = SkillMapping(**kwargs)
        self.destroy()

    def destroy(self) -> None:
        self._cancel_poll()
        self._set_dialog_ime(True)
        super().destroy()


class SkillLibraryDialog(tk.Toplevel):
    """Management window for creating/editing/categorizing keyboard and mouse skill mappings."""

    def __init__(
        self,
        parent: tk.Misc,
        skill_store: SkillLibraryStore,
        record_mouse_callback: RecordMouseCallback | None = None,
        on_changed: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(parent)
        self.title("📚 技能映射库管理（支持键盘与鼠标）")
        self.configure(bg=BG_APP)
        self.geometry("900x580")
        self.minsize(760, 480)
        self.transient(parent)
        self.grab_set()

        self._store = skill_store
        self._record_mouse_callback = record_mouse_callback
        self._on_changed = on_changed
        self._selected_category: str = "全部"
        self._search_var = tk.StringVar()
        self._displayed_skills: list[SkillMapping] = []

        self._build_ui()
        self._refresh_categories()
        self._refresh_skills()
        self._center_over_parent(parent)

    def _center_over_parent(self, parent: tk.Misc) -> None:
        self.update_idletasks()
        pw = parent.winfo_width()
        ph = parent.winfo_height()
        px = parent.winfo_rootx()
        py = parent.winfo_rooty()
        w = self.winfo_width()
        h = self.winfo_height()
        x = px + (pw - w) // 2
        y = py + (ph - h) // 2
        self.geometry(f"{w}x{h}+{max(0, x)}+{max(0, y)}")

    def _notify_changed(self) -> None:
        if self._on_changed:
            self._on_changed()

    def _build_ui(self) -> None:
        main = tk.Frame(self, bg=BG_APP, padx=12, pady=12)
        main.pack(fill="both", expand=True)

        # Left: Categories
        left = tk.Frame(
            main,
            bg=BG_CARD,
            width=220,
            padx=10,
            pady=10,
            highlightbackground=BORDER_SUBTLE,
            highlightthickness=1,
        )
        left.pack(side="left", fill="y", padx=(0, 10))
        left.pack_propagate(False)

        tk.Label(left, text="🏷 技能分类", bg=BG_CARD, fg=FG_PRIMARY, font=FONT_TITLE).pack(anchor="w", pady=(0, 8))

        cat_wrap = tk.Frame(left, bg=BG_INPUT, highlightbackground=BORDER_SUBTLE, highlightthickness=1)
        cat_wrap.pack(fill="both", expand=True)

        self._cat_listbox = tk.Listbox(
            cat_wrap,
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
        self._cat_listbox.pack(side="left", fill="both", expand=True, padx=4, pady=4)
        self._cat_listbox.bind("<<ListboxSelect>>", self._on_category_selected)

        c_scroll = tk.Scrollbar(cat_wrap, command=self._cat_listbox.yview)
        c_scroll.pack(side="right", fill="y")
        self._cat_listbox.configure(yscrollcommand=c_scroll.set)

        c_btns = tk.Frame(left, bg=BG_CARD)
        c_btns.pack(fill="x", pady=(10, 0))
        c_btns.columnconfigure(0, weight=1)
        c_btns.columnconfigure(1, weight=1)

        _make_btn(c_btns, "+ 新建分类", self._on_add_category, bg=ACCENT_BLUE, hover_bg=ACCENT_BLUE_HOVER, pady=4).grid(
            row=0, column=0, columnspan=2, sticky="ew", pady=(0, 6)
        )
        _make_btn(c_btns, "✏ 重命名", self._on_rename_category, pady=4).grid(row=1, column=0, sticky="ew", padx=(0, 4))
        _make_btn(c_btns, "🗑 删除", self._on_delete_category, bg="#7F1D1D", hover_bg=ACCENT_RED, pady=4).grid(
            row=1, column=1, sticky="ew", padx=(4, 0)
        )

        # Right: Skill mappings list
        right = tk.Frame(
            main,
            bg=BG_CARD,
            padx=12,
            pady=10,
            highlightbackground=BORDER_SUBTLE,
            highlightthickness=1,
        )
        right.pack(side="left", fill="both", expand=True)

        top_bar = tk.Frame(right, bg=BG_CARD)
        top_bar.pack(fill="x", pady=(0, 8))

        _make_btn(
            top_bar,
            "+ 新增技能映射",
            self._on_add_skill,
            bg=ACCENT_BLUE,
            hover_bg=ACCENT_BLUE_HOVER,
        ).pack(side="left", padx=(0, 6))
        _make_btn(top_bar, "✏ 编辑", self._on_edit_skill).pack(side="left", padx=(0, 6))
        _make_btn(top_bar, "🗑 删除", self._on_delete_skill, bg="#7F1D1D", hover_bg=ACCENT_RED).pack(side="left")

        tk.Label(top_bar, text="🔍", bg=BG_CARD, fg=FG_SECONDARY, font=FONT_UI).pack(side="right", padx=(6, 2))
        s_entry = tk.Entry(
            top_bar,
            textvariable=self._search_var,
            bg=BG_INPUT,
            fg=FG_PRIMARY,
            insertbackground=FG_PRIMARY,
            relief="flat",
            width=18,
            font=FONT_UI,
        )
        s_entry.pack(side="right", ipady=3)
        self._search_var.trace_add("write", lambda *_a: self._refresh_skills())

        tree_wrap = tk.Frame(right, bg=BG_INPUT, highlightbackground=BORDER_SUBTLE, highlightthickness=1)
        tree_wrap.pack(fill="both", expand=True)

        cols = ("name", "category", "type", "combo", "hold")
        self._tree = ttk.Treeview(
            tree_wrap,
            columns=cols,
            show="headings",
            style="Macro.Treeview",
            selectmode="browse",
        )
        self._tree.heading("name", text="技能名称")
        self._tree.heading("category", text="所属分类")
        self._tree.heading("type", text="类型")
        self._tree.heading("combo", text="绑定按键 / 鼠标位置")
        self._tree.heading("hold", text="按住(ms)")

        self._tree.column("name", width=145, anchor="w")
        self._tree.column("category", width=105, anchor="center", stretch=False)
        self._tree.column("type", width=105, anchor="center", stretch=False)
        self._tree.column("combo", width=210, anchor="center")
        self._tree.column("hold", width=75, anchor="center", stretch=False)

        self._tree.tag_configure("odd_row", background="#0F172A")
        self._tree.tag_configure("even_row", background="#0B1220")

        self._tree.pack(side="left", fill="both", expand=True)
        self._tree.bind("<Double-1>", lambda _e: self._on_edit_skill())
        self._tree.bind("<Delete>", lambda _e: self._on_delete_skill())

        t_scroll = tk.Scrollbar(tree_wrap, command=self._tree.yview)
        t_scroll.pack(side="right", fill="y")
        self._tree.configure(yscrollcommand=t_scroll.set)

        footer = tk.Frame(right, bg=BG_CARD)
        footer.pack(fill="x", pady=(8, 0))
        tk.Label(
            footer,
            text="提示：支持将键盘按键/组合键或鼠标点击位置映射到技能，在「⚡ 快捷技能模式」弹窗中批量录入。",
            bg=BG_CARD,
            fg=FG_SECONDARY,
            font=("Microsoft YaHei UI", 8),
        ).pack(side="left")
        _make_btn(footer, "关闭", self.destroy, width=8, pady=4).pack(side="right")

    def _category_entries(self) -> list[str]:
        return ["全部"] + list(self._store.categories)

    def _refresh_categories(self) -> None:
        self._cat_listbox.delete(0, tk.END)
        entries = self._category_entries()
        counts: dict[str, int] = {}
        for s in self._store.skills:
            counts[s.category] = counts.get(s.category, 0) + 1

        if self._selected_category not in entries:
            self._selected_category = "全部"

        sel_idx = 0
        for idx, cat in enumerate(entries):
            cnt = len(self._store.skills) if cat == "全部" else counts.get(cat, 0)
            self._cat_listbox.insert(tk.END, f"  {cat}  ({cnt})")
            if cat == self._selected_category:
                sel_idx = idx
        self._cat_listbox.selection_clear(0, tk.END)
        self._cat_listbox.selection_set(sel_idx)
        self._cat_listbox.see(sel_idx)

    def _refresh_skills(self) -> None:
        self._tree.delete(*self._tree.get_children())
        self._displayed_skills = self._store.list_skills(
            category=self._selected_category,
            keyword=self._search_var.get(),
        )
        for idx, skill in enumerate(self._displayed_skills):
            tag = "odd_row" if idx % 2 else "even_row"
            self._tree.insert(
                "",
                tk.END,
                iid=skill.id,
                values=(
                    skill.name,
                    skill.category,
                    skill.display_type(),
                    skill.display_combo(),
                    skill.hold_ms,
                ),
                tags=(tag,),
            )

    def _on_category_selected(self, _event: tk.Event) -> None:
        sel = self._cat_listbox.curselection()
        if not sel:
            return
        entries = self._category_entries()
        idx = sel[0]
        if 0 <= idx < len(entries):
            self._selected_category = entries[idx]
            self._refresh_skills()

    def _on_add_category(self) -> None:
        name = simpledialog.askstring("新建技能分类", "请输入分类名称：", parent=self)
        if not name or not name.strip():
            return
        ok, msg = self._store.add_category(name.strip())
        if not ok:
            messagebox.showwarning("提示", msg, parent=self)
            return
        self._selected_category = msg
        self._refresh_categories()
        self._refresh_skills()
        self._notify_changed()

    def _on_rename_category(self) -> None:
        cat = self._selected_category
        if cat == "全部":
            messagebox.showinfo("提示", "请先在左侧选中一个具体分类", parent=self)
            return
        if cat == DEFAULT_SKILL_CATEGORY:
            messagebox.showinfo("提示", f"默认分类「{DEFAULT_SKILL_CATEGORY}」不可重命名", parent=self)
            return
        new_name = simpledialog.askstring("重命名分类", "请输入新的分类名称：", initialvalue=cat, parent=self)
        if not new_name or not new_name.strip():
            return
        ok, msg = self._store.rename_category(cat, new_name.strip())
        if not ok:
            messagebox.showwarning("提示", msg, parent=self)
            return
        self._selected_category = msg
        self._refresh_categories()
        self._refresh_skills()
        self._notify_changed()

    def _on_delete_category(self) -> None:
        cat = self._selected_category
        if cat == "全部":
            messagebox.showinfo("提示", "请先在左侧选中一个具体分类", parent=self)
            return
        if cat == DEFAULT_SKILL_CATEGORY:
            messagebox.showinfo("提示", f"默认分类「{DEFAULT_SKILL_CATEGORY}」不可删除", parent=self)
            return
        if not messagebox.askyesno(
            "确认删除分类",
            f"确定删除分类「{cat}」吗？\n该分类下已有的技能会自动移至「{DEFAULT_SKILL_CATEGORY}」，不会丢失。",
            parent=self,
        ):
            return
        ok, msg = self._store.delete_category(cat)
        if not ok:
            messagebox.showwarning("提示", msg, parent=self)
            return
        self._selected_category = "全部"
        self._refresh_categories()
        self._refresh_skills()
        self._notify_changed()

    def _get_selected_skill(self) -> SkillMapping | None:
        sel = self._tree.selection()
        if not sel:
            return None
        return self._store.get_skill(sel[0])

    def _on_add_skill(self) -> None:
        default_cat = (
            self._selected_category
            if self._selected_category != "全部"
            else (self._store.categories[0] if self._store.categories else DEFAULT_SKILL_CATEGORY)
        )
        dlg = SkillEditDialog(
            self,
            self._store,
            record_mouse_callback=self._record_mouse_callback,
            skill=None,
            default_category=default_cat,
        )
        self.wait_window(dlg)
        if dlg.result is not None:
            r = dlg.result
            self._store.add_skill(
                name=r.name,
                key=r.key,
                modifiers=r.modifiers,
                category=r.category,
                hold_ms=r.hold_ms,
                note=r.note,
                action_type=r.action_type,
                button=r.button,
                x=r.x,
                y=r.y,
                screen_x=r.screen_x,
                screen_y=r.screen_y,
                coord_mode=r.coord_mode,
            )
            self._refresh_categories()
            self._refresh_skills()
            self._notify_changed()

    def _on_edit_skill(self) -> None:
        skill = self._get_selected_skill()
        if not skill:
            return
        dlg = SkillEditDialog(
            self,
            self._store,
            record_mouse_callback=self._record_mouse_callback,
            skill=skill,
        )
        self.wait_window(dlg)
        if dlg.result is not None:
            self._store.update_skill(dlg.result)
            self._refresh_categories()
            self._refresh_skills()
            self._notify_changed()

    def _on_delete_skill(self) -> None:
        skill = self._get_selected_skill()
        if not skill:
            return
        if not messagebox.askyesno("确认删除", f"确定删除技能映射「{skill.name} ({skill.display_combo()})」吗？", parent=self):
            return
        self._store.delete_skill(skill.id)
        self._refresh_categories()
        self._refresh_skills()
        self._notify_changed()


class QuickSkillEntryDialog(tk.Toplevel):
    """Dedicated popup window for composing a skill sequence by clicking mapped skills, then importing on confirm."""

    def __init__(
        self,
        parent: tk.Misc,
        skill_store: SkillLibraryStore,
        profile_name: str,
        default_delay_ms: int = 500,
        record_mouse_callback: RecordMouseCallback | None = None,
    ) -> None:
        super().__init__(parent)
        self.title(f"⚡ 快捷技能录入 — 目标方案「{profile_name}」")
        self.configure(bg=BG_APP)
        self.geometry("980x640")
        self.minsize(820, 520)
        self.transient(parent)
        self.grab_set()

        self._store = skill_store
        self._profile_name = profile_name
        self._record_mouse_callback = record_mouse_callback

        self._selected_category = "全部"
        self._search_var = tk.StringVar()
        self._default_delay_var = tk.StringVar(value=str(max(0, int(default_delay_ms))))
        self._single_delay_var = tk.StringVar(value=str(max(0, int(default_delay_ms))))
        self._insert_after_var = tk.BooleanVar(value=False)

        self._staged_steps: list[ActionStep] = []
        # Result set on confirm: (list_of_steps, insert_after_selected)
        self.result: tuple[list[ActionStep], bool] | None = None

        self._build_ui()
        self._refresh_library_view()
        self._refresh_staged_tree()
        self._center_over_parent(parent)

    def _center_over_parent(self, parent: tk.Misc) -> None:
        self.update_idletasks()
        pw = parent.winfo_width()
        ph = parent.winfo_height()
        px = parent.winfo_rootx()
        py = parent.winfo_rooty()
        w = self.winfo_width()
        h = self.winfo_height()
        x = px + (pw - w) // 2
        y = py + (ph - h) // 2
        self.geometry(f"{w}x{h}+{max(0, x)}+{max(0, y)}")

    def _build_ui(self) -> None:
        outer = tk.Frame(self, bg=BG_APP, padx=14, pady=12)
        outer.pack(fill="both", expand=True)

        # Top banner
        banner = tk.Frame(outer, bg=BG_CARD, padx=12, pady=8, highlightbackground=BORDER_SUBTLE, highlightthickness=1)
        banner.pack(fill="x", pady=(0, 10))
        tk.Label(
            banner,
            text=f"⚡ 快捷录入模式  |  目标方案：{self._profile_name}",
            bg=BG_CARD,
            fg="#38BDF8",
            font=FONT_TITLE,
        ).pack(side="left")
        _make_btn(
            banner,
            "📚 管理映射库",
            self._on_open_library,
            bg="#4F46E5",
            hover_bg="#4338CA",
            pady=3,
        ).pack(side="right")

        # Main split area: Left = clickable skill library, Right = staged steps to import
        split = tk.Frame(outer, bg=BG_APP)
        split.pack(fill="both", expand=True)

        # --- LEFT: Skill Library Picker ---
        left = tk.Frame(
            split,
            bg=BG_CARD,
            padx=10,
            pady=10,
            highlightbackground=BORDER_SUBTLE,
            highlightthickness=1,
        )
        left.pack(side="left", fill="both", expand=True, padx=(0, 10))

        l_hdr = tk.Frame(left, bg=BG_CARD)
        l_hdr.pack(fill="x", pady=(0, 6))
        tk.Label(l_hdr, text="1. 点击技能录入（支持键盘与鼠标技能）", bg=BG_CARD, fg=FG_PRIMARY, font=FONT_UI_BOLD).pack(side="left")

        # Search input
        search_row = tk.Frame(left, bg=BG_CARD)
        search_row.pack(fill="x", pady=(0, 6))
        tk.Label(search_row, text="🔍", bg=BG_CARD, fg=FG_SECONDARY, font=FONT_UI).pack(side="left")
        tk.Entry(
            search_row,
            textvariable=self._search_var,
            bg=BG_INPUT,
            fg=FG_PRIMARY,
            insertbackground=FG_PRIMARY,
            relief="flat",
            font=FONT_UI,
        ).pack(side="left", fill="x", expand=True, padx=(4, 0), ipady=3)
        self._search_var.trace_add("write", lambda *_a: self._render_skill_list())

        # Category filter pill bar
        self._cat_bar = tk.Frame(left, bg=BG_CARD)
        self._cat_bar.pack(fill="x", pady=(0, 6))

        # Compact skill list (Treeview) — click any row to add to right staged list
        list_wrap = tk.Frame(left, bg=BG_INPUT, highlightbackground=BORDER_SUBTLE, highlightthickness=1)
        list_wrap.pack(fill="both", expand=True)

        self._skill_tree = ttk.Treeview(
            list_wrap,
            columns=("name", "combo", "category"),
            show="headings",
            style="Macro.Treeview",
            selectmode="browse",
        )
        self._skill_tree.heading("name", text="技能名称（单击即录入）")
        self._skill_tree.heading("combo", text="按键 / 鼠标位置")
        self._skill_tree.heading("category", text="分类")

        self._skill_tree.column("name", width=155, anchor="w")
        self._skill_tree.column("combo", width=185, anchor="center")
        self._skill_tree.column("category", width=90, anchor="center", stretch=False)

        self._skill_tree.tag_configure("key_odd", background="#0F172A", foreground="#F8FAFC")
        self._skill_tree.tag_configure("key_even", background="#0B1220", foreground="#F8FAFC")
        self._skill_tree.tag_configure("mouse_odd", background="#0F172A", foreground="#D8B4FE")
        self._skill_tree.tag_configure("mouse_even", background="#0B1220", foreground="#D8B4FE")

        self._skill_tree.pack(side="left", fill="both", expand=True)
        self._skill_tree.bind("<Button-1>", self._on_skill_row_click)
        self._skill_tree.bind("<Return>", self._on_skill_row_key_add)
        self._skill_tree.bind("<space>", self._on_skill_row_key_add)

        l_scroll = tk.Scrollbar(list_wrap, command=self._skill_tree.yview)
        l_scroll.pack(side="right", fill="y")
        self._skill_tree.configure(yscrollcommand=l_scroll.set)

        self._empty_bar = tk.Frame(left, bg=BG_CARD)
        self._empty_lbl = tk.Label(
            self._empty_bar,
            text="",
            bg=BG_CARD,
            fg=FG_SECONDARY,
            font=FONT_UI,
        )
        self._empty_lbl.pack(side="left", pady=(6, 0))
        self._empty_add_btn = _make_btn(
            self._empty_bar,
            "+ 打开映射库添加技能",
            self._on_open_library,
            bg=ACCENT_BLUE,
            hover_bg=ACCENT_BLUE_HOVER,
            pady=3,
        )

        # --- RIGHT: Staged Actions Sequence ---
        right = tk.Frame(
            split,
            bg=BG_CARD,
            width=430,
            padx=10,
            pady=10,
            highlightbackground=BORDER_SUBTLE,
            highlightthickness=1,
        )
        right.pack(side="right", fill="y")
        right.pack_propagate(False)

        r_hdr = tk.Frame(right, bg=BG_CARD)
        r_hdr.pack(fill="x", pady=(0, 6))
        tk.Label(r_hdr, text="2. 本次待导入序列", bg=BG_CARD, fg=FG_PRIMARY, font=FONT_UI_BOLD).pack(side="left")
        self._staged_count_lbl = tk.Label(r_hdr, text="已录入 0 步", bg=BG_CARD, fg="#4ADE80", font=FONT_UI_BOLD)
        self._staged_count_lbl.pack(side="right")

        # Staged list quick toolbar
        s_bar = tk.Frame(right, bg=BG_CARD)
        s_bar.pack(fill="x", pady=(0, 6))
        _make_btn(s_bar, "↩ 撤销", self._on_undo_last, pady=3, padx=8).pack(side="left", padx=(0, 4))
        _make_btn(s_bar, "⬆", lambda: self._on_move_staged(-1), pady=3, padx=7).pack(side="left", padx=(0, 4))
        _make_btn(s_bar, "⬇", lambda: self._on_move_staged(1), pady=3, padx=7).pack(side="left", padx=(0, 4))
        _make_btn(s_bar, "🗑 移除", self._on_remove_staged, bg="#7F1D1D", hover_bg=ACCENT_RED, pady=3, padx=8).pack(
            side="left", padx=(0, 4)
        )
        _make_btn(s_bar, "清空", self._on_clear_staged, pady=3, padx=8).pack(side="right")

        # Default & batch interval bar
        d_bar = tk.Frame(right, bg="#162032", padx=8, pady=5, highlightbackground=BORDER_SUBTLE, highlightthickness=1)
        d_bar.pack(fill="x", pady=(0, 6))
        tk.Label(d_bar, text="录入间隔：", bg="#162032", fg=FG_SECONDARY, font=("Microsoft YaHei UI", 8)).pack(side="left")
        tk.Entry(
            d_bar,
            textvariable=self._default_delay_var,
            bg=BG_INPUT,
            fg=FG_PRIMARY,
            insertbackground=FG_PRIMARY,
            relief="flat",
            width=7,
            font=FONT_MONO,
            justify="center",
        ).pack(side="left", padx=(2, 3), ipady=2)
        tk.Label(d_bar, text="ms", bg="#162032", fg=FG_SECONDARY, font=("Microsoft YaHei UI", 8)).pack(side="left", padx=(0, 6))
        _make_btn(
            d_bar,
            "统一应用",
            self._on_apply_all_staged_delays,
            bg=ACCENT_BLUE,
            hover_bg=ACCENT_BLUE_HOVER,
            pady=2,
            padx=7,
            font=("Microsoft YaHei UI", 8, "bold"),
        ).pack(side="left", padx=(0, 10))

        tk.Label(d_bar, text="单步：", bg="#162032", fg=FG_SECONDARY, font=("Microsoft YaHei UI", 8)).pack(side="left")
        single_e = tk.Entry(
            d_bar,
            textvariable=self._single_delay_var,
            bg=BG_INPUT,
            fg=FG_PRIMARY,
            insertbackground=FG_PRIMARY,
            relief="flat",
            width=6,
            font=FONT_MONO,
            justify="center",
        )
        single_e.pack(side="left", padx=(2, 4), ipady=2)
        single_e.bind("<Return>", lambda _e: self._on_apply_single_staged_delay())
        _make_btn(
            d_bar,
            "改",
            self._on_apply_single_staged_delay,
            pady=2,
            padx=6,
            font=("Microsoft YaHei UI", 8, "bold"),
        ).pack(side="left")

        # Staged Treeview
        t_wrap = tk.Frame(right, bg=BG_INPUT, highlightbackground=BORDER_SUBTLE, highlightthickness=1)
        t_wrap.pack(fill="both", expand=True)

        cols = ("idx", "note", "detail", "delay")
        self._tree = ttk.Treeview(
            t_wrap,
            columns=cols,
            show="headings",
            style="Macro.Treeview",
            selectmode="browse",
        )
        self._tree.heading("idx", text="#")
        self._tree.heading("note", text="技能")
        self._tree.heading("detail", text="按键 / 位置")
        self._tree.heading("delay", text="间隔(ms)")

        self._tree.column("idx", width=36, anchor="center", stretch=False)
        self._tree.column("note", width=110, anchor="w")
        self._tree.column("detail", width=170, anchor="center")
        self._tree.column("delay", width=70, anchor="center", stretch=False)

        self._tree.tag_configure("odd_row", background="#0F172A")
        self._tree.tag_configure("even_row", background="#0B1220")

        self._tree.pack(side="left", fill="both", expand=True)
        self._tree.bind("<<TreeviewSelect>>", self._on_staged_select)
        self._tree.bind("<Delete>", lambda _e: self._on_remove_staged())

        t_scroll = tk.Scrollbar(t_wrap, command=self._tree.yview)
        t_scroll.pack(side="right", fill="y")
        self._tree.configure(yscrollcommand=t_scroll.set)

        tk.Checkbutton(
            right,
            text="插入到方案当前选中步骤下方（不勾选则追加到末尾）",
            variable=self._insert_after_var,
            bg=BG_CARD,
            fg=FG_SECONDARY,
            selectcolor=BG_INPUT,
            activebackground=BG_CARD,
            activeforeground=FG_PRIMARY,
            font=("Microsoft YaHei UI", 8),
            anchor="w",
        ).pack(fill="x", pady=(6, 0))

        # Bottom Confirm / Cancel bar
        footer = tk.Frame(outer, bg=BG_APP)
        footer.pack(fill="x", pady=(10, 0))

        tk.Label(
            footer,
            text="提示：在左侧点击技能连续编排，完成后点「确定并导入方案」一次性导入。",
            bg=BG_APP,
            fg=FG_SECONDARY,
            font=FONT_UI,
        ).pack(side="left")

        _make_btn(footer, "取消", self.destroy, bg=BG_HOVER, hover_bg="#475569", width=10, pady=6).pack(side="right")
        self._confirm_btn = _make_btn(
            footer,
            "✅ 确定并导入方案 (0 步)",
            self._on_confirm,
            bg=ACCENT_GREEN,
            hover_bg=ACCENT_GREEN_HOVER,
            padx=16,
            pady=6,
        )
        self._confirm_btn.pack(side="right", padx=(0, 8))

    def _default_delay_val(self) -> int:
        try:
            return max(0, int(self._default_delay_var.get().strip()))
        except ValueError:
            return 500

    def _on_open_library(self) -> None:
        dlg = SkillLibraryDialog(
            self,
            skill_store=self._store,
            record_mouse_callback=self._record_mouse_callback,
            on_changed=self._refresh_library_view,
        )
        self.wait_window(dlg)
        self._refresh_library_view()

    def _refresh_library_view(self) -> None:
        valid_cats = ["全部"] + list(self._store.categories)
        if self._selected_category not in valid_cats:
            self._selected_category = "全部"
        self._render_category_pills()
        self._render_skill_list()

    def _select_category(self, cat: str) -> None:
        self._selected_category = cat
        self._render_category_pills()
        self._render_skill_list()

    def _render_category_pills(self) -> None:
        for child in self._cat_bar.winfo_children():
            child.destroy()

        cats = ["全部"] + list(self._store.categories)
        row_frame: tk.Frame | None = None
        for idx, cat in enumerate(cats):
            if idx % 4 == 0:
                row_frame = tk.Frame(self._cat_bar, bg=BG_CARD)
                row_frame.pack(fill="x", pady=(0, 4))
            is_sel = cat == self._selected_category
            bg = ACCENT_BLUE if is_sel else BG_INPUT
            fg = "#FFFFFF" if is_sel else "#CBD5E1"
            label = cat if len(cat) <= 7 else cat[:6] + "…"
            btn = tk.Button(
                row_frame,
                text=label,
                command=lambda c=cat: self._select_category(c),
                bg=bg,
                fg=fg,
                activebackground=ACCENT_BLUE_HOVER,
                activeforeground="#FFFFFF",
                relief="flat",
                bd=0,
                cursor="hand2",
                font=("Microsoft YaHei UI", 8, "bold" if is_sel else "normal"),
                padx=8,
                pady=4,
            )
            btn.pack(side="left", padx=(0, 5), fill="x", expand=True)

    def _render_skill_list(self) -> None:
        self._skill_tree.delete(*self._skill_tree.get_children())
        skills = self._store.list_skills(
            category=self._selected_category,
            keyword=self._search_var.get(),
        )

        for idx, skill in enumerate(skills):
            prefix = "mouse" if skill.action_type == ACTION_MOUSE else "key"
            tag = f"{prefix}_{'odd' if idx % 2 else 'even'}"
            self._skill_tree.insert(
                "",
                tk.END,
                iid=skill.id,
                values=(skill.name, skill.display_combo(), skill.category),
                tags=(tag,),
            )

        if not skills:
            if not self._store.skills:
                self._empty_lbl.configure(text="映射库暂无技能")
                self._empty_add_btn.pack(side="right", pady=(6, 0))
            else:
                self._empty_lbl.configure(text="当前分类 / 搜索条件下没有匹配的技能")
                self._empty_add_btn.pack_forget()
            self._empty_bar.pack(fill="x")
        else:
            self._empty_bar.pack_forget()

    def _on_skill_row_click(self, event: tk.Event) -> None:
        region = self._skill_tree.identify_region(event.x, event.y)
        if region not in ("cell", "tree"):
            return
        skill_id = self._skill_tree.identify_row(event.y)
        if not skill_id:
            return
        skill = self._store.get_skill(skill_id)
        if skill:
            self._add_staged_skill(skill)

    def _on_skill_row_key_add(self, _event: tk.Event) -> str:
        sel = self._skill_tree.selection()
        if sel:
            skill = self._store.get_skill(sel[0])
            if skill:
                self._add_staged_skill(skill)
        return "break"

    # --- Staged Sequence Management ---

    def _add_staged_skill(self, skill: SkillMapping) -> None:
        step = skill.to_action_step(delay_after_ms=self._default_delay_val())
        self._staged_steps.append(step)
        self._refresh_staged_tree(select_index=len(self._staged_steps) - 1)

    def _get_selected_staged_index(self) -> int | None:
        sel = self._tree.selection()
        if not sel:
            return None
        try:
            idx = int(sel[0])
            if 0 <= idx < len(self._staged_steps):
                return idx
        except ValueError:
            pass
        return None

    def _refresh_staged_tree(self, select_index: int | None = None) -> None:
        self._tree.delete(*self._tree.get_children())
        for idx, step in enumerate(self._staged_steps):
            tag = "odd_row" if idx % 2 else "even_row"
            self._tree.insert(
                "",
                tk.END,
                iid=str(idx),
                values=(
                    idx + 1,
                    step.note or step.display_type(),
                    step.display_detail(),
                    step.delay_after_ms,
                ),
                tags=(tag,),
            )
        count = len(self._staged_steps)
        self._staged_count_lbl.configure(text=f"已录入 {count} 步")
        self._confirm_btn.configure(text=f"✅ 确定并导入方案 ({count} 步)")
        if select_index is not None and 0 <= select_index < count:
            self._tree.selection_set(str(select_index))
            self._tree.see(str(select_index))
            self._single_delay_var.set(str(self._staged_steps[select_index].delay_after_ms))

    def _on_staged_select(self, _event: tk.Event) -> None:
        idx = self._get_selected_staged_index()
        if idx is not None:
            self._single_delay_var.set(str(self._staged_steps[idx].delay_after_ms))

    def _on_undo_last(self) -> None:
        if not self._staged_steps:
            return
        self._staged_steps.pop()
        sel = len(self._staged_steps) - 1 if self._staged_steps else None
        self._refresh_staged_tree(select_index=sel)

    def _on_move_staged(self, delta: int) -> None:
        idx = self._get_selected_staged_index()
        if idx is None:
            return
        new_idx = idx + delta
        if not (0 <= new_idx < len(self._staged_steps)):
            return
        self._staged_steps[idx], self._staged_steps[new_idx] = (
            self._staged_steps[new_idx],
            self._staged_steps[idx],
        )
        self._refresh_staged_tree(select_index=new_idx)

    def _on_remove_staged(self) -> None:
        idx = self._get_selected_staged_index()
        if idx is None:
            return
        self._staged_steps.pop(idx)
        sel = min(idx, len(self._staged_steps) - 1) if self._staged_steps else None
        self._refresh_staged_tree(select_index=sel)

    def _on_clear_staged(self) -> None:
        if not self._staged_steps:
            return
        self._staged_steps.clear()
        self._refresh_staged_tree()

    def _on_apply_all_staged_delays(self) -> None:
        try:
            ms = max(0, int(self._default_delay_var.get().strip()))
        except ValueError:
            messagebox.showwarning("提示", "请输入有效的毫秒数（非负整数）", parent=self)
            return
        for step in self._staged_steps:
            step.delay_after_ms = ms
        self._refresh_staged_tree(select_index=self._get_selected_staged_index())

    def _on_apply_single_staged_delay(self) -> None:
        idx = self._get_selected_staged_index()
        if idx is None:
            return
        try:
            ms = max(0, int(self._single_delay_var.get().strip()))
        except ValueError:
            messagebox.showwarning("提示", "请输入有效的毫秒数（非负整数）", parent=self)
            return
        self._staged_steps[idx].delay_after_ms = ms
        self._refresh_staged_tree(select_index=idx)

    def _on_confirm(self) -> None:
        if not self._staged_steps:
            messagebox.showinfo("提示", "请先点击左侧技能录入至少一个动作，或点击取消关闭窗口", parent=self)
            return
        self.result = (list(self._staged_steps), self._insert_after_var.get())
        self.destroy()


class MacroImportDialog(tk.Toplevel):
    """Popup dialog for pasting FF14-style macros (`/ac "技能名" <wait.3>`), matching against skill library, and importing."""

    def __init__(
        self,
        parent: tk.Misc,
        skill_store: SkillLibraryStore,
        profile_name: str,
        default_delay_ms: int = 500,
        record_mouse_callback: RecordMouseCallback | None = None,
    ) -> None:
        super().__init__(parent)
        self.title(f"📜 宏导入模式 — 目标方案「{profile_name}」")
        self.configure(bg=BG_APP)
        self.geometry("980x650")
        self.minsize(820, 540)
        self.transient(parent)
        self.grab_set()

        self._store = skill_store
        self._profile_name = profile_name
        self._record_mouse_callback = record_mouse_callback

        self._use_macro_wait_var = tk.BooleanVar(value=True)
        self._extra_wait_var = tk.StringVar(value="0")
        self._default_delay_var = tk.StringVar(value=str(max(0, int(default_delay_ms))))
        self._import_mode_var = tk.StringVar(value="append")  # "append" | "replace" | "insert_after"

        self._summary: MacroParseSummary = MacroParseSummary(entries=[], ignored_lines=0)
        self._reparse_after_id: str | None = None
        # Result on confirm: (steps, import_mode)
        self.result: tuple[list[ActionStep], str] | None = None

        self._build_ui()
        self._run_parse()
        self._center_over_parent(parent)

    def _center_over_parent(self, parent: tk.Misc) -> None:
        self.update_idletasks()
        pw = parent.winfo_width()
        ph = parent.winfo_height()
        px = parent.winfo_rootx()
        py = parent.winfo_rooty()
        w = self.winfo_width()
        h = self.winfo_height()
        x = px + (pw - w) // 2
        y = py + (ph - h) // 2
        self.geometry(f"{w}x{h}+{max(0, x)}+{max(0, y)}")

    def _build_ui(self) -> None:
        outer = tk.Frame(self, bg=BG_APP, padx=14, pady=12)
        outer.pack(fill="both", expand=True)

        # Top banner
        banner = tk.Frame(outer, bg=BG_CARD, padx=12, pady=8, highlightbackground=BORDER_SUBTLE, highlightthickness=1)
        banner.pack(fill="x", pady=(0, 10))
        tk.Label(
            banner,
            text=f"📜 宏导入模式  |  目标方案：{self._profile_name}",
            bg=BG_CARD,
            fg="#C084FC",
            font=FONT_TITLE,
        ).pack(side="left")
        _make_btn(
            banner,
            "📚 管理 / 补充映射库",
            self._on_open_library,
            bg="#4F46E5",
            hover_bg="#4338CA",
            pady=3,
        ).pack(side="right")

        # Main split: Left = macro text editor, Right = live parsed skill preview
        split = tk.Frame(outer, bg=BG_APP)
        split.pack(fill="both", expand=True)

        # --- LEFT: Paste Macro Text ---
        left = tk.Frame(
            split,
            bg=BG_CARD,
            width=430,
            padx=10,
            pady=10,
            highlightbackground=BORDER_SUBTLE,
            highlightthickness=1,
        )
        left.pack(side="left", fill="y", padx=(0, 10))
        left.pack_propagate(False)

        l_hdr = tk.Frame(left, bg=BG_CARD)
        l_hdr.pack(fill="x", pady=(0, 6))
        tk.Label(l_hdr, text="1. 粘贴游戏宏文本", bg=BG_CARD, fg=FG_PRIMARY, font=FONT_UI_BOLD).pack(side="left")
        _make_btn(l_hdr, "清空", self._on_clear_text, pady=2, padx=8).pack(side="right")
        _make_btn(
            l_hdr,
            "📋 粘贴剪贴板",
            self._on_paste_clipboard,
            bg=ACCENT_CYAN,
            hover_bg=ACCENT_CYAN_HOVER,
            pady=2,
            padx=8,
        ).pack(side="right", padx=(0, 6))

        tk.Label(
            left,
            text='支持格式示例：/ac "闲静" <wait.3>  /  /ac "掌握" <wait.2>',
            bg=BG_CARD,
            fg=FG_SECONDARY,
            font=("Microsoft YaHei UI", 8),
            anchor="w",
        ).pack(fill="x", pady=(0, 6))

        txt_wrap = tk.Frame(left, bg=BG_INPUT, highlightbackground=BORDER_SUBTLE, highlightthickness=1)
        txt_wrap.pack(fill="both", expand=True)

        self._text = tk.Text(
            txt_wrap,
            bg=BG_INPUT,
            fg=FG_PRIMARY,
            insertbackground=FG_PRIMARY,
            relief="flat",
            font=("Consolas", 10),
            wrap="none",
            padx=8,
            pady=8,
            undo=True,
        )
        self._text.pack(side="left", fill="both", expand=True)
        t_scroll = tk.Scrollbar(txt_wrap, command=self._text.yview)
        t_scroll.pack(side="right", fill="y")
        self._text.configure(yscrollcommand=t_scroll.set)

        self._text.bind("<KeyRelease>", lambda _e: self._schedule_parse())
        self._text.bind("<<Paste>>", lambda _e: self._schedule_parse())

        # Wait & interval parsing options
        opt_card = tk.Frame(left, bg="#162032", padx=10, pady=8, highlightbackground=BORDER_SUBTLE, highlightthickness=1)
        opt_card.pack(fill="x", pady=(8, 0))

        tk.Checkbutton(
            opt_card,
            text="解析宏中的 <wait.N> 作为等待间隔（秒 → 毫秒）",
            variable=self._use_macro_wait_var,
            command=self._run_parse,
            bg="#162032",
            fg=FG_PRIMARY,
            selectcolor=BG_INPUT,
            activebackground="#162032",
            activeforeground=FG_PRIMARY,
            font=("Microsoft YaHei UI", 8, "bold"),
            anchor="w",
        ).pack(fill="x", pady=(0, 6))

        o_row1 = tk.Frame(opt_card, bg="#162032")
        o_row1.pack(fill="x", pady=(0, 4))
        tk.Label(o_row1, text="额外缓冲 (ms)：", bg="#162032", fg=FG_SECONDARY, font=("Microsoft YaHei UI", 8), width=16, anchor="w").pack(side="left")
        tk.Entry(
            o_row1,
            textvariable=self._extra_wait_var,
            bg=BG_INPUT,
            fg=FG_PRIMARY,
            insertbackground=FG_PRIMARY,
            relief="flat",
            width=8,
            font=FONT_MONO,
            justify="center",
        ).pack(side="left", padx=(2, 6), ipady=2)
        tk.Label(o_row1, text="叠加在 <wait.N> 后防卡顿", bg="#162032", fg="#64748B", font=("Microsoft YaHei UI", 8)).pack(side="left")

        o_row2 = tk.Frame(opt_card, bg="#162032")
        o_row2.pack(fill="x")
        tk.Label(o_row2, text="默认间隔 (ms)：", bg="#162032", fg=FG_SECONDARY, font=("Microsoft YaHei UI", 8), width=16, anchor="w").pack(side="left")
        tk.Entry(
            o_row2,
            textvariable=self._default_delay_var,
            bg=BG_INPUT,
            fg=FG_PRIMARY,
            insertbackground=FG_PRIMARY,
            relief="flat",
            width=8,
            font=FONT_MONO,
            justify="center",
        ).pack(side="left", padx=(2, 6), ipady=2)
        tk.Label(o_row2, text="无 <wait> 时使用", bg="#162032", fg="#64748B", font=("Microsoft YaHei UI", 8)).pack(side="left")

        self._extra_wait_var.trace_add("write", lambda *_a: self._schedule_parse())
        self._default_delay_var.trace_add("write", lambda *_a: self._schedule_parse())

        # --- RIGHT: Live Parse & Match Preview ---
        right = tk.Frame(
            split,
            bg=BG_CARD,
            padx=10,
            pady=10,
            highlightbackground=BORDER_SUBTLE,
            highlightthickness=1,
        )
        right.pack(side="left", fill="both", expand=True)

        r_hdr = tk.Frame(right, bg=BG_CARD)
        r_hdr.pack(fill="x", pady=(0, 6))
        tk.Label(r_hdr, text="2. 技能库匹配预览", bg=BG_CARD, fg=FG_PRIMARY, font=FONT_UI_BOLD).pack(side="left")
        self._status_lbl = tk.Label(r_hdr, text="等待粘贴宏...", bg=BG_CARD, fg=FG_SECONDARY, font=FONT_UI_BOLD)
        self._status_lbl.pack(side="right")

        p_wrap = tk.Frame(right, bg=BG_INPUT, highlightbackground=BORDER_SUBTLE, highlightthickness=1)
        p_wrap.pack(fill="both", expand=True)

        cols = ("line", "skill", "binding", "delay")
        self._preview_tree = ttk.Treeview(
            p_wrap,
            columns=cols,
            show="headings",
            style="Macro.Treeview",
            selectmode="browse",
        )
        self._preview_tree.heading("line", text="行")
        self._preview_tree.heading("skill", text="解析技能名")
        self._preview_tree.heading("binding", text="技能库匹配结果")
        self._preview_tree.heading("delay", text="间隔(ms)")

        self._preview_tree.column("line", width=40, anchor="center", stretch=False)
        self._preview_tree.column("skill", width=115, anchor="w")
        self._preview_tree.column("binding", width=220, anchor="w")
        self._preview_tree.column("delay", width=75, anchor="center", stretch=False)

        self._preview_tree.tag_configure("matched_odd", background="#0F172A", foreground="#4ADE80")
        self._preview_tree.tag_configure("matched_even", background="#0B1220", foreground="#4ADE80")
        self._preview_tree.tag_configure("unmatched", background="#3F1522", foreground="#FCA5A5")

        self._preview_tree.pack(side="left", fill="both", expand=True)
        p_scroll = tk.Scrollbar(p_wrap, command=self._preview_tree.yview)
        p_scroll.pack(side="right", fill="y")
        self._preview_tree.configure(yscrollcommand=p_scroll.set)

        # Import target mode selector
        mode_row = tk.Frame(right, bg=BG_CARD)
        mode_row.pack(fill="x", pady=(8, 0))
        tk.Label(mode_row, text="导入位置：", bg=BG_CARD, fg=FG_SECONDARY, font=FONT_UI).pack(side="left")
        for val, lbl in (
            ("append", "追加到末尾"),
            ("replace", "替换当前方案全部步骤"),
            ("insert_after", "插入到选中行下方"),
        ):
            tk.Radiobutton(
                mode_row,
                text=lbl,
                value=val,
                variable=self._import_mode_var,
                bg=BG_CARD,
                fg=FG_PRIMARY,
                selectcolor=BG_INPUT,
                activebackground=BG_CARD,
                activeforeground="#38BDF8",
                font=("Microsoft YaHei UI", 8),
                cursor="hand2",
            ).pack(side="left", padx=(6, 0))

        # Bottom confirm bar
        footer = tk.Frame(outer, bg=BG_APP)
        footer.pack(fill="x", pady=(10, 0))

        tk.Label(
            footer,
            text="提示：若有红色未匹配技能，可点右上角「管理/补充映射库」添加后自动刷新匹配。",
            bg=BG_APP,
            fg=FG_SECONDARY,
            font=("Microsoft YaHei UI", 8),
        ).pack(side="left")

        _make_btn(footer, "取消", self.destroy, bg=BG_HOVER, hover_bg="#475569", width=10, pady=6).pack(side="right")
        self._confirm_btn = _make_btn(
            footer,
            "✅ 确定并导入方案 (0 步)",
            self._on_confirm,
            bg=ACCENT_GREEN,
            hover_bg=ACCENT_GREEN_HOVER,
            padx=16,
            pady=6,
        )
        self._confirm_btn.pack(side="right", padx=(0, 8))

        self._text.focus_set()

    def _on_paste_clipboard(self) -> None:
        try:
            clip = self.clipboard_get()
        except Exception:
            return
        if clip:
            self._text.delete("1.0", tk.END)
            self._text.insert("1.0", clip)
            self._run_parse()

    def _on_clear_text(self) -> None:
        self._text.delete("1.0", tk.END)
        self._run_parse()

    def _on_open_library(self) -> None:
        dlg = SkillLibraryDialog(
            self,
            skill_store=self._store,
            record_mouse_callback=self._record_mouse_callback,
            on_changed=self._run_parse,
        )
        self.wait_window(dlg)
        self._run_parse()

    def _schedule_parse(self) -> None:
        if self._reparse_after_id is not None:
            try:
                self.after_cancel(self._reparse_after_id)
            except Exception:
                pass
        self._reparse_after_id = self.after(60, self._run_parse)

    def _safe_int(self, var: tk.StringVar, fallback: int) -> int:
        try:
            return max(0, int(var.get().strip()))
        except ValueError:
            return fallback

    def _run_parse(self) -> None:
        self._reparse_after_id = None
        if not self.winfo_exists():
            return

        raw_text = self._text.get("1.0", tk.END)
        self._summary = parse_game_macro(
            text=raw_text,
            skills=self._store.skills,
            use_macro_wait=self._use_macro_wait_var.get(),
            default_delay_ms=self._safe_int(self._default_delay_var, 500),
            extra_wait_ms=self._safe_int(self._extra_wait_var, 0),
        )

        self._preview_tree.delete(*self._preview_tree.get_children())
        for idx, entry in enumerate(self._summary.entries):
            if entry.matched_skill is not None:
                binding_str = f"✓ {entry.matched_skill.display_combo()}"
                tag = "matched_odd" if idx % 2 else "matched_even"
            else:
                binding_str = "✗ 技能库中未找到此技能"
                tag = "unmatched"
            self._preview_tree.insert(
                "",
                tk.END,
                iid=str(idx),
                values=(entry.line_no, entry.skill_name, binding_str, entry.delay_ms),
                tags=(tag,),
            )

        matched_cnt = len(self._summary.matched_entries)
        unmatched_cnt = len(self._summary.unmatched_entries)
        if not self._summary.entries:
            self._status_lbl.configure(text="等待粘贴宏...", fg=FG_SECONDARY)
        elif unmatched_cnt == 0:
            self._status_lbl.configure(text=f"✓ 全部匹配成功（共 {matched_cnt} 步）", fg="#4ADE80")
        else:
            self._status_lbl.configure(
                text=f"✓ 匹配 {matched_cnt} 步  |  ✗ 缺失 {unmatched_cnt} 步",
                fg="#F87171",
            )
        self._confirm_btn.configure(text=f"✅ 确定并导入方案 ({matched_cnt} 步)")

    def _on_confirm(self) -> None:
        self._run_parse()
        matched = self._summary.matched_entries
        unmatched = self._summary.unmatched_entries

        if not matched:
            if unmatched:
                missing = "、".join(dict.fromkeys(e.skill_name for e in unmatched))
                messagebox.showwarning(
                    "无可用技能",
                    f"解析到的技能均未在技能映射库中找到：\n{missing}\n\n请先点击右上角「📚 管理 / 补充映射库」添加对应按键映射。",
                    parent=self,
                )
            else:
                messagebox.showinfo("提示", "请先粘贴包含技能指令的宏文本（例如 /ac \"闲静\" <wait.3>）", parent=self)
            return

        if unmatched:
            missing_names = list(dict.fromkeys(e.skill_name for e in unmatched))
            preview_missing = "、".join(missing_names[:10]) + (" 等" if len(missing_names) > 10 else "")
            proceed = messagebox.askyesno(
                "存在未匹配技能",
                f"以下 {len(missing_names)} 个技能未在映射库中找到：\n{preview_missing}\n\n"
                f"是否跳过未匹配项，仅导入已匹配的 {len(matched)} 个步骤？\n"
                f"（点「否」可先去映射库补充缺失技能）",
                parent=self,
            )
            if not proceed:
                return

        steps = self._summary.to_action_steps()
        self.result = (steps, self._import_mode_var.get())
        self.destroy()
