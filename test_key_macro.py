from __future__ import annotations

import sys
import tempfile
import threading
import time
import tkinter as tk
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from models import (
    ACTION_KEY,
    ACTION_MOUSE,
    DEFAULT_SKILL_CATEGORY,
    INPUT_MODE_BACKGROUND,
    ActionStep,
    AppConfigStore,
    ProfileStore,
    SkillLibraryStore,
    parse_game_macro,
)
from overlays import RecordedMousePoint
from runner import STATE_IDLE, STATE_PAUSED, STATE_RUNNING, MacroRunner
from skill_ui import MacroImportDialog, QuickSkillEntryDialog, SkillEditDialog, SkillLibraryDialog
from ui import KeyMacroApp, KeyStepDialog, _normalize_chord
from win32_engine import (
    InputInjector,
    enable_dpi_awareness,
    get_cursor_pos,
    get_virtual_screen_rect,
    key_name_to_vk,
    list_windows,
    tk_event_to_key_name,
)


def test_models_and_persistence() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        store = ProfileStore(Path(tmp) / "profiles.json")
        assert len(store.profiles) == 1

        p = store.create_profile("连招A")
        p.steps.append(ActionStep(action_type=ACTION_KEY, key="Q", delay_after_ms=200))
        p.steps.append(ActionStep(action_type=ACTION_MOUSE, button="left", x=120, y=340, delay_after_ms=800))
        p.steps.append(ActionStep(action_type=ACTION_KEY, key="E", modifiers=["Shift"], delay_after_ms=350))
        store.save()

        # Unified interval
        p.set_all_delays(450)
        assert [s.delay_after_ms for s in p.steps] == [450, 450, 450]
        # Individual interval edit
        p.steps[1].delay_after_ms = 999
        assert [s.delay_after_ms for s in p.steps] == [450, 999, 450]
        store.save()

        # Duplicate & Rename
        dup = store.duplicate_profile(p.id, "连招A复制")
        assert dup is not None and dup.name == "连招A复制"
        assert len(dup.steps) == 3
        assert dup.steps[1].delay_after_ms == 999
        assert store.rename_profile(dup.id, "BOSS爆发连招")
        assert store.get_profile(dup.id).name == "BOSS爆发连招"

        # Reload from disk
        store2 = ProfileStore(Path(tmp) / "profiles.json")
        names = [x.name for x in store2.profiles]
        assert "连招A" in names and "BOSS爆发连招" in names

        # Delete
        assert store2.delete_profile(dup.id)
        assert all(x.name != "BOSS爆发连招" for x in store2.profiles)
    print("[PASS] test_models_and_persistence")


