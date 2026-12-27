from __future__ import annotations

import ctypes
import ctypes.wintypes as wintypes
import os
import sys
import threading
import time
from dataclasses import dataclass
from typing import Callable

# ---------------------------------------------------------------------------
# Win32 types & DLL handles (64-bit safe)
# ---------------------------------------------------------------------------

IS_64BIT = ctypes.sizeof(ctypes.c_void_p) == 8
ULONG_PTR = ctypes.c_uint64 if IS_64BIT else ctypes.c_uint32
LRESULT = ctypes.c_ssize_t

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
shell32 = ctypes.WinDLL("shell32", use_last_error=True)
advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
try:
    imm32 = ctypes.WinDLL("imm32", use_last_error=True)
    imm32.ImmAssociateContextEx.argtypes = [wintypes.HWND, wintypes.HANDLE, wintypes.DWORD]
    imm32.ImmAssociateContextEx.restype = wintypes.BOOL
except Exception:
    imm32 = None

IACE_DEFAULT = 0x0010

# Constants
WM_SETCURSOR = 0x0020
HTCLIENT = 1
WM_MOUSEMOVE = 0x0200
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
WM_LBUTTONDBLCLK = 0x0203
WM_RBUTTONDOWN = 0x0204
WM_RBUTTONUP = 0x0205
WM_MBUTTONDOWN = 0x0207
WM_MBUTTONUP = 0x0208

WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
WM_SYSKEYDOWN = 0x0104
WM_SYSKEYUP = 0x0105

MK_LBUTTON = 0x0001
MK_RBUTTON = 0x0002
MK_MBUTTON = 0x0010

MAPVK_VK_TO_VSC = 0

SW_RESTORE = 9
GA_ROOT = 2

CWP_SKIPINVISIBLE = 0x0001
CWP_SKIPDISABLED = 0x0002
CWP_SKIPTRANSPARENT = 0x0004

SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79

INPUT_MOUSE = 0
INPUT_KEYBOARD = 1

KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_SCANCODE = 0x0008

MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
MOUSEEVENTF_VIRTUALDESK = 0x4000
MOUSEEVENTF_ABSOLUTE = 0x8000

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
TOKEN_QUERY = 0x0008
TokenElevation = 20

# Structs for SendInput
class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", wintypes.DWORD),
        ("wParamL", wintypes.WORD),
        ("wParamH", wintypes.WORD),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [
        ("mi", MOUSEINPUT),
        ("ki", KEYBDINPUT),
        ("hi", HARDWAREINPUT),
    ]


class INPUT(ctypes.Structure):
    _anonymous_ = ("_u",)
    _fields_ = [
        ("type", wintypes.DWORD),
        ("_u", _INPUT_UNION),
    ]


class TOKEN_ELEVATION(ctypes.Structure):
    _fields_ = [("TokenIsElevated", wintypes.DWORD)]


# Function signatures
WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

user32.EnumWindows.argtypes = [WNDENUMPROC, wintypes.LPARAM]
user32.EnumWindows.restype = wintypes.BOOL

user32.IsWindow.argtypes = [wintypes.HWND]
user32.IsWindow.restype = wintypes.BOOL

user32.IsWindowVisible.argtypes = [wintypes.HWND]
user32.IsWindowVisible.restype = wintypes.BOOL

user32.IsIconic.argtypes = [wintypes.HWND]
user32.IsIconic.restype = wintypes.BOOL

user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
user32.GetWindowTextLengthW.restype = ctypes.c_int

user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetWindowTextW.restype = ctypes.c_int

user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetClassNameW.restype = ctypes.c_int

user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.GetWindowThreadProcessId.restype = wintypes.DWORD

user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.GetWindowRect.restype = wintypes.BOOL

user32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.GetClientRect.restype = wintypes.BOOL

user32.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
user32.ClientToScreen.restype = wintypes.BOOL

user32.ScreenToClient.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
user32.ScreenToClient.restype = wintypes.BOOL

user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
user32.GetCursorPos.restype = wintypes.BOOL

user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
user32.SetCursorPos.restype = wintypes.BOOL

user32.WindowFromPoint.argtypes = [wintypes.POINT]
user32.WindowFromPoint.restype = wintypes.HWND

user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
user32.GetAncestor.restype = wintypes.HWND

user32.ChildWindowFromPointEx.argtypes = [wintypes.HWND, wintypes.POINT, wintypes.UINT]
user32.ChildWindowFromPointEx.restype = wintypes.HWND

user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.PostMessageW.restype = wintypes.BOOL

user32.MapVirtualKeyW.argtypes = [wintypes.UINT, wintypes.UINT]
user32.MapVirtualKeyW.restype = wintypes.UINT

user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
user32.SendInput.restype = wintypes.UINT

user32.GetForegroundWindow.argtypes = []
user32.GetForegroundWindow.restype = wintypes.HWND

