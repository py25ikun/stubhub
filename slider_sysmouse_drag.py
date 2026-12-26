#!/usr/bin/env python3
"""用系统级真实鼠标（Win32 SendInput）拖动 DataDome 滑块。

与 slider_drag_dp.py 的区别：
  - 旧版：CDP Input.dispatchMouseEvent 逐点注入（浏览器协议层输入）
  - 本版：ClientToScreen 把视口坐标换算成屏幕坐标，SendInput 移动物理光标 +
          左键按下/拖动/松开（操作系统硬件输入管线，浏览器侧同样 isTrusted=true）

用法：python slider_sysmouse_drag.py [重试次数]
"""
import os, sys, time, json, random, ctypes

for k in ["HTTPS_PROXY", "HTTP_PROXY", "https_proxy", "http_proxy"]:
    os.environ.pop(k, None)
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import slider_drag_dp as S
import pure403_to_slide as P
import save_captcha_html as H

from ctypes import wintypes

# ---------- Win32 SendInput ----------
ULONG_PTR = ctypes.c_size_t
PULONG_PTR = ctypes.POINTER(ULONG_PTR)

class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG),
                ("mouseData", wintypes.DWORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]

class _INPUT_UNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT)]

class INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("ii", _INPUT_UNION)]

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32
user32.SetProcessDPIAware()

MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_ABSOLUTE = 0x8000
SW_RESTORE = 9

SW = user32.GetSystemMetrics(0)
SH = user32.GetSystemMetrics(1)


def _send_mouse(flags, x=0, y=0):
    if flags & MOUSEEVENTF_ABSOLUTE:
        nx = int(round(x * 65535.0 / max(1, SW - 1)))
        ny = int(round(y * 65535.0 / max(1, SH - 1)))
    else:
        nx, ny = int(x), int(y)
    inp = INPUT(type=0, ii=_INPUT_UNION(mi=MOUSEINPUT(
        dx=nx, dy=ny, mouseData=0, dwFlags=flags, time=0, dwExtraInfo=0)))
    return user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(inp))


def move_abs(x, y):
    _send_mouse(MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE, x, y)


def left_down():
    _send_mouse(MOUSEEVENTF_LEFTDOWN)


def left_up():
    _send_mouse(MOUSEEVENTF_LEFTUP)


def find_edgecore_hwnd():
    """找到最新启动的可见 EdgeCore 主窗口 HWND。"""
    import psutil
    pids = set()
    for p in psutil.process_iter(["name", "exe"]):
        try:
            nm = (p.info.get("name") or "").lower()
            ex = (p.info.get("exe") or "")
            if nm == "msedge.exe" and "edgecore" in ex.lower():
                pids.add(p.pid)
        except Exception:
            pass
    if not pids:
        return None, pids

    found = []
    EnumWindowsProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def cb(hwnd, lparam):
        if not user32.IsWindowVisible(hwnd):
            return True
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value in pids:
            r = wintypes.RECT()
            if user32.GetClientRect(hwnd, ctypes.byref(r)):
                w, h = r.right - r.left, r.bottom - r.top
                if w >= 400 and h >= 300:
                    found.append((w * h, hwnd, w, h))
        return True

    user32.EnumWindows(EnumWindowsProc(cb), 0)
    if not found:
        return None, pids
    found.sort(reverse=True)
    return found[0][1], pids


def viewport_origin(hwnd):
    """返回浏览器视口 (0,0) 对应的屏幕坐标。"""
    pt = wintypes.POINT(0, 0)
    user32.ClientToScreen(hwnd, ctypes.byref(pt))
    return pt.x, pt.y


def foreground(hwnd):
    user32.ShowWindow(hwnd, SW_RESTORE)
    try:
        user32.SetForegroundWindow(hwnd)
    except Exception:
        pass
    time.sleep(0.2)


def sysmouse_drag(sx0, sy0, sx1, sy1):
    """用系统鼠标沿贝塞尔轨迹拖动，(sx*,sy*) 为屏幕坐标。"""
    track = S.bezier_track(sx0, sy0, sx1, sy1)
    move_abs(sx0, sy0)
    time.sleep(random.uniform(0.10, 0.18))
    left_down()
    time.sleep(random.uniform(0.06, 0.12))
    for x, y, dt in track[1:]:
        move_abs(x, y)
        time.sleep(dt / 1000.0)
    ex, ey, _ = track[-1]
    time.sleep(random.uniform(0.08, 0.18))
    left_up()
    print(f"[sysmouse-drag] {len(track)} pts ({sx0:.0f},{sy0:.0f}) -> ({ex:.0f},{ey:.0f})", flush=True)
    return len(track)


