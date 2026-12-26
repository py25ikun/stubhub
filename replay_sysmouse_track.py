#!/usr/bin/env python3
"""全新空环境 + Win32 SendInput 物理鼠标 + 真人轨迹回放。

此前失败的两条：
  - 真人轨迹 + CDP 合成事件（Input.dispatchMouseEvent）→ 不过
  - 程序直线轨迹 + SendInput 物理鼠标 → 不过
本脚本组合「真人轨迹时序 + 物理鼠标输入」，验证服务端是否采信。
零 JS/cookie/UA/参数注入，每次全新临时 profile。
"""
import os, sys, time, json, shutil, tempfile, uuid, ctypes

for k in ["HTTPS_PROXY", "HTTP_PROXY", "https_proxy", "http_proxy"]:
    os.environ.pop(k, None)
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import slider_drag_dp as S
import pure403_to_slide as P
import save_captcha_html as H
import slider_sysmouse_drag as M
from DrissionPage import Chromium, ChromiumOptions
from ctypes import wintypes


def pick_drag_segment(events):
    """取含 mousedown→mouseup、dx 最大、b=1 拖动段（裁掉 mouseup 后的自由移动）。"""
    segs, cur = [], []
    for e in events:
        if e["t"] == "mousedown" and cur:
            segs.append(cur); cur = []
        cur.append(e)
    if cur: segs.append(cur)
    best, best_dx = None, 0
    for seg in segs:
        dn = [i for i, e in enumerate(seg) if e["t"] == "mousedown"]
        up = [i for i, e in enumerate(seg) if e["t"] == "mouseup"]
        if not dn or not up:
            continue
        i0, i1 = dn[0], up[-1]
        dx = abs(seg[i1]["x"] - seg[i0]["x"])
        if dx > best_dx:
            best_dx, best = dx, seg[i0:i1 + 1]
    return best, len(segs)


def calibrate_screen_map(f, ox, oy):
    """两点标定：移动物理鼠标到两个屏幕点，读 iframe 内 client 坐标，
    反推 screen = offset + css * scale，规避 Edge 自绘工具栏/DPI 缩放误差。
    只挂只读 mousemove 监听，不改任何环境属性。"""
    f.run_js("function(){window.__cal={x:0,y:0};"
             "document.addEventListener('mousemove',function(e){window.__cal={x:e.clientX,y:e.clientY};},true);}")
    probes = [(ox + 250, oy + 250), (ox + 550, oy + 450)]
    got = []
    for sx, sy in probes:
        M.move_abs(sx, sy)
        time.sleep(0.15)
        c = f.run_js("function(){return window.__cal;}") or {"x": 0, "y": 0}
        got.append((sx, sy, c["x"], c["y"]))
    (sx1, sy1, cx1, cy1), (sx2, sy2, cx2, cy2) = got
    kx = (sx2 - sx1) / (cx2 - cx1) if (cx2 - cx1) else 1.0
    ky = (sy2 - sy1) / (cy2 - cy1) if (cy2 - cy1) else 1.0
    bx, by = sx1 - cx1 * kx, sy1 - cy1 * ky
    print(f"[calibrate] probes={got} -> screen=({bx:.1f}+css*{kx:.3f}, {by:.1f}+css*{ky:.3f})", flush=True)
    return bx, by, kx, ky


def sysmouse_replay(seg, ox, oy, bx, by, kx, ky):
    """按原始 ts 逐点回放真人轨迹（屏幕坐标由标定得到的线性映射换算）。"""
    t0 = seg[0]["ts"]
    prev = t0
    n = 0
    for e in seg:
        dt = max(0, e["ts"] - prev)
        if dt > 0:
            time.sleep(min(dt, 400) / 1000.0)
        prev = e["ts"]
        sx, sy = bx + e["x"] * kx, by + e["y"] * ky
        if e["t"] == "mousedown":
            M.move_abs(sx, sy)
            M.left_down()
        elif e["t"] == "mousemove":
            M.move_abs(sx, sy)
        elif e["t"] == "mouseup":
            M.move_abs(sx, sy)
            M.left_up()
        n += 1
    print(f"[sysmouse-replay] {n} pts span={seg[-1]['ts'] - t0}ms "
          f"screen ({bx+seg[0]['x']*kx:.0f},{by+seg[0]['y']*ky:.0f})->"
          f"({bx+seg[-1]['x']*kx:.0f},{by+seg[-1]['y']*ky:.0f})", flush=True)
    return n