user32.SetForegroundWindow.argtypes = [wintypes.HWND]
user32.SetForegroundWindow.restype = wintypes.BOOL

user32.BringWindowToTop.argtypes = [wintypes.HWND]
user32.BringWindowToTop.restype = wintypes.BOOL

user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.ShowWindow.restype = wintypes.BOOL

user32.SwitchToThisWindow.argtypes = [wintypes.HWND, wintypes.BOOL]
user32.SwitchToThisWindow.restype = None

user32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
user32.AttachThreadInput.restype = wintypes.BOOL

user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
user32.GetAsyncKeyState.restype = ctypes.c_short

user32.GetSystemMetrics.argtypes = [ctypes.c_int]
user32.GetSystemMetrics.restype = ctypes.c_int

kernel32.GetCurrentThreadId.argtypes = []
kernel32.GetCurrentThreadId.restype = wintypes.DWORD

kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
kernel32.OpenProcess.restype = wintypes.HANDLE

kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.CloseHandle.restype = wintypes.BOOL

kernel32.QueryFullProcessImageNameW.argtypes = [
    wintypes.HANDLE,
    wintypes.DWORD,
    wintypes.LPWSTR,
    ctypes.POINTER(wintypes.DWORD),
]
kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL

advapi32.OpenProcessToken.argtypes = [
    wintypes.HANDLE,
    wintypes.DWORD,
    ctypes.POINTER(wintypes.HANDLE),
]
advapi32.OpenProcessToken.restype = wintypes.BOOL

advapi32.GetTokenInformation.argtypes = [
    wintypes.HANDLE,
    ctypes.c_int,
    ctypes.c_void_p,
    wintypes.DWORD,
    ctypes.POINTER(wintypes.DWORD),
]
advapi32.GetTokenInformation.restype = wintypes.BOOL

shell32.IsUserAnAdmin.argtypes = []
shell32.IsUserAnAdmin.restype = wintypes.BOOL

shell32.ShellExecuteW.argtypes = [
    wintypes.HWND,
    wintypes.LPCWSTR,
    wintypes.LPCWSTR,
    wintypes.LPCWSTR,
    wintypes.LPCWSTR,
    ctypes.c_int,
]
shell32.ShellExecuteW.restype = wintypes.HINSTANCE


# ---------------------------------------------------------------------------
# Virtual Key Maps
# ---------------------------------------------------------------------------

VK_MAP: dict[str, int] = {
    **{chr(c): c for c in range(ord("A"), ord("Z") + 1)},
    **{str(d): ord(str(d)) for d in range(10)},
    **{f"F{i}": 0x6F + i for i in range(1, 13)},
    **{f"Num{d}": 0x60 + d for d in range(10)},
    "Num*": 0x6A,
    "Num+": 0x6B,
    "Num-": 0x6D,
    "Num.": 0x6E,
    "Num/": 0x6F,
    "Space": 0x20,
    "Enter": 0x0D,
    "Tab": 0x09,
    "Esc": 0x1B,
    "Backspace": 0x08,
    "Delete": 0x2E,
    "Insert": 0x2D,
    "Home": 0x24,
    "End": 0x23,
    "PageUp": 0x21,
    "PageDown": 0x22,
    "Up": 0x26,
    "Down": 0x28,
    "Left": 0x25,
    "Right": 0x27,
    "Shift": 0x10,
    "Ctrl": 0x11,
    "Alt": 0x12,
    "Win": 0x5B,
    "CapsLock": 0x14,
    "PrintScreen": 0x2C,
    "Pause": 0x13,
    "-": 0xBD,
    "=": 0xBB,
    "[": 0xDB,
    "]": 0xDD,
    "\\": 0xDC,
    ";": 0xBA,
    "'": 0xDE,
    ",": 0xBC,
    ".": 0xBE,
    "/": 0xBF,
    "`": 0xC0,
}

# Reverse map from VK code to canonical key name
VK_TO_NAME: dict[int, str] = {vk: name for name, vk in VK_MAP.items()}
# Also map Left/Right modifier VKs to canonical modifier names
VK_TO_NAME.update(
    {
        0xA0: "Shift",  # VK_LSHIFT
        0xA1: "Shift",  # VK_RSHIFT
        0xA2: "Ctrl",   # VK_LCONTROL
        0xA3: "Ctrl",   # VK_RCONTROL
        0xA4: "Alt",    # VK_LMENU
        0xA5: "Alt",    # VK_RMENU
        0x5C: "Win",    # VK_RWIN
    }
)

EXTENDED_VKS = {
    0x21, 0x22, 0x23, 0x24,  # PageUp, PageDown, End, Home
    0x25, 0x26, 0x27, 0x28,  # Arrows
    0x2D, 0x2E,              # Insert, Delete
    0x5B, 0x5C,              # Win keys
    0x6F,                    # Numpad /
    0xA3, 0xA5,              # RCtrl, RAlt
}

