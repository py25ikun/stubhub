#!/usr/bin/env python3
"""按录制的真人轨迹回放（裸 DP，不注入 JS/cookie/参数，只用 CDP 输入事件）。

从 _manual_track.json 读取真人 mousedown→mousemove→mouseup 的坐标与原始时序，
用 Input.dispatchMouseEvent 逐点回放，验证能否复现过盾。
"""
import os, sys, time, json, random, shutil, tempfile, uuid

for k in ["HTTPS_PROXY", "HTTP_PROXY", "https_proxy", "http_proxy"]:
    os.environ.pop(k, None)
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import slider_drag_dp as S
import pure403_to_slide as P
import save_captcha_html as H
from DrissionPage import Chromium, ChromiumOptions


def pick_segment(events):
    """切出最具代表性的有效拖动段（dx 最大且含 mouseup）。"""
    segs, cur = [], []
    for e in events:
        if e["t"] == "mousedown" and cur:
            segs.append(cur); cur = []
        cur.append(e)
    if cur: segs.append(cur)
    best, best_dx = None, 0
    for seg in segs:
        down = [e for e in seg if e["t"] == "mousedown"]
        up = [e for e in seg if e["t"] == "mouseup"]
        if not down or not up:
            continue
        dx = abs(up[-1]["x"] - down[0]["x"])
        if dx > best_dx:
            best_dx, best = dx, seg
    return best, len(segs)


def replay(page, seg, off):
    """按原始 ts 间隔逐点回放真人轨迹。"""
    t0 = seg[0]["ts"]
    prev = t0
    n = 0
    for e in seg:
        dt = max(0, e["ts"] - prev)
        if dt > 0:
            time.sleep(min(dt, 300) / 1000.0)
        prev = e["ts"]
        x, y = e["x"] + off["x"], e["y"] + off["y"]
        if e["t"] == "mousedown":
            S.cdp_mouse(page, "mousePressed", x, y, buttons=1, button="left", click_count=1)
        elif e["t"] == "mousemove":
            bt = 1 if e.get("b", 0) else 0
            S.cdp_mouse(page, "mouseMoved", x, y, buttons=bt, button="left" if bt else "none")
        elif e["t"] == "mouseup":
            S.cdp_mouse(page, "mouseReleased", x, y, buttons=0, button="left", click_count=1)
        n += 1
    print(f"[replay] {n} events, span={seg[-1]['ts']-t0}ms, "
          f"({seg[0]['x']:.0f},{seg[0]['y']:.0f})->({seg[-1]['x']:.0f},{seg[-1]['y']:.0f})", flush=True)
    return n


def run_once(attempt=1):
    data = json.load(open(os.path.join(HERE, "_manual_track.json"), encoding="utf-8"))
    seg, nseg = pick_segment(data["events"])
    if not seg:
        print("NO VALID SEGMENT"); return False
    print(f"\n=== replay attempt {attempt} | segs={nseg} | cleard_in_record={data.get('cleared')} ===", flush=True)

    H.kill_old_edgecore()
    base = os.path.join(os.environ.get("LOCALAPPDATA", tempfile.gettempdir()), "Temp", "DrissionPage", "userData")
    for name in os.listdir(base) if os.path.isdir(base) else []:
        shutil.rmtree(os.path.join(base, name), ignore_errors=True)
    profile_dir = os.path.join(base, "fresh_" + uuid.uuid4().hex[:10])
    co = ChromiumOptions()
    co.set_browser_path(S.EDGE159)
    co.set_proxy(S.PROXY)
    co.set_user_data_path(profile_dir)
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
                time.sleep(random.uniform(0.6, 1.2))
                break
        if not found:
            print("NO SLIDER title=", page.title[:60], flush=True)
            return False

        off, geo = found
        print(f"iframe off={off} slider.x={geo['slider']['x']} target.x={geo['target']['x']}", flush=True)
        replay(page, seg, off)

        for w in range(18):
            time.sleep(1)
            ttl = page.title
            if S.is_cleared(ttl) and "captcha-delivery" not in page.url:
                print(f"[{w+1}s] *** CLEARED AFTER REPLAY *** title={ttl[:60]}", flush=True)
                return S.save_cookie(br, "replay")
            if w in (3, 8, 13):
                print(f"[{w+1}s] post-replay title={ttl[:45]} frames={len(P.dump_frames(page))}", flush=True)
        print("NOT CLEARED after replay", flush=True)
        S.save_cookie(br, "debug")
        return False
    finally:
        br.quit()
        H.kill_old_edgecore()
        shutil.rmtree(profile_dir, ignore_errors=True)


if __name__ == "__main__":
    n = int(sys.argv[1]) if (len(sys.argv) > 1 and sys.argv[1].isdigit()) else 2
    for a in range(1, n + 1):
        if run_once(a):
            print("=== SUCCESS ===", flush=True)
            sys.exit(0)
        time.sleep(2)
    print("=== ALL FAILED ===", flush=True)