def fresh_env():
    H.kill_old_edgecore()
    base = os.path.join(os.environ.get("LOCALAPPDATA", tempfile.gettempdir()),
                        "Temp", "DrissionPage", "userData")
    for name in os.listdir(base) if os.path.isdir(base) else []:
        shutil.rmtree(os.path.join(base, name), ignore_errors=True)
    pd = os.path.join(base, "fresh_" + uuid.uuid4().hex[:10])
    return pd


def run_once(attempt=1):
    data = json.load(open(os.path.join(HERE, "_manual_track.json"), encoding="utf-8"))
    seg, nseg = pick_drag_segment(data["events"])
    if not seg:
        print("NO VALID SEGMENT"); return False
    print(f"\n=== sysmouse-replay attempt {attempt} | segs={nseg} | pts={len(seg)} ===", flush=True)

    pd = fresh_env()
    co = ChromiumOptions()
    co.set_browser_path(S.EDGE159)
    co.set_proxy(S.PROXY)
    co.set_user_data_path(pd)
    br = Chromium(co)
    page = br.latest_tab
    try:
        try:
            page.get(S.EVENT, timeout=45)
        except Exception as e:
            print("goto err", str(e)[:80], flush=True)
        found = None
        for i in range(28):
            time.sleep(1)
            if S.is_cleared(page.title):
                print(f"[{i+1}s] AUTO CLEARED title={page.title[:55]}", flush=True)
                return S.save_cookie(br, "auto")
            found = S.find_slider(page)
            if found:
                print(f"[{i+1}s] SLIDER READY", flush=True)
                time.sleep(0.5)
                break
        if not found:
            print("NO SLIDER title=", page.title[:60], flush=True)
            return False

        hwnd, pids = M.find_edgecore_hwnd()
        if not hwnd:
            print("NO EdgeCore HWND", flush=True)
            return False
        M.foreground(hwnd)
        ox, oy = M.viewport_origin(hwnd)
        try:
            dpr = page.run_js("function(){return window.devicePixelRatio||1;}") or 1.0
        except Exception:
            dpr = 1.0
        off, geo = found
        print(f"off={off} origin=({ox},{oy}) dpr={dpr} slider={geo['slider']}", flush=True)

        f = P.dump_frames(page)[0][0] if P.dump_frames(page) else None
        if f:
            try:
                g0 = f.run_js(P.FRAME_GEO_JS)
                print("BEFORE slider=", g0.get("slider"), "mask=", g0.get("mask"), flush=True)
            except Exception as e:
                print("before err", str(e)[:60], flush=True)

        # 两点标定：物理鼠标屏幕坐标 <-> iframe 内 client 坐标
        bx, by, kx, ky = calibrate_screen_map(f, ox, oy)
        # 真人坐标是 iframe 内 client 坐标（off 通常为 0）
        shifted = [dict(e, x=e["x"] + off["x"], y=e["y"] + off["y"]) for e in seg]
        sysmouse_replay(shifted, ox, oy, bx, by, kx, ky)

        if f:
            try:
                g1 = f.run_js(P.FRAME_GEO_JS)
                print("AFTER slider=", g1.get("slider"), "mask=", g1.get("mask"), flush=True)
            except Exception as e:
                print("after err", str(e)[:60], flush=True)

        for w in range(18):
            time.sleep(1)
            ttl = page.title
            if S.is_cleared(ttl) and "captcha-delivery" not in page.url:
                print(f"[{w+1}s] *** CLEARED AFTER SYSMOUSE REPLAY *** title={ttl[:60]}", flush=True)
                return S.save_cookie(br, "sysmouse-replay")
            if w in (3, 8, 13):
                print(f"[{w+1}s] title={ttl[:45]} frames={len(P.dump_frames(page))}", flush=True)
        print("NOT CLEARED after sysmouse replay", flush=True)
        S.save_cookie(br, "debug")
        return False
    finally:
        br.quit()
        H.kill_old_edgecore()
        shutil.rmtree(pd, ignore_errors=True)


if __name__ == "__main__":
    n = int(sys.argv[1]) if (len(sys.argv) > 1 and sys.argv[1].isdigit()) else 2
    for a in range(1, n + 1):
        if run_once(a):
            print("=== SUCCESS ===", flush=True)
            sys.exit(0)
        time.sleep(2)
    print("=== ALL FAILED ===", flush=True)