def test_win32_basics_and_background_delivery() -> None:
    import ctypes
    import ctypes.wintypes as wintypes
    from win32_engine import (
        LRESULT,
        WM_KEYDOWN,
        WM_KEYUP,
        WM_LBUTTONDOWN,
        WM_LBUTTONUP,
        WM_MOUSEMOVE,
        kernel32,
        user32,
    )

    enable_dpi_awareness()
    vx, vy, vw, vh = get_virtual_screen_rect()
    assert vw > 0 and vh > 0
    cx, cy = get_cursor_pos()
    assert isinstance(cx, int) and isinstance(cy, int)

    assert key_name_to_vk("A") == ord("A")
    assert key_name_to_vk("F9") == 0x78
    assert key_name_to_vk("Space") == 0x20
    assert tk_event_to_key_name("space", 0x20) == "Space"
    assert tk_event_to_key_name("a", 0x41) == "A"

    wins = list_windows()
    assert isinstance(wins, list)

    # Create a real native Win32 window + child window (NOT foreground/focused)
    # to verify background PostMessage key & child-routed mouse delivery.
    WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)

    class WNDCLASSW(ctypes.Structure):
        _fields_ = [
            ("style", wintypes.UINT),
            ("lpfnWndProc", WNDPROC),
            ("cbClsExtra", ctypes.c_int),
            ("cbWndExtra", ctypes.c_int),
            ("hInstance", wintypes.HINSTANCE),
            ("hIcon", wintypes.HICON),
            ("hCursor", wintypes.HCURSOR),
            ("hbrBackground", wintypes.HBRUSH),
            ("lpszMenuName", wintypes.LPCWSTR),
            ("lpszClassName", wintypes.LPCWSTR),
        ]

    user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.DefWindowProcW.restype = LRESULT
    user32.RegisterClassW.argtypes = [ctypes.POINTER(WNDCLASSW)]
    user32.RegisterClassW.restype = wintypes.ATOM
    user32.CreateWindowExW.argtypes = [
        wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
        ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID,
    ]
    user32.CreateWindowExW.restype = wintypes.HWND
    user32.DestroyWindow.argtypes = [wintypes.HWND]
    user32.DestroyWindow.restype = wintypes.BOOL
    user32.PeekMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT, wintypes.UINT]
    user32.PeekMessageW.restype = wintypes.BOOL
    user32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
    user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
    kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    kernel32.GetModuleHandleW.restype = wintypes.HMODULE

    events: list[tuple[str, int, int, int]] = []

    def _wndproc(hwnd: int, msg: int, wparam: int, lparam: int) -> int:
        if msg in (WM_KEYDOWN, WM_KEYUP):
            events.append(("key", msg, int(wparam), int(lparam)))
        elif msg in (WM_MOUSEMOVE, WM_LBUTTONDOWN, WM_LBUTTONUP):
            x = ctypes.c_short(lparam & 0xFFFF).value
            y = ctypes.c_short((lparam >> 16) & 0xFFFF).value
            events.append(("mouse", msg, x, y))
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    wndproc_cb = WNDPROC(_wndproc)
    hinst = kernel32.GetModuleHandleW(None)
    cls_name = f"KeyMacroTestWin_{int(time.time() * 1000)}"
    wc = WNDCLASSW()
    wc.lpfnWndProc = wndproc_cb
    wc.hInstance = hinst
    wc.lpszClassName = cls_name
    assert user32.RegisterClassW(ctypes.byref(wc))

    WS_OVERLAPPEDWINDOW = 0x00CF0000
    WS_VISIBLE = 0x10000000
    WS_CHILD = 0x40000000
    SW_SHOWNOACTIVATE = 4

    top_hwnd = user32.CreateWindowExW(
        0, cls_name, "BgTestTarget", WS_OVERLAPPEDWINDOW,
        60, 60, 400, 300, None, None, hinst, None,
    )
    assert top_hwnd
    # Child panel offset at (20, 30) inside parent client area
    child_hwnd = user32.CreateWindowExW(
        0, cls_name, "BgChild", WS_CHILD | WS_VISIBLE,
        20, 30, 260, 180, top_hwnd, None, hinst, None,
    )
    assert child_hwnd
    user32.ShowWindow(top_hwnd, SW_SHOWNOACTIVATE)

    injector = InputInjector()
    results: list[tuple[bool, str]] = []

    def _send() -> None:
        time.sleep(0.03)
        results.append(injector.send_key_background(top_hwnd, "K", hold_ms=25))
        time.sleep(0.03)
        # Click at parent client (120, 130) -> should resolve to child client (100, 100)!
        results.append(injector.send_mouse_background(top_hwnd, "left", 120, 130, coord_mode="window", hold_ms=25))

    t = threading.Thread(target=_send, daemon=True)
    t.start()

    msg = wintypes.MSG()
    deadline = time.monotonic() + 1.0
    while t.is_alive() or time.monotonic() < deadline:
        while user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
        if not t.is_alive() and any(e[0] == "mouse" and e[1] == WM_LBUTTONUP for e in events):
            break
        time.sleep(0.01)

    user32.DestroyWindow(top_hwnd)

    assert len(results) == 2 and all(ok for ok, _ in results), f"Injection failed: {results}"
    key_downs = [e for e in events if e[0] == "key" and e[1] == WM_KEYDOWN and e[2] == ord("K")]
    key_ups = [e for e in events if e[0] == "key" and e[1] == WM_KEYUP and e[2] == ord("K")]
    mouse_downs = [e for e in events if e[0] == "mouse" and e[1] == WM_LBUTTONDOWN]
    mouse_ups = [e for e in events if e[0] == "mouse" and e[1] == WM_LBUTTONUP]

    assert len(key_downs) == 1 and len(key_ups) == 1, f"Key events mismatch: {events}"
    assert (key_downs[0][3] >> 16) & 0xFF != 0, "Expected non-zero hardware scan code in WM_KEYDOWN lParam"
    assert len(mouse_downs) == 1 and len(mouse_ups) == 1, f"Mouse events mismatch: {events}"
    assert (mouse_downs[0][2], mouse_downs[0][3]) == (100, 100), f"Expected child coords (100, 100), got {mouse_downs[0][2:]}"
    print(f"[PASS] test_win32_basics_and_background_delivery (child click={mouse_downs[0][2:]}, key_sc={hex((key_downs[0][3] >> 16) & 0xFF)})")