TK_KEYSYM_TO_NAME: dict[str, str] = {
    "space": "Space",
    "Return": "Enter",
    "KP_Enter": "Enter",
    "Tab": "Tab",
    "Escape": "Esc",
    "BackSpace": "Backspace",
    "Delete": "Delete",
    "Insert": "Insert",
    "Home": "Home",
    "End": "End",
    "Prior": "PageUp",
    "Next": "PageDown",
    "Up": "Up",
    "Down": "Down",
    "Left": "Left",
    "Right": "Right",
    "Shift_L": "Shift",
    "Shift_R": "Shift",
    "Control_L": "Ctrl",
    "Control_R": "Ctrl",
    "Alt_L": "Alt",
    "Alt_R": "Alt",
    "Win_L": "Win",
    "Win_R": "Win",
    "Caps_Lock": "CapsLock",
    "minus": "-",
    "equal": "=",
    "bracketleft": "[",
    "bracketright": "]",
    "backslash": "\\",
    "semicolon": ";",
    "apostrophe": "'",
    "comma": ",",
    "period": ".",
    "slash": "/",
    "grave": "`",
    "exclam": "1",
    "at": "2",
    "numbersign": "3",
    "dollar": "4",
    "percent": "5",
    "asciicircum": "6",
    "ampersand": "7",
    "asterisk": "8",
    "parenleft": "9",
    "parenright": "0",
    "underscore": "-",
    "plus": "=",
    "braceleft": "[",
    "braceright": "]",
    "bar": "\\",
    "colon": ";",
    "quotedbl": "'",
    "less": ",",
    "greater": ".",
    "question": "/",
    "asciitilde": "`",
    "KP_0": "Num0",
    "KP_1": "Num1",
    "KP_2": "Num2",
    "KP_3": "Num3",
    "KP_4": "Num4",
    "KP_5": "Num5",
    "KP_6": "Num6",
    "KP_7": "Num7",
    "KP_8": "Num8",
    "KP_9": "Num9",
    "KP_Add": "Num+",
    "KP_Subtract": "Num-",
    "KP_Multiply": "Num*",
    "KP_Divide": "Num/",
    "KP_Decimal": "Num.",
}

COMMON_KEY_CHOICES: list[str] = (
    [str(d) for d in range(10)]
    + [chr(c) for c in range(ord("A"), ord("Z") + 1)]
    + [f"F{i}" for i in range(1, 13)]
    + [
        "Space", "Enter", "Tab", "Esc", "Backspace", "Delete",
        "Up", "Down", "Left", "Right",
        "Shift", "Ctrl", "Alt",
        "Insert", "Home", "End", "PageUp", "PageDown",
        "`", "-", "=", "[", "]", ";", "'", ",", ".", "/",
        "Num0", "Num1", "Num2", "Num3", "Num4", "Num5", "Num6", "Num7", "Num8", "Num9",
    ]
)


def tk_event_to_key_name(keysym: str, keycode: int) -> str | None:
    """Convert a tkinter KeyPress event into a canonical key name."""
    if keycode in VK_TO_NAME:
        return VK_TO_NAME[keycode]
    if keysym in TK_KEYSYM_TO_NAME:
        return TK_KEYSYM_TO_NAME[keysym]
    if len(keysym) == 1:
        upper = keysym.upper()
        if upper in VK_MAP:
            return upper
    if keysym.upper() in VK_MAP:
        return keysym.upper()
    return None


def key_name_to_vk(key_name: str) -> int | None:
    if key_name in VK_MAP:
        return VK_MAP[key_name]
    upper = key_name.upper()
    if upper in VK_MAP:
        return VK_MAP[upper]
    return None


def set_window_ime_enabled(hwnd: int | None, enabled: bool) -> None:
    """Enable or disable Windows IME on a window handle (prevents VK_PROCESSKEY during key capture)."""
    if not imm32 or not is_window_valid(hwnd):
        return
    try:
        # IACE_DEFAULT restores default IME context; 0 detaches IME completely
        flags = IACE_DEFAULT if enabled else 0
        imm32.ImmAssociateContextEx(hwnd, None, flags)
    except Exception:
        pass


def get_physically_pressed_keys() -> list[str]:
    """Return canonical names of keys currently held down at hardware VK level (bypasses IME)."""
    pressed: list[str] = []
    for name, vk in VK_MAP.items():
        if user32.GetAsyncKeyState(vk) & 0x8000:
            pressed.append(name)
    return pressed


# ---------------------------------------------------------------------------
# DPI & Privileges
# ---------------------------------------------------------------------------

def enable_dpi_awareness() -> None:
    """Enable Per-Monitor V2 DPI awareness so Win32 coordinates match pixels."""
    try:
        user32.SetProcessDpiAwarenessContext.argtypes = [ctypes.c_void_p]
        user32.SetProcessDpiAwarenessContext.restype = wintypes.BOOL
        if user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
            return
    except Exception:
        pass
    try:
        shcore = ctypes.WinDLL("shcore")
        shcore.SetProcessDpiAwareness(2)
        return
    except Exception:
        pass
    try:
        user32.SetProcessDPIAware()
    except Exception:
        pass


