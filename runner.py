from __future__ import annotations

import copy
import threading
import time
from typing import Callable

from models import (
    ACTION_KEY,
    ACTION_MOUSE,
    INPUT_MODE_FOREGROUND,
    INPUT_MODE_HYBRID,
    ActionStep,
)
from win32_engine import InputInjector, is_window_valid


STATE_IDLE = "idle"
STATE_RUNNING = "running"
STATE_PAUSED = "paused"


class MacroRunner:
    """Executes a sequence of ActionSteps in a background thread with pause/stop."""

    def __init__(
        self,
        injector: InputInjector,
        on_state_change: Callable[[str], None] | None = None,
        on_progress: Callable[[int, int, int | None], None] | None = None,
        on_log: Callable[[str], None] | None = None,
    ) -> None:
        self._injector = injector
        self._on_state_change = on_state_change
        self._on_progress = on_progress  # (current_loop, total_loops, step_index_or_None)
        self._on_log = on_log

        self._lock = threading.Lock()
        self._state = STATE_IDLE
        self._stop_event = threading.Event()
        self._pause_event = threading.Event()
        self._pause_event.set()  # set = not paused
        self._thread: threading.Thread | None = None

    @property
    def state(self) -> str:
        with self._lock:
            return self._state

    @property
    def is_active(self) -> bool:
        return self.state in (STATE_RUNNING, STATE_PAUSED)

    def _set_state(self, new_state: str) -> None:
        with self._lock:
            self._state = new_state
        if self._on_state_change:
            self._on_state_change(new_state)

    def _emit_log(self, text: str) -> None:
        if self._on_log:
            ts = time.strftime("%H:%M:%S")
            self._on_log(f"[{ts}] {text}")

    def _emit_progress(self, current_loop: int, total_loops: int, step_idx: int | None) -> None:
        if self._on_progress:
            self._on_progress(current_loop, total_loops, step_idx)

    def start(
        self,
        hwnd: int,
        steps: list[ActionStep],
        loop_count: int,
        input_mode: str,
        profile_name: str = "",
    ) -> tuple[bool, str]:
        if self.is_active:
            return False, "当前已有方案正在执行"
        if not is_window_valid(hwnd):
            return False, "请先绑定一个有效的目标主程序窗口"
        if not steps:
            return False, "当前方案没有任何动作步骤，请先添加按键或鼠标点击"

        snapshot = copy.deepcopy(steps)
        safe_loops = max(0, int(loop_count))

        self._stop_event.clear()
        self._pause_event.set()
        self._set_state(STATE_RUNNING)

        self._thread = threading.Thread(
            target=self._run_worker,
            args=(hwnd, snapshot, safe_loops, input_mode, profile_name),
            name="MacroRunner",
            daemon=True,
        )
        self._thread.start()
        return True, "开始执行"

    def pause(self) -> None:
        if self.state == STATE_RUNNING:
            self._pause_event.clear()
            self._set_state(STATE_PAUSED)
            self._emit_log("已暂停执行（按继续或 F9 恢复）")

    def resume(self) -> None:
        if self.state == STATE_PAUSED:
            self._pause_event.set()
            self._set_state(STATE_RUNNING)
            self._emit_log("继续执行")

    def toggle_pause(self) -> None:
        if self.state == STATE_RUNNING:
            self.pause()
        elif self.state == STATE_PAUSED:
            self.resume()

    def stop(self) -> None:
        if self.is_active:
            self._stop_event.set()
            self._pause_event.set()
            self._emit_log("正在停止执行...")

    def execute_single_step(
        self,
        hwnd: int,
        step: ActionStep,
        input_mode: str,
    ) -> tuple[bool, str]:
        if step.action_type == ACTION_KEY:
            if input_mode == INPUT_MODE_FOREGROUND:
                return self._injector.send_key_foreground(
                    hwnd, step.key, step.modifiers, step.hold_ms
                )
            return self._injector.send_key_background(
                hwnd, step.key, step.modifiers, step.hold_ms
            )
        if step.action_type == ACTION_MOUSE:
            if input_mode in (INPUT_MODE_FOREGROUND, INPUT_MODE_HYBRID):
                return self._injector.send_mouse_foreground(
                    hwnd, step.button, step.x, step.y, step.coord_mode, step.hold_ms
                )
            return self._injector.send_mouse_background(
                hwnd, step.button, step.x, step.y, step.coord_mode, step.hold_ms
            )
        return False, f"未知动作类型: {step.action_type}"

    def _wait_if_paused(self) -> bool:
        """Blocks while paused. Returns False if stopped."""
        while not self._pause_event.is_set():
            if self._stop_event.is_set():
                return False
            time.sleep(0.025)
        return not self._stop_event.is_set()

    def _interruptible_sleep(self, ms: int) -> bool:
        """Sleep for `ms` milliseconds, pausing cleanly or aborting immediately on stop."""
        remaining = max(0.0, ms / 1000.0)
        while remaining > 0:
            if self._stop_event.is_set():
                return False
            if not self._pause_event.is_set():
                if not self._wait_if_paused():
                    return False
                continue
            chunk = min(0.025, remaining)
            t0 = time.monotonic()
            time.sleep(chunk)
            elapsed = time.monotonic() - t0
            remaining -= elapsed
        return not self._stop_event.is_set()

    def _run_worker(
        self,
        hwnd: int,
        steps: list[ActionStep],
        total_loops: int,
        input_mode: str,
        profile_name: str,
    ) -> None:
        loop_desc = "无限循环" if total_loops == 0 else f"共 {total_loops} 轮"
        if input_mode == INPUT_MODE_FOREGROUND:
            mode_desc = "自动前置+硬件模拟"
        elif input_mode == INPUT_MODE_HYBRID:
            mode_desc = "混合模式(键盘后台+鼠标硬件)"
        else:
            mode_desc = "后台静默"
        self._emit_log(f"开始执行方案「{profile_name}」({loop_desc} | {mode_desc} | {len(steps)} 步)")

        completed_loops = 0
        try:
            loop_num = 0
            while not self._stop_event.is_set():
                if total_loops > 0 and loop_num >= total_loops:
                    break
                loop_num += 1

                for idx, step in enumerate(steps):
                    if not self._wait_if_paused():
                        break

                    if not is_window_valid(hwnd):
                        self._emit_log("目标主程序窗口已关闭，执行自动停止")
                        self._stop_event.set()
                        break

                    self._emit_progress(loop_num, total_loops, idx)
                    ok, msg = self.execute_single_step(hwnd, step, input_mode)
                    if not ok:
                        self._emit_log(f"第 {loop_num} 轮步骤 {idx + 1} 失败：{msg}")
                        self._stop_event.set()
                        break

                    # Determine whether we should wait after this step:
                    # Wait between consecutive steps, AND wait after the last step if another loop will follow.
                    is_last_step = idx == len(steps) - 1
                    has_next_loop = (total_loops == 0) or (loop_num < total_loops)
                    if (not is_last_step or has_next_loop) and step.delay_after_ms > 0:
                        if not self._interruptible_sleep(step.delay_after_ms):
                            break

                if not self._stop_event.is_set():
                    completed_loops = loop_num

            if self._stop_event.is_set():
                self._emit_log(f"方案已停止（已完成 {completed_loops} 轮）")
            else:
                self._emit_log(f"方案执行完成！共完成 {completed_loops} 轮")
        except Exception as exc:
            self._emit_log(f"执行异常：{exc}")
        finally:
            self._emit_progress(completed_loops, total_loops, None)
            self._set_state(STATE_IDLE)