def test_runner_loops_and_pause_resume() -> None:
    root = tk.Tk()
    root.geometry("200x150+10+10")
    root.lower()
    root.update()
    hwnd = root.winfo_id()

    injector = InputInjector()
    states: list[str] = []
    steps_seen: list[tuple[int, int | None]] = []

    runner = MacroRunner(
        injector=injector,
        on_state_change=lambda s: states.append(s),
        on_progress=lambda loop_n, _tot, step_idx: steps_seen.append((loop_n, step_idx)),
    )

    steps = [
        ActionStep(action_type=ACTION_KEY, key="1", hold_ms=15, delay_after_ms=60),
        ActionStep(action_type=ACTION_KEY, key="2", hold_ms=15, delay_after_ms=60),
    ]

    ok, msg = runner.start(hwnd, steps, loop_count=2, input_mode=INPUT_MODE_BACKGROUND, profile_name="测试")
    assert ok, msg

    # Pause briefly, check state, then resume
    time.sleep(0.05)
    runner.pause()
    assert runner.state == STATE_PAUSED
    time.sleep(0.08)
    runner.resume()
    assert runner.state == STATE_RUNNING

    deadline = time.monotonic() + 3.0
    while runner.state != STATE_IDLE and time.monotonic() < deadline:
        root.update()
        time.sleep(0.01)
    root.destroy()

    assert runner.state == STATE_IDLE
    executed_step_events = [x for x in steps_seen if x[1] is not None]
    assert executed_step_events == [(1, 0), (1, 1), (2, 0), (2, 1)], f"Unexpected sequence: {executed_step_events}"
    assert STATE_PAUSED in states
    print("[PASS] test_runner_loops_and_pause_resume")


def test_gui_smoke() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = tk.Tk()
        app = KeyMacroApp(root, data_dir=Path(tmp), entry_script=str(APP_DIR / "main.py"))
        root.update()

        # Verify profile operations & unified interval in UI
        app._all_delay_var.set("333")
        app._on_apply_all_delays()
        assert all(s.delay_after_ms == 333 for s in app.current_profile.steps)

        # Select step 0 and adjust individual interval
        app._tree.selection_set("0")
        app._single_delay_var.set("777")
        app._on_apply_single_delay()
        assert app.current_profile.steps[0].delay_after_ms == 777
        assert app.current_profile.steps[1].delay_after_ms == 333

        # Move last step to top via 置顶
        last_idx = len(app.current_profile.steps) - 1
        last_step_id = app.current_profile.steps[last_idx].id
        app._tree.selection_set(str(last_idx))
        app._on_move_step_top()
        assert app.current_profile.steps[0].id == last_step_id

        app._on_close()
    print("[PASS] test_gui_smoke")