def is_admin() -> bool:
    try:
        return bool(shell32.IsUserAnAdmin())
    except Exception:
        return False


def relaunch_as_admin(script_path: str) -> bool:
    """Relaunch the current Python script with UAC elevation."""
    python_exe = sys.executable
    if python_exe.lower().endswith("python.exe"):
        pythonw = python_exe[:-10] + "pythonw.exe"
        if os.path.exists(pythonw):
            python_exe = pythonw
    params = f'"{os.path.abspath(script_path)}"'
    ret = shell32.ShellExecuteW(None, "runas", python_exe, params, None, 1)
    return int(ret) > 32


def get_virtual_screen_rect() -> tuple[int, int, int, int]:
    """Return (x, y, width, height) of the entire virtual desktop."""
    x = user32.GetSystemMetrics(SM_XVIRTUALSCREEN)
    y = user32.GetSystemMetrics(SM_YVIRTUALSCREEN)
    w = user32.GetSystemMetrics(SM_CXVIRTUALSCREEN)
    h = user32.GetSystemMetrics(SM_CYVIRTUALSCREEN)
    return int(x), int(y), int(w), int(h)


# ---------------------------------------------------------------------------
# Window Discovery & Inspection
# ---------------------------------------------------------------------------

@dataclass
class WindowInfo:
    hwnd: int
    title: str
    class_name: str
    pid: int
    process_name: str
    rect: tuple[int, int, int, int]  # (left, top, right, bottom)
    is_elevated: bool | None = None

    @property
    def display_label(self) -> str:
        title_part = self.title if len(self.title) <= 42 else self.title[:39] + "..."
        proc = self.process_name or f"PID:{self.pid}"
        return f"{title_part}  [{proc}]  (0x{self.hwnd:X})"


_IGNORED_WINDOW_CLASSES = {
    "Progman",
    "WorkerW",
    "Shell_TrayWnd",
    "Shell_SecondaryTrayWnd",
    "Windows.UI.Core.CoreWindow",
    "ApplicationFrameWindow",
    "MultitaskingViewFrame",
    "ForegroundStaging",
    "MSCTFIME UI",
    "IME",
}


def _get_process_info(pid: int) -> tuple[str, bool | None]:
    """Return (exe_basename, is_elevated_or_None)."""
    if pid <= 0:
        return "", None
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        # Access denied when non-admin tries to open an elevated process
        err = ctypes.get_last_error()
        elevated = True if err == 5 else None
        return "", elevated
    try:
        buf = ctypes.create_unicode_buffer(512)
        size = wintypes.DWORD(len(buf))
        exe_name = ""
        if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            exe_name = os.path.basename(buf.value)

        elevated: bool | None = None
        token = wintypes.HANDLE()
        if advapi32.OpenProcessToken(handle, TOKEN_QUERY, ctypes.byref(token)):
            try:
                elev = TOKEN_ELEVATION()
                ret_len = wintypes.DWORD()
                if advapi32.GetTokenInformation(
                    token,
                    TokenElevation,
                    ctypes.byref(elev),
                    ctypes.sizeof(elev),
                    ctypes.byref(ret_len),
                ):
                    elevated = bool(elev.TokenIsElevated)
            finally:
                kernel32.CloseHandle(token)
        else:
            if ctypes.get_last_error() == 5:
                elevated = True
        return exe_name, elevated
    finally:
        kernel32.CloseHandle(handle)


def is_window_valid(hwnd: int | None) -> bool:
    return bool(hwnd and user32.IsWindow(hwnd))


def get_window_info(hwnd: int) -> WindowInfo | None:
    if not is_window_valid(hwnd):
        return None
    length = user32.GetWindowTextLengthW(hwnd)
    title_buf = ctypes.create_unicode_buffer(max(length + 1, 2))
    user32.GetWindowTextW(hwnd, title_buf, len(title_buf))
    title = title_buf.value.strip()

    class_buf = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, class_buf, len(class_buf))
    class_name = class_buf.value

    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    proc_name, is_elevated = _get_process_info(pid.value)

    rect = wintypes.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(rect))
    if not title:
        # For child windows without titles, pull root window title as context
        root = user32.GetAncestor(hwnd, GA_ROOT)
        if root and root != hwnd:
            rlen = user32.GetWindowTextLengthW(root)
            rbuf = ctypes.create_unicode_buffer(max(rlen + 1, 2))
            user32.GetWindowTextW(root, rbuf, len(rbuf))
            root_title = rbuf.value.strip()
            title = f"{root_title} -> 子控件({class_name})" if root_title else f"子控件({class_name})"
        else:
            title = f"({class_name})"

    return WindowInfo(
        hwnd=int(hwnd),
        title=title,
        class_name=class_name,
        pid=int(pid.value),
        process_name=proc_name,
        rect=(rect.left, rect.top, rect.right, rect.bottom),
        is_elevated=is_elevated,
    )


