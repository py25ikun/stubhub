#!/usr/bin/env python3
"""严格坐标对齐的 CDP 输入对照：排除坐标错位后，CDP 能否复现过盾。

先用两点标定求出 CDP dispatchMouseEvent 的主视口坐标 -> iframe client 坐标映射，
再把 _manual_track.json 的真人轨迹反算成 CDP 该发的坐标逐点回放，观察手柄与过盾。
全新空环境、零反检测注入、不做标定以外的任何环境改动。
"""
import os, sys, time, json, shutil, tempfile, uuid

for k in ["HTTPS_PROXY", "HTTP_PROXY", "https_proxy", "http_proxy"]:
    os.environ.pop(k, None)
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import slider_drag_dp as S
import pure403_to_slide as P
import save_captcha_html as H
from DrissionPage import Chromium, ChromiumOptions


def fresh_env():
    H.kill_old_edgecore()
    base = os.path.join(os.environ.get("LOCALAPPDATA", tempfile.gettempdir()),
                        "Temp", "DrissionPage", "userData")
    for n in os.listdir(base) if os.path.isdir(base) else []:
        shutil.rmtree(os.path.join(base, n), ignore_errors=True)
    return os.path.join(base, "fresh_" + uuid.uuid4().hex[:10])


def pick_drag_segment(events):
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
        if not dn or not up: continue
        i0, i1 = dn[0], up[-1]
        dx = abs(seg[i1]["x"] - seg[i0]["x"])
        if dx > best_dx:
            best_dx, best = dx, seg[i0:i1 + 1]
    return best


def main():
    data = json.load(open(os.path.join(HERE, "_manual_track.json"), encoding="utf-8"))
    seg = pick_drag_segment(data["events"])
    print(f"track pts={len(seg)} ({seg[0]['x']:.0f},{seg[0]['y']:.0f})->({seg[-1]['x']:.0f},{seg[-1]['y']:.0f})", flush=True)

    pd = fresh_env()
    co = ChromiumOptions()
    co.set_browser_path(S.EDGE159)
    co.set_proxy(S.PROXY)
    co.set_user_data_path(pd)
    br = Chromium(co)
    page = br.latest_tab
    try:
        try: page.get(S.EVENT, timeout=45)
        except Exception as e: print("goto err", str(e)[:80], flush=True)
        found = None
        for i in range(28):
            time.sleep(1)
            if S.is_cleared(page.title):
                print(f"[{i+1}s] AUTO CLEARED", flush=True); return
            found = S.find_slider(page)
            if found:
                print(f"[{i+1}s] SLIDER READY", flush=True); break
        if not found:
            print("NO SLIDER", flush=True); return
        off, geo = found
        f = P.dump_frames(page)[0][0]
        print("BEFORE slider=", geo["slider"], "mask=", geo.get("mask"), flush=True)

        # 只读监听 iframe client 坐标
        f.run_js("function(){window.__cal={x:0,y:0};document.addEventListener('mousemove',"
                 "function(e){window.__cal={x:e.clientX,y:e.clientY};},true);}")
        # 标定 CDP 主视口坐标 -> iframe client
        got = []
        for X, Y in [(300, 400), (500, 600)]:
            S.cdp_mouse(page, "mouseMoved", X, Y, buttons=0, button="none")
            time.sleep(0.15)
            c = f.run_js("function(){return window.__cal;}") or {"x": 0, "y": 0}
            got.append((X, Y, c["x"], c["y"]))
        (X1, Y1, cx1, cy1), (X2, Y2, cx2, cy2) = got
        kx = (X2 - X1) / (cx2 - cx1) if cx2 != cx1 else 1.0
        ky = (Y2 - Y1) / (cy2 - cy1) if cy2 != cy1 else 1.0
        bx, by = X1 - cx1 * kx, Y1 - cy1 * ky
        print(f"[calibrate] CDP probes={got}", flush=True)
        print(f"[calibrate] cdp_xy = ({bx:.2f}+client*{kx:.3f}, {by:.2f}+client*{ky:.3f})", flush=True)

        # 按原始 ts 回放，CDP 坐标由标定反算
        t0, prev = seg[0]["ts"], seg[0]["ts"]
        for e in seg:
            dt = max(0, e["ts"] - prev)
            if dt > 0: time.sleep(min(dt, 400) / 1000.0)
            prev = e["ts"]
            cx, cy = e["x"] + off["x"], e["y"] + off["y"]
            X, Y = bx + cx * kx, by + cy * ky
            if e["t"] == "mousedown":
                S.cdp_mouse(page, "mousePressed", X, Y, buttons=1, button="left", click_count=1)
            elif e["t"] == "mousemove":
                bt = 1 if e.get("b", 0) else 0
                S.cdp_mouse(page, "mouseMoved", X, Y, buttons=bt, button="left" if bt else "none")
            elif e["t"] == "mouseup":
                S.cdp_mouse(page, "mouseReleased", X, Y, buttons=0, button="left", click_count=1)
        print(f"[replay] {len(seg)} pts span={seg[-1]['ts']-t0}ms", flush=True)

        try:
            g1 = f.run_js(P.FRAME_GEO_JS)
            print("AFTER slider=", g1.get("slider"), "mask=", g1.get("mask"), flush=True)
        except Exception as e:
            print("after err", str(e)[:60], flush=True)

        for w in range(16):
            time.sleep(1)
            ttl = page.title
            if S.is_cleared(ttl) and "captcha-delivery" not in page.url:
                print(f"[{w+1}s] *** CLEARED AFTER ALIGNED CDP *** title={ttl[:55]}", flush=True)
                return
            if w in (3, 8):
                print(f"[{w+1}s] title={ttl[:45]} frames={len(P.dump_frames(page))}", flush=True)
        print("NOT CLEARED after aligned CDP", flush=True)
    finally:
        br.quit()
        H.kill_old_edgecore()
        shutil.rmtree(pd, ignore_errors=True)


if __name__ == "__main__":
    main()