def test_key_combo_recording() -> None:
    assert _normalize_chord(["Q"]) == ([], "Q")
    assert _normalize_chord(["Shift"]) == ([], "Shift")
    assert _normalize_chord(["Ctrl", "A"]) == (["Ctrl"], "A")
    assert _normalize_chord(["Shift", "Ctrl", "1"]) == (["Ctrl", "Shift"], "1")
    assert _normalize_chord(["W", "Space"]) == (["W"], "Space")
    assert _normalize_chord(["Ctrl", "Ctrl", "A"]) == (["Ctrl"], "A")

    # Simulate real KeyPress / KeyRelease chord events in KeyStepDialog
    from types import SimpleNamespace

    root = tk.Tk()
    dlg = KeyStepDialog(root, step=None, default_delay_ms=250)
    root.update()
    assert dlg._listening is True

    # Simulate holding Ctrl (with auto-repeat) + Shift + pressing Q, then releasing all
    dlg._on_key_press(SimpleNamespace(keysym="Control_L", keycode=0x11))
    dlg._on_key_press(SimpleNamespace(keysym="Control_L", keycode=0x11))
    dlg._on_key_press(SimpleNamespace(keysym="Shift_L", keycode=0x10))
    dlg._on_key_press(SimpleNamespace(keysym="q", keycode=0x51))
    assert dlg._listening is True  # still waiting until keys released

    # Release Q while still holding Ctrl+Shift
    dlg._is_vk_physically_down = lambda k: k in ("Ctrl", "Shift")
    dlg._on_key_release(SimpleNamespace(keysym="q", keycode=0x51))
    assert dlg._listening is True

    # Release Shift & Ctrl
    dlg._is_vk_physically_down = lambda k: False
    dlg._on_key_release(SimpleNamespace(keysym="Shift_L", keycode=0x10))
    assert dlg._listening is False
    assert dlg._recorded_mods == ["Ctrl", "Shift"]
    assert dlg._recorded_key == "Q"

    dlg._on_confirm()
    assert dlg.result is not None
    assert dlg.result.modifiers == ["Ctrl", "Shift"]
    assert dlg.result.key == "Q"
    assert dlg.result.display_detail() == "Ctrl + Shift + Q"

    # Verify unified KeyStepDialog also records mouse actions inside the same dialog
    dlg_m = KeyStepDialog(root, step=None, default_delay_ms=400)
    root.update()
    dlg_m._action_type_var.set(ACTION_MOUSE)
    dlg_m._on_action_type_changed()
    dlg_m._recorded_point = RecordedMousePoint(x=210, y=320, screen_x=310, screen_y=420, coord_mode="window")
    dlg_m._on_confirm()
    assert dlg_m.result is not None
    assert dlg_m.result.action_type == ACTION_MOUSE and (dlg_m.result.x, dlg_m.result.y) == (210, 320)

    # Also verify Chinese IME VK_PROCESSKEY (0xE5) fallback for Shift+1 / 4 / 6 / 9
    import ui as ui_mod
    orig_get_phys = ui_mod.get_physically_pressed_keys
    try:
        for digit in ("1", "4", "6", "9", "0"):
            dlg2 = KeyStepDialog(root, step=None)
            root.update()
            ui_mod.get_physically_pressed_keys = lambda d=digit: ["Shift", d]
            dlg2._on_key_press(SimpleNamespace(keysym="??", keycode=0xE5))
            ui_mod.get_physically_pressed_keys = lambda: []
            dlg2._is_vk_physically_down = lambda _k: False
            dlg2._on_key_release(SimpleNamespace(keysym="Shift_L", keycode=0x10))
            assert dlg2._recorded_mods == ["Shift"] and dlg2._recorded_key == digit, (
                f"Failed IME Shift+{digit}: mods={dlg2._recorded_mods}, key={dlg2._recorded_key}"
            )
            dlg2.destroy()
    finally:
        ui_mod.get_physically_pressed_keys = orig_get_phys

    root.destroy()
    print("[PASS] test_key_combo_recording")