def list_windows(exclude_pid: int | None = None) -> list[WindowInfo]:
    """Enumerate visible top-level windows suitable as macro targets."""
    if exclude_pid is None:
        exclude_pid = os.getpid()
    results: list[WindowInfo] = []

    @WNDENUMPROC
    def _cb(hwnd: int, _lparam: int) -> bool:
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        class_buf = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(hwnd, class_buf, len(class_buf))
        class_name = class_buf.value
        if class_name in _IGNORED_WINDOW_CLASSES:
            return True

        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value == exclude_pid:
            return True

        rect = wintypes.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(rect))
        if (rect.right - rect.left) <= 0 or (rect.bottom - rect.top) <= 0:
            return True

        info = get_window_info(hwnd)
        if info and info.title:
            results.append(info)
        return True

    user32.EnumWindows(_cb, 0)
    results.sort(key=lambda w: (w.process_name.lower(), w.title.lower()))
    return results


def get_cursor_pos() -> tuple[int, int]:
    pt = wintypes.POINT()
    user32.GetCursorPos(ctypes.byref(pt))
    return int(pt.x), int(pt.y)


def screen_to_client(hwnd: int, sx: int, sy: int) -> tuple[int, int]:
    pt = wintypes.POINT(int(sx), int(sy))
    user32.ScreenToClient(hwnd, ctypes.byref(pt))
    return int(pt.x), int(pt.y)


def client_to_screen(hwnd: int, cx: int, cy: int) -> tuple[int, int]:
    pt = wintypes.POINT(int(cx), int(cy))
    user32.ClientToScreen(hwnd, ctypes.byref(pt))
    return int(pt.x), int(pt.y)


def get_client_screen_rect(hwnd: int) -> tuple[int, int, int, int] | None:
    """Return target window's client area in screen coordinates (l, t, r, b)."""
    if not is_window_valid(hwnd):
        return None
    crect = wintypes.RECT()
    if not user32.GetClientRect(hwnd, ctypes.byref(crect)):
        return None
    tl = wintypes.POINT(crect.left, crect.top)
    br = wintypes.POINT(crect.right, crect.bottom)
    user32.ClientToScreen(hwnd, ctypes.byref(tl))
    user32.ClientToScreen(hwnd, ctypes.byref(br))
    return int(tl.x), int(tl.y), int(br.x), int(br.y)


def get_window_at_point(sx: int, sy: int, top_level: bool = True) -> int | None:
    pt = wintypes.POINT(int(sx), int(sy))
    hwnd = user32.WindowFromPoint(pt)
    if not hwnd:
        return None
    if top_level:
        root = user32.GetAncestor(hwnd, GA_ROOT)
        if root:
            hwnd = root
    return int(hwnd)


def get_root_window(hwnd: int) -> int:
    root = user32.GetAncestor(hwnd, GA_ROOT)
    return int(root) if root else int(hwnd)


def _resolve_child_for_point(hwnd: int, cx: int, cy: int) -> tuple[int, int, int]:
    """Find deepest visible child window at client (cx, cy) and convert coords."""
    cur_hwnd = hwnd
    cur_x, cur_y = cx, cy
    flags = CWP_SKIPINVISIBLE | CWP_SKIPDISABLED | CWP_SKIPTRANSPARENT

    for _ in range(16):
        pt = wintypes.POINT(cur_x, cur_y)
        child = user32.ChildWindowFromPointEx(cur_hwnd, pt, flags)
        if not child or child == cur_hwnd:
            break
        # Convert (cur_x, cur_y) from cur_hwnd client -> screen -> child client
        scr_pt = wintypes.POINT(cur_x, cur_y)
        user32.ClientToScreen(cur_hwnd, ctypes.byref(scr_pt))
        user32.ScreenToClient(child, ctypes.byref(scr_pt))
        cur_hwnd = int(child)
        cur_x, cur_y = int(scr_pt.x), int(scr_pt.y)
    return cur_hwnd, cur_x, cur_y


# ---------------------------------------------------------------------------
# Input Injection Engine
# ---------------------------------------------------------------------------

def _make_lparam_coords(x: int, y: int) -> int:
    return ((int(y) & 0xFFFF) << 16) | (int(x) & 0xFFFF)


def _make_key_lparam(vk: int, is_up: bool) -> int:
    sc = user32.MapVirtualKeyW(vk, MAPVK_VK_TO_VSC) & 0xFF
    ext = 1 if vk in EXTENDED_VKS else 0
    lparam = 1 | (sc << 16) | (ext << 24)
    if is_up:
        lparam |= (1 << 30) | (1 << 31)
    return lparam


