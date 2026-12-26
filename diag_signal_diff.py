#!/usr/bin/env python3
"""信号级对照：同一会话、同样 foreground，分别用 CDP 与物理鼠标发同一条真人轨迹，
抓取 DataDome mma 模块采集的字段（pressure/coalesced/hasFocus/isTrusted/page-screen/movementX）。
"""
import os, sys, time, json, shutil, tempfile, uuid

for k in ["HTTPS_PROXY", "HTTP_PROXY", "https_proxy", "http_proxy"]:
    os.environ.pop(k, None)
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import slider_drag_dp as S
import pure403_to_slide as P
import save_captcha_html as H
import slider_sysmouse_drag as M
from DrissionPage import Chromium, ChromiumOptions

REC_JS = r"""
(function(){
  if (window.__sig) return 'already';
  window.__sig = [];
  function snap(e){
    if(window.__sig.length>4000) return;
    window.__sig.push({
      tag: window.__stag||'', type: e.type, isTrusted: e.isTrusted,
      focus: document.hasFocus(),
      ptype: e.pointerType, pressure: e.pressure, buttons: e.buttons,
      coalesced: (e.getCoalescedEvents?e.getCoalescedEvents().length:-1),
      mx: e.movementX, my: e.movementY,
      pageEqScreen: (e.pageX==e.screenX && e.pageY==e.screenY),
      cx: e.clientX, cy: e.clientY, sx: e.screenX, sy: e.screenY,
      ts: Math.round(e.timeStamp*100)/100
    });
  }
  ['mousedown','mousemove','mouseup','pointerdown','pointermove','pointerup','pointerrawupdate']
   .forEach(function(t){document.addEventListener(t, snap, true);});
  return 'installed';
})()
"""


def fresh_env():
    H.kill_old_edgecore()
    base = os.path.join(os.environ.get("LOCALAPPDATA", tempfile.gettempdir()),
                        "Temp", "DrissionPage", "userData")
    for n in os.listdir(base) if os.path.isdir(base) else []:
        shutil.rmtree(os.path.join(base, n), ignore_errors=True)
    return os.path.join(base, "fresh_" + uuid.uuid4().hex[:10])


def pick_seg(events):
    segs, cur = [], []
    for e in events:
        if e["t"] == "mousedown" and cur: segs.append(cur); cur = []
        cur.append(e)
    if cur: segs.append(cur)
    best, bd = None, 0
    for seg in segs:
        dn = [i for i, e in enumerate(seg) if e["t"] == "mousedown"]
        up = [i for i, e in enumerate(seg) if e["t"] == "mouseup"]
        if not dn or not up: continue
        dx = abs(seg[up[-1]]["x"] - seg[dn[0]]["x"])
        if dx > bd: bd, best = dx, seg[dn[0]:up[-1] + 1]
    return best


def get_frame(page):
    frames = [f for f in (P.dump_frames(page)) if f[3].get("slider")]
    return frames[0] if frames else None