def test_skill_library_and_quick_entry() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        skill_path = Path(tmp) / "skills.json"
        store = SkillLibraryStore(skill_path)

        # Category CRUD + Keyboard & Mouse skill mappings
        ok, cat = store.add_category("爆发连招")
        assert ok and cat == "爆发连招"
        s1 = store.add_skill("炎爆术", key="1", modifiers=["Shift"], category="爆发连招", hold_ms=45, note="大招")
        s2 = store.add_skill(
            "点击确认按钮",
            category="辅助/保命",
            action_type=ACTION_MOUSE,
            button="right",
            x=320,
            y=480,
            screen_x=420,
            screen_y=580,
            coord_mode="window",
            hold_ms=50,
            note="弹窗按钮",
        )

        # Rename category migrates skills cleanly
        ok, new_cat = store.rename_category("爆发连招", "核心输出")
        assert ok and new_cat == "核心输出"
        assert store.get_skill(s1.id).category == "核心输出"

        # Reload from disk and verify mouse fields survived JSON persistence
        store2 = SkillLibraryStore(skill_path)
        assert len(store2.skills) == 2
        reloaded_mouse = store2.get_skill(s2.id)
        assert reloaded_mouse is not None
        assert reloaded_mouse.action_type == ACTION_MOUSE
        assert reloaded_mouse.button == "right"
        assert (reloaded_mouse.x, reloaded_mouse.y) == (320, 480)
        assert reloaded_mouse.coord_mode == "window"
        assert len(store2.list_skills(category="核心输出")) == 1
        assert len(store2.list_skills(keyword="Shift + 1")) == 1

        # Delete category safely moves skills to DEFAULT_SKILL_CATEGORY
        ok, _ = store2.delete_category("核心输出")
        assert ok
        assert store2.get_skill(s1.id).category == DEFAULT_SKILL_CATEGORY

        # GUI integration: KeyMacroApp automatically migrates legacy profiles.json/skills.json into config.json!
        root = tk.Tk()
        app = KeyMacroApp(root, data_dir=Path(tmp), entry_script=str(APP_DIR / "main.py"))
        root.update()
        assert (Path(tmp) / "config.json").exists()

        skill_fire = app.skill_store.get_skill(s1.id)
        skill_click = app.skill_store.get_skill(s2.id)
        assert skill_fire is not None and skill_click is not None

        # Test QuickSkillEntryDialog popup: stage 3 actions (key + mouse + key), adjust delay, confirm, import all
        initial_len = len(app.current_profile.steps)
        q_dlg = QuickSkillEntryDialog(
            root,
            skill_store=app.skill_store,
            profile_name=app.current_profile.name,
            default_delay_ms=300,
            record_mouse_callback=app._launch_mouse_recorder,
        )
        root.update()
        q_dlg._add_staged_skill(skill_fire)
        q_dlg._add_staged_skill(skill_click)
        q_dlg._add_staged_skill(skill_fire)
        assert len(q_dlg._staged_steps) == 3

        # Modify interval of staged step #2
        q_dlg._tree.selection_set("1")
        q_dlg._single_delay_var.set("750")
        q_dlg._on_apply_single_staged_delay()
        assert q_dlg._staged_steps[1].delay_after_ms == 750

        # Confirm popup -> closes and returns all staged steps
        q_dlg._on_confirm()
        assert q_dlg.result is not None
        imported_steps, insert_after = q_dlg.result
        assert insert_after is False and len(imported_steps) == 3

        app._import_steps_into_active_profile(imported_steps, insert_after_selected=insert_after)
        assert len(app.current_profile.steps) == initial_len + 3
        tail = app.current_profile.steps[-3:]
        assert tail[0].action_type == ACTION_KEY and tail[0].modifiers == ["Shift"] and tail[0].key == "1"
        assert tail[1].action_type == ACTION_MOUSE and tail[1].button == "right" and (tail[1].x, tail[1].y) == (320, 480)
        assert tail[1].delay_after_ms == 750
        assert "点击确认按钮" in tail[1].note

        # Test SkillLibraryDialog & SkillEditDialog creating a mouse skill via recorded point
        lib_dlg = SkillLibraryDialog(root, app.skill_store, record_mouse_callback=app._launch_mouse_recorder)
        root.update()
        edit_dlg = SkillEditDialog(lib_dlg, app.skill_store, record_mouse_callback=app._launch_mouse_recorder)
        root.update()
        edit_dlg._name_var.set("点NPC对话")
        edit_dlg._action_type_var.set(ACTION_MOUSE)
        edit_dlg._on_action_type_changed()
        edit_dlg._recorded_point = RecordedMousePoint(x=600, y=400, screen_x=650, screen_y=450, coord_mode="window")
        edit_dlg._on_confirm()
        assert edit_dlg.result is not None
        assert edit_dlg.result.action_type == ACTION_MOUSE and (edit_dlg.result.x, edit_dlg.result.y) == (600, 400)
        lib_dlg.destroy()

        app._on_close()
    print("[PASS] test_skill_library_and_quick_entry")


def test_unified_config_and_import_export() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)

        # 1. Verify automatic migration from legacy profiles.json + skills.json
        legacy_dir = tmp_dir / "legacy_user"
        legacy_dir.mkdir()
        p_store = ProfileStore(legacy_dir / "profiles.json")
        p_legacy = p_store.create_profile("旧版最终幻想方案")
        p_legacy.steps.append(ActionStep(action_type=ACTION_KEY, key="1", modifiers=["Shift"], note="炎爆"))
        p_store.save()

        s_store = SkillLibraryStore(legacy_dir / "skills.json")
        s_store.add_category("黑魔技能")
        s_store.add_skill("火4", key="4", modifiers=["Shift"], category="黑魔技能")
        s_store.add_skill("点确认", action_type=ACTION_MOUSE, button="left", x=500, y=600, category="黑魔技能")

        unified = AppConfigStore(legacy_dir / "config.json")
        assert (legacy_dir / "config.json").exists()
        assert any(p.name == "旧版最终幻想方案" for p in unified.profiles)
        assert len(unified.skills) == 2
        assert "黑魔技能" in unified.categories

        # 2. Export to a shareable single JSON file
        shared_file = tmp_dir / "shared_ff_config.json"
        unified.export_to_file(shared_file)
        preview = AppConfigStore.inspect_file(shared_file)
        assert preview.profile_count == len(unified.profiles)
        assert preview.skill_count == 2
        assert preview.category_count >= 1

        # 3. Friend imports into their own config via MERGE mode
        friend_dir = tmp_dir / "friend_user"
        friend_store = AppConfigStore(friend_dir / "config.json")
        friend_store.create_profile("朋友自己的方案")
        friend_store.add_skill("火4", key="4", modifiers=["Shift"], category="黑魔技能")  # intentional duplicate
        orig_profile_count = len(friend_store.profiles)

        res_merge = friend_store.import_from_file(shared_file, mode="merge")
        assert res_merge.added_profiles == preview.profile_count
        assert res_merge.added_skills == 1  # only 点确认 added
        assert res_merge.skipped_skills == 1  # 火4 deduplicated
        assert len(friend_store.profiles) == orig_profile_count + preview.profile_count
        assert any(p.name == "朋友自己的方案" for p in friend_store.profiles)
        assert any(p.name == "旧版最终幻想方案" for p in friend_store.profiles)

        # 4. Friend imports via REPLACE mode
        res_replace = friend_store.import_from_file(shared_file, mode="replace")
        assert res_replace.added_profiles == preview.profile_count
        assert res_replace.added_skills == 2
        assert all(p.name != "朋友自己的方案" for p in friend_store.profiles)
        assert len(friend_store.skills) == 2
    print("[PASS] test_unified_config_and_import_export")