def activate_window(hwnd: int, wait_s: float = 0.08) -> tuple[bool, bool]:
    """Reliably bring the target window to the foreground.

    Returns (is_now_foreground, was_already_foreground).
    """
    if not is_window_valid(hwnd):
        return False, False
    root = get_root_window(hwnd)
    was_iconic = bool(user32.IsIconic(root))
    if was_iconic:
        user32.ShowWindow(root, SW_RESTORE)
        time.sleep(0.12)

    fg = user32.GetForegroundWindow()
    if fg == root and not was_iconic:
        return True, True

    cur_tid = kernel32.GetCurrentThreadId()
    fg_tid = user32.GetWindowThreadProcessId(fg, None) if fg else 0
    tgt_tid = user32.GetWindowThreadProcessId(root, None)

    attached_fg = False
    attached_tgt = False
    try:
        if fg_tid and fg_tid != cur_tid:
            attached_fg = bool(user32.AttachThreadInput(cur_tid, fg_tid, True))
        if tgt_tid and tgt_tid != cur_tid:
            attached_tgt = bool(user32.AttachThreadInput(cur_tid, tgt_tid, True))

        user32.BringWindowToTop(root)
        user32.SetForegroundWindow(root)
    finally:
        if attached_tgt:
            user32.AttachThreadInput(cur_tid, tgt_tid, False)
        if attached_fg:
            user32.AttachThreadInput(cur_tid, fg_tid, False)

    if user32.GetForegroundWindow() != root:
        # Windows 10/11 reliable fallback when foreground lock blocks SetForegroundWindow
        try:
            user32.SwitchToThisWindow(root, True)
        except Exception:
            pass

    if wait_s > 0:
        time.sleep(wait_s)
    return user32.GetForegroundWindow() == root, False


def is_window_elevated_blocked(hwnd: int) -> bool:
    """Return True if target window runs as Administrator while this process does not (UIPI block)."""
    if is_admin():
        return False
    info = get_window_info(hwnd)
    return bool(info and info.is_elevated)