def run_once(attempt=1):
    print(f"\n=== sysmouse attempt {attempt} | screen={SW}x{SH} ===", flush=True)
    H.kill_old_edgecore()
    br, page = P.make_browser(weak=False, headless=False, jitter=False)
    try:
        try:
            page.get(S.EVENT, timeout=45)
        except Exception as e:
            print("goto err", str(e)[:80], flush=True)

        fr = []
        for i in range(18):
            time.sleep(1)
            if S.is_cleared(page.title):
                print(f"[{i+1}s] AUTO CLEARED title={page.title[:55]}", flush=True)
                return S.save_cookie(br, "auto")
            fr = P.dump_frames(page)
            if fr and fr[0][3].get("slider"):
                print(f"[{i+1}s] SLIDER READY", flush=True)
                break
        if not fr or not fr[0][3].get("slider"):
            print("NO SLIDER, title=", page.title[:60], flush=True)
            return False

        hwnd, pids = find_edgecore_hwnd()
        if not hwnd:
            print("NO EdgeCore HWND, pids=", pids, flush=True)
            return False
        foreground(hwnd)
        ox, oy = viewport_origin(hwnd)
        try:
            dpr = page.run_js("function(){return window.devicePixelRatio||1;}") or 1.0
        except Exception:
            dpr = 1.0
        cr = wintypes.RECT()
        user32.GetClientRect(hwnd, ctypes.byref(cr))
        print(f"hwnd={hwnd} viewport_origin=({ox},{oy}) dpr={dpr} "
              f"client={cr.right - cr.left}x{cr.bottom - cr.top}", flush=True)

        geo = fr[0][3]
        s, t = geo["slider"], geo["target"]
        vx0 = s["x"] + s["w"] / 2
        vy0 = s["y"] + s["h"] / 2
        vx1 = t["x"] + t["w"] / 2
        sx0, sy0 = ox + vx0 * dpr, oy + vy0 * dpr
        sx1, sy1 = ox + vx1 * dpr, oy + vy0 * dpr
        print(f"viewport ({vx0:.0f},{vy0:.0f})->({vx1:.0f},{vy0:.0f}) "
              f"screen ({sx0:.0f},{sy0:.0f})->({sx1:.0f},{sy1:.0f})", flush=True)

        f = fr[0][0]
        try:
            print("BEFORE", json.dumps(f.run_js(P.FRAME_GEO_JS).get("slider")), flush=True)
        except Exception as e:
            print("before err", str(e)[:60], flush=True)

        sysmouse_drag(sx0, sy0, sx1, sy1)
        try:
            print("AFTER", json.dumps(f.run_js(P.FRAME_GEO_JS).get("slider")),
                  "mask=", json.dumps(f.run_js(P.FRAME_GEO_JS).get("mask")), flush=True)
        except Exception as e:
            print("after err", str(e)[:60], flush=True)

        for w in range(16):
            time.sleep(1)
            ttl = page.title
            if S.is_cleared(ttl) and "captcha-delivery" not in page.url:
                print(f"[{w+1}s] CLEARED AFTER SLIDE title={ttl[:60]}", flush=True)
                return S.save_cookie(br, "sysmouse-slide")
            if w in (2, 6, 10):
                print(f"[{w+1}s] title={ttl[:45]} frames={len(P.dump_frames(page))}", flush=True)
        print("NOT CLEARED after slide", flush=True)
        S.save_cookie(br, "debug")
        return False
    finally:
        br.quit()
        H.kill_old_edgecore()


if __name__ == "__main__":
    n = int(sys.argv[1]) if (len(sys.argv) > 1 and sys.argv[1].isdigit()) else 2
    for a in range(1, n + 1):
        if run_once(a):
            print("=== SUCCESS ===", flush=True)
            sys.exit(0)
        time.sleep(2)
    print("=== ALL FAILED ===", flush=True)