def test_game_macro_import() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        store = AppConfigStore(Path(tmp) / "config.json")
        store.add_skill("闲静", key="1", modifiers=["Shift"], category="生产技能")
        store.add_skill("掌握", key="2", modifiers=["Shift"], category="生产技能")
        store.add_skill("崇敬", key="3", modifiers=[], category="生产技能")
        store.add_skill("确认按钮", action_type=ACTION_MOUSE, button="left", x=400, y=500, category="生产技能")

        macro_text = """
/micon "制作"
/ac "闲静" <wait.3>
/ac "掌握" <wait.2>
/ac “崇敬” <wait.2>
/ac "确认按钮"
/wait 1.5
/ac "未录入技能" <wait.3>
/echo 制作完成 <se.1>
"""
        summary = parse_game_macro(
            macro_text,
            store.skills,
            use_macro_wait=True,
            default_delay_ms=500,
            extra_wait_ms=100,
        )
        assert summary.ignored_lines == 2  # /micon and /echo
        assert len(summary.matched_entries) == 4
        assert len(summary.unmatched_entries) == 1
        assert summary.unmatched_entries[0].skill_name == "未录入技能"

        steps = summary.to_action_steps()
        assert [(s.key, s.modifiers, s.delay_after_ms) for s in steps[:3]] == [
            ("1", ["Shift"], 3100),
            ("2", ["Shift"], 2100),
            ("3", [], 2100),
        ]
        assert steps[3].action_type == ACTION_MOUSE and (steps[3].x, steps[3].y) == (400, 500)
        assert steps[3].delay_after_ms == 1600  # standalone /wait 1.5 + 100ms extra

        # Test MacroImportDialog GUI & replace-all import into active profile
        root = tk.Tk()
        app = KeyMacroApp(root, data_dir=Path(tmp), entry_script=str(APP_DIR / "main.py"))
        root.update()

        dlg = MacroImportDialog(
            root,
            skill_store=app.skill_store,
            profile_name=app.current_profile.name,
            default_delay_ms=500,
            record_mouse_callback=app._launch_mouse_recorder,
        )
        dlg._text.insert(
            "1.0",
            '/ac "闲静" <wait.3>\n/ac "掌握" <wait.2>\n/ac "崇敬" <wait.2>\n',
        )
        dlg._import_mode_var.set("replace")
        dlg._run_parse()
        assert len(dlg._summary.matched_entries) == 3
        assert len(dlg._summary.unmatched_entries) == 0
        dlg._on_confirm()
        assert dlg.result is not None
        imported_steps, mode = dlg.result
        assert mode == "replace" and len(imported_steps) == 3

        app._import_steps_into_active_profile(imported_steps, replace_all=True, source_label="宏导入")
        assert len(app.current_profile.steps) == 3
        assert [s.delay_after_ms for s in app.current_profile.steps] == [3000, 2000, 2000]
        assert [s.note for s in app.current_profile.steps] == ["闲静", "掌握", "崇敬"]

        app._on_close()
    print("[PASS] test_game_macro_import")


if __name__ == "__main__":
    test_models_and_persistence()
    test_win32_basics_and_background_delivery()
    test_runner_loops_and_pause_resume()
    test_key_combo_recording()
    test_skill_library_and_quick_entry()
    test_unified_config_and_import_export()
    test_game_macro_import()
    test_gui_smoke()
    print("ALL TESTS PASSED!")