class InputInjector:
    """Sends keyboard and mouse actions in background or auto-foreground mode."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._suppressed_vks: dict[int, float] = {}

    def suppress_vk(self, vk: int, duration_s: float = 0.25) -> None:
        with self._lock:
            self._suppressed_vks[vk] = time.monotonic() + duration_s

    def is_vk_suppressed(self, vk: int) -> bool:
        now = time.monotonic()
        with self._lock:
            until = self._suppressed_vks.get(vk, 0.0)
            if now <= until:
                return True
            if until:
                self._suppressed_vks.pop(vk, None)
            return False

    # --- Background Mode (PostMessageW, does not steal focus) ---

    def send_key_background(
        self,
        hwnd: int,
        key_name: str,
        modifiers: list[str] | None = None,
        hold_ms: int = 40,
    ) -> tuple[bool, str]:
        if not is_window_valid(hwnd):
            return False, "目标窗口已失效或已关闭"

        main_vk = key_name_to_vk(key_name)
        if main_vk is None:
            return False, f"不支持的按键: {key_name}"

        mod_vks: list[int] = []
        for mod in modifiers or []:
            mvk = key_name_to_vk(mod)
            if mvk is not None and mvk != main_vk:
                mod_vks.append(mvk)

        hold_s = max(0.01, hold_ms / 1000.0)

        for vk in mod_vks + [main_vk]:
            self.suppress_vk(vk, hold_s + 0.2)

        for mvk in mod_vks:
            user32.PostMessageW(hwnd, WM_KEYDOWN, mvk, _make_key_lparam(mvk, False))
            time.sleep(0.01)

        is_sys = (main_vk == 0x12) or (0x12 in mod_vks)
        down_msg = WM_SYSKEYDOWN if is_sys else WM_KEYDOWN
        up_msg = WM_SYSKEYUP if is_sys else WM_KEYUP

        ok_down = bool(user32.PostMessageW(hwnd, down_msg, main_vk, _make_key_lparam(main_vk, False)))
        time.sleep(hold_s)
        ok_up = bool(user32.PostMessageW(hwnd, up_msg, main_vk, _make_key_lparam(main_vk, True)))

        for mvk in reversed(mod_vks):
            time.sleep(0.01)
            user32.PostMessageW(hwnd, WM_KEYUP, mvk, _make_key_lparam(mvk, True))

        if not (ok_down and ok_up):
            err = ctypes.get_last_error()
            if err == 5:
                return False, "权限不足（目标窗口为管理员权限运行，请点击上方「以管理员重启」）"
            return False, f"后台发送按键失败 (错误码: {err})"
        return True, "OK"

    def send_mouse_background(
        self,
        hwnd: int,
        button: str,
        x: int,
        y: int,
        coord_mode: str = "window",
        hold_ms: int = 40,
    ) -> tuple[bool, str]:
        if not is_window_valid(hwnd):
            return False, "目标窗口已失效或已关闭"

        if coord_mode == "screen":
            cx, cy = screen_to_client(hwnd, x, y)
        else:
            cx, cy = int(x), int(y)

        click_hwnd, tx, ty = _resolve_child_for_point(hwnd, cx, cy)
        lparam = _make_lparam_coords(tx, ty)
        hold_s = max(0.01, hold_ms / 1000.0)

        # Move + WM_SETCURSOR first so hover-sensitive UI/game buttons register coordinates
        user32.PostMessageW(click_hwnd, WM_SETCURSOR, click_hwnd, (WM_MOUSEMOVE << 16) | HTCLIENT)
        user32.PostMessageW(click_hwnd, WM_MOUSEMOVE, 0, lparam)
        time.sleep(0.03)

        if button == "right":
            down_msg, up_msg, wparam_down = WM_RBUTTONDOWN, WM_RBUTTONUP, MK_RBUTTON
        elif button == "middle":
            down_msg, up_msg, wparam_down = WM_MBUTTONDOWN, WM_MBUTTONUP, MK_MBUTTON
        else:
            down_msg, up_msg, wparam_down = WM_LBUTTONDOWN, WM_LBUTTONUP, MK_LBUTTON

        user32.PostMessageW(click_hwnd, WM_SETCURSOR, click_hwnd, (down_msg << 16) | HTCLIENT)
        ok1 = bool(user32.PostMessageW(click_hwnd, down_msg, wparam_down, lparam))
        time.sleep(hold_s)
        ok2 = bool(user32.PostMessageW(click_hwnd, up_msg, 0, lparam))

        if button == "double_left" and ok1 and ok2:
            time.sleep(0.04)
            user32.PostMessageW(click_hwnd, WM_LBUTTONDBLCLK, MK_LBUTTON, lparam)
            time.sleep(hold_s)
            user32.PostMessageW(click_hwnd, WM_LBUTTONUP, 0, lparam)

        if not (ok1 and ok2):
            err = ctypes.get_last_error()
            if err == 5:
                return False, "权限不足（目标窗口为管理员权限运行，请点击上方「以管理员重启」）"
            return False, f"后台发送鼠标点击失败 (错误码: {err})"
        return True, "OK"

    # --- Auto-Foreground + Hardware ScanCode Mode (SendInput) ---

    def _send_vk_hardware(self, vk: int, key_up: bool) -> bool:
        sc = user32.MapVirtualKeyW(vk, MAPVK_VK_TO_VSC)
        flags = KEYEVENTF_KEYUP if key_up else 0
        if vk in EXTENDED_VKS:
            flags |= KEYEVENTF_EXTENDEDKEY
        if sc:
            flags |= KEYEVENTF_SCANCODE
            wvk = 0
        else:
            wvk = vk
        inp = INPUT(
            type=INPUT_KEYBOARD,
            ki=KEYBDINPUT(wVk=wvk, wScan=sc, dwFlags=flags, time=0, dwExtraInfo=0),
        )
        sent = user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))
        return sent == 1

    def send_key_foreground(
        self,
        hwnd: int,
        key_name: str,
        modifiers: list[str] | None = None,
        hold_ms: int = 40,
    ) -> tuple[bool, str]:
        if not is_window_valid(hwnd):
            return False, "目标窗口已失效或已关闭"

        main_vk = key_name_to_vk(key_name)
        if main_vk is None:
            return False, f"不支持的按键: {key_name}"

        if is_window_elevated_blocked(hwnd):
            return False, "目标游戏以管理员权限运行，请点击上方「🛡 以管理员重启」后再执行"

        _, was_fg = activate_window(hwnd, wait_s=0.10)
        if not was_fg:
            time.sleep(0.04)

        mod_vks: list[int] = []
        for mod in modifiers or []:
            mvk = key_name_to_vk(mod)
            if mvk is not None and mvk != main_vk:
                mod_vks.append(mvk)

        hold_s = max(0.01, hold_ms / 1000.0)
        for vk in mod_vks + [main_vk]:
            self.suppress_vk(vk, hold_s + 0.25)

        for mvk in mod_vks:
            self._send_vk_hardware(mvk, False)
            time.sleep(0.012)

        ok1 = self._send_vk_hardware(main_vk, False)
        time.sleep(hold_s)
        ok2 = self._send_vk_hardware(main_vk, True)

        for mvk in reversed(mod_vks):
            time.sleep(0.012)
            self._send_vk_hardware(mvk, True)

        if not (ok1 and ok2):
            return False, "硬件级按键模拟失败（可能需要管理员权限）"
        return True, "OK"

    def _send_mouse_hardware(self, sx: int, sy: int, button: str, hold_ms: int) -> bool:
        vx, vy, vw, vh = get_virtual_screen_rect()
        abs_x = int((sx - vx) * 65536 // max(1, vw) + 1)
        abs_y = int((sy - vy) * 65536 // max(1, vh) + 1)

        # 1. Move cursor via both SetCursorPos and hardware absolute SendInput
        user32.SetCursorPos(int(sx), int(sy))
        move_inp = INPUT(
            type=INPUT_MOUSE,
            mi=MOUSEINPUT(
                dx=abs_x,
                dy=abs_y,
                mouseData=0,
                dwFlags=MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK,
                time=0,
                dwExtraInfo=0,
            ),
        )
        user32.SendInput(1, ctypes.byref(move_inp), ctypes.sizeof(INPUT))
        time.sleep(0.025)

        # 2. Send a tiny relative RawInput/DirectInput pulse (+1/-1) so 3D game engines
        #    (DirectX / FF14 / Unity / Unreal) update their internal cursor & UI hover state
        nudge1 = INPUT(type=INPUT_MOUSE, mi=MOUSEINPUT(1, 0, 0, MOUSEEVENTF_MOVE, 0, 0))
        nudge2 = INPUT(type=INPUT_MOUSE, mi=MOUSEINPUT(-1, 0, 0, MOUSEEVENTF_MOVE, 0, 0))
        user32.SendInput(1, ctypes.byref(nudge1), ctypes.sizeof(INPUT))
        time.sleep(0.012)
        user32.SendInput(1, ctypes.byref(nudge2), ctypes.sizeof(INPUT))
        user32.SetCursorPos(int(sx), int(sy))

        # 3. Allow 2~3 frames for game UI button hover highlight to settle before clicking
        time.sleep(0.045)

        if button == "right":
            down_f, up_f = MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP
        elif button == "middle":
            down_f, up_f = MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP
        else:
            down_f, up_f = MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP

        # DirectX games running at 30-60 FPS need >= 60ms hold so button down isn't missed between frames
        hold_s = max(0.06, hold_ms / 1000.0)
        clicks = 2 if button == "double_left" else 1
        for i in range(clicks):
            d_inp = INPUT(type=INPUT_MOUSE, mi=MOUSEINPUT(0, 0, 0, down_f, 0, 0))
            u_inp = INPUT(type=INPUT_MOUSE, mi=MOUSEINPUT(0, 0, 0, up_f, 0, 0))
            if user32.SendInput(1, ctypes.byref(d_inp), ctypes.sizeof(INPUT)) != 1:
                return False
            time.sleep(hold_s)
            if user32.SendInput(1, ctypes.byref(u_inp), ctypes.sizeof(INPUT)) != 1:
                return False
            if i == 0 and clicks == 2:
                time.sleep(0.05)
        return True

    def send_mouse_foreground(
        self,
        hwnd: int,
        button: str,
        x: int,
        y: int,
        coord_mode: str = "window",
        hold_ms: int = 40,
    ) -> tuple[bool, str]:
        if not is_window_valid(hwnd):
            return False, "目标窗口已失效或已关闭"

        if is_window_elevated_blocked(hwnd):
            return False, "目标游戏以管理员权限运行，请点击上方「🛡 以管理员重启」后再执行"

        _, was_fg = activate_window(hwnd, wait_s=0.14)
        if not was_fg:
            # Extra settle time for games (e.g. FF14) waking from background FPS cap
            time.sleep(0.06)

        if coord_mode == "window":
            sx, sy = client_to_screen(hwnd, x, y)
        else:
            sx, sy = int(x), int(y)

        ok = self._send_mouse_hardware(sx, sy, button, hold_ms)
        if not ok:
            return False, "硬件级鼠标模拟失败（可能需要管理员权限）"
        return True, "OK"


# ---------------------------------------------------------------------------
# Global Hotkey Poller (Edge-Triggered, Non-Blocking)
# ---------------------------------------------------------------------------

class GlobalHotkeyPoller:
    """Polls global hotkeys without interfering with games."""

    def __init__(self, injector: InputInjector) -> None:
        self._injector = injector
        self._bindings: dict[int, Callable[[], None]] = {}
        self._prev_down: dict[int, bool] = {}
        self._enabled = True
        self._stop_event = threading.Event()
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None

    def set_enabled(self, enabled: bool) -> None:
        with self._lock:
            self._enabled = enabled

    def register(self, key_name: str, callback: Callable[[], None]) -> None:
        vk = key_name_to_vk(key_name)
        if vk is None:
            return
        with self._lock:
            self._bindings[vk] = callback
            self._prev_down[vk] = False

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._loop, name="HotkeyPoller", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()

    def _loop(self) -> None:
        while not self._stop_event.is_set():
            with self._lock:
                enabled = self._enabled
                items = list(self._bindings.items())
            if enabled:
                for vk, cb in items:
                    state = user32.GetAsyncKeyState(vk)
                    is_down = bool(state & 0x8000)
                    was_down = self._prev_down.get(vk, False)
                    self._prev_down[vk] = is_down
                    if is_down and not was_down and not self._injector.is_vk_suppressed(vk):
                        try:
                            cb()
                        except Exception:
                            pass
            time.sleep(0.035)