def main():
    seg = pick_seg(json.load(open(os.path.join(HERE, "_manual_track.json"), encoding="utf-8"))["events"])
    pd = fresh_env()
    co = ChromiumOptions()
    co.set_browser_path(S.EDGE159); co.set_proxy(S.PROXY); co.set_user_data_path(pd)
    br = Chromium(co); page = br.latest_tab
    try:
        try: page.get(S.EVENT, timeout=45)
        except Exception as e: print("goto err", str(e)[:80], flush=True)
        for i in range(28):
            time.sleep(1)
            if S.is_cleared(page.title): print("AUTO CLEARED", flush=True); return
            if get_frame(page): print(f"[{i+1}s] SLIDER READY", flush=True); break

        hwnd, _ = M.find_edgecore_hwnd()
        M.foreground(hwnd)
        ox, oy = M.viewport_origin(hwnd)
        # 物理鼠标映射标定
        f0 = get_frame(page)[0]
        f0.run_js("function(){window.__cal={x:0,y:0};document.addEventListener('mousemove',"
                  "function(e){window.__cal={x:e.clientX,y:e.clientY};},true);}")
        got = []
        for sx, sy in [(ox + 250, oy + 250), (ox + 550, oy + 450)]:
            M.move_abs(sx, sy); time.sleep(0.12)
            c = f0.run_js("function(){return window.__cal;}") or {"x": 0, "y": 0}
            got.append((sx, sy, c["x"], c["y"]))
        (sx1, sy1, cx1, cy1), (sx2, sy2, cx2, cy2) = got
        kx = (sx2 - sx1) / (cx2 - cx1) if cx2 != cx1 else 1.0
        ky = (sy2 - sy1) / (cy2 - cy1) if cy2 != cy1 else 1.0
        bx, by = sx1 - cx1 * kx, sy1 - cy1 * ky
        print(f"[cal] screen=({bx:.1f}+css*{kx:.3f},{by:.1f}+css*{ky:.3f})", flush=True)

        def replay_with(use_cdp):
            item = get_frame(page)
            if not item: print("NO FRAME", flush=True); return None
            f, url, cls, geo = item
            print(f"install rec: {f.run_js('function(){return (' + REC_JS.strip() + ');}')} "
                  f"tag={'CDP' if use_cdp else 'SYS'}", flush=True)
            f.run_js("function(){window.__stag='" + ("CDP" if use_cdp else "SYS") + "';window.__sig=[];}")
            t0 = prev = seg[0]["ts"]
            for e in seg:
                dt = max(0, e["ts"] - prev)
                if dt > 0: time.sleep(min(dt, 400) / 1000.0)
                prev = e["ts"]
                cx, cy = e["x"], e["y"]
                if use_cdp:
                    X, Y = cx, cy
                    if e["t"] == "mousedown":
                        S.cdp_mouse(page, "mousePressed", X, Y, buttons=1, button="left", click_count=1)
                    elif e["t"] == "mousemove":
                        bt = 1 if e.get("b", 0) else 0
                        S.cdp_mouse(page, "mouseMoved", X, Y, buttons=bt, button="left" if bt else "none")
                    elif e["t"] == "mouseup":
                        S.cdp_mouse(page, "mouseReleased", X, Y, buttons=0, button="left", click_count=1)
                else:
                    X, Y = bx + cx * kx, by + cy * ky
                    if e["t"] == "mousedown": M.move_abs(X, Y); M.left_down()
                    elif e["t"] == "mousemove": M.move_abs(X, Y)
                    elif e["t"] == "mouseup": M.move_abs(X, Y); M.left_up()
            time.sleep(0.2)
            try:
                ev = f.run_js("function(){return window.__sig;}") or []
                g = f.run_js(P.FRAME_GEO_JS) or {}
                return ev, g, S.is_cleared(page.title)
            except Exception as ex:
                print("collect err", str(ex)[:60], flush=True); return None

        mode = sys.argv[1] if len(sys.argv) > 1 else "both"
        # 先 CDP
        if mode in ("both", "cdp"):
            r1 = replay_with(True)
            if r1:
                ev, g, clr = r1
                print(f"[CDP] events={len(ev)} mask={g.get('mask',{}).get('w')} cleared={clr}", flush=True)
                json.dump(ev, open(os.path.join(HERE, "_sig_cdp.json"), "w"), ensure_ascii=False)
            time.sleep(3)
        # 再 SYS
        if mode in ("both", "sys"):
            r2 = replay_with(False)
            if r2:
                ev, g, clr = r2
                print(f"[SYS] events={len(ev)} mask={g.get('mask',{}).get('w')} cleared={clr}", flush=True)
                json.dump(ev, open(os.path.join(HERE, "_sig_sys.json"), "w"), ensure_ascii=False)
        for w in range(12):
            time.sleep(1)
            if S.is_cleared(page.title):
                print(f"[SYS] *** CLEARED *** at +{w+1}s", flush=True); break
    finally:
        br.quit(); H.kill_old_edgecore(); shutil.rmtree(pd, ignore_errors=True)


if __name__ == "__main__":
    main()
