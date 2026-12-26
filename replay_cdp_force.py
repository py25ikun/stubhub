#!/usr/bin/env python3
"""验证「不调用真实鼠标」能否过盾：纯 CDP + force 参数。
记录 iframe 收到的 pointerdown.pressure / pointerType / isTrusted，以及是否过盾。
全新空环境、零反检测注入（仅只读事件监听）。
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

FORCE = float(sys.argv[1]) if len(sys.argv) > 1 else 0.5
ROUNDS = int(sys.argv[2]) if len(sys.argv) > 2 else 1
HEADLESS = len(sys.argv) > 3 and sys.argv[3].lower() in ("1", "true", "headless")
FIXUA = len(sys.argv) > 4 and sys.argv[4].lower() in ("1", "true", "fixua")
HEADFUL_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/159.0.0.0 Safari/537.36 Edg/159.0.0.0")
ALIGN = len(sys.argv) > 5 and sys.argv[5].lower() in ("1", "true", "align")
MATCH_WIN = len(sys.argv) > 6 and sys.argv[6].lower() in ("1", "true", "win")
MATCH_FP = len(sys.argv) > 7 and sys.argv[7].lower() in ("1", "true", "fp")
OFFSCREEN = len(sys.argv) > 8 and sys.argv[8].lower() in ("1", "true", "off")


def align_seg(seg, geo):
    """把真人轨迹从录制时的手柄->目标，线性映射到当前 iframe 的手柄->目标。"""
    sl, tg = geo.get("slider"), geo.get("target")
    if not sl or not tg:
        print("align skip: no slider/target", flush=True)
        return seg
    x0, y0 = seg[0]["x"], seg[0]["y"]
    x1, y1 = seg[-1]["x"], seg[-1]["y"]
    hx, hy = sl["x"] + sl["w"] / 2, sl["y"] + sl["h"] / 2
    tx, ty = tg["x"] + tg["w"] / 2, tg["y"] + tg["h"] / 2
    span = (x1 - x0) or 1.0
    out = []
    for e in seg:
        r = (e["x"] - x0) / span
        ne = dict(e)
        ne["x"] = hx + r * (tx - hx)
        ne["y"] = hy + (e["y"] - y0)
        out.append(ne)
    print(f"[align] hand=({hx:.1f},{hy:.1f}) target=({tx:.1f},{ty:.1f}) "
          f"x: {x0:.1f}..{x1:.1f} -> {out[0]['x']:.1f}..{out[-1]['x']:.1f}", flush=True)
    return out

REC_JS = r"""
(function(){
  if (window.__frec) return 'already';
  window.__frec = [];
  function snap(e){
    if(window.__frec.length>500) return;
    window.__frec.push({
      type:e.type, pressure:e.pressure, ptype:e.pointerType,
      buttons:e.buttons, isTrusted:e.isTrusted,
      cx:e.clientX, cy:e.clientY
    });
  }
  ['pointerdown','mousedown','pointermove','mousemove','pointerup','mouseup']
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


def cdp_mouse(page, typ, x, y, buttons=0, button="none", click_count=0, force=None):
    kw = dict(type=typ, x=round(x, 2), y=round(y, 2), button=button,
              buttons=buttons, clickCount=click_count, pointerType="mouse")
    if force is not None:
        kw["force"] = force
    return page.run_cdp("Input.dispatchMouseEvent", **kw)


def run_one(seg, force):
    pd = fresh_env()
    co = ChromiumOptions()
    co.set_browser_path(S.EDGE159)
    co.set_proxy(S.PROXY)
    co.set_user_data_path(pd)
    co.headless(HEADLESS)
    if FIXUA:
        co.set_user_agent(HEADFUL_UA)
    if MATCH_WIN:
        co.set_argument("--window-size=1536,864")
        co.set_argument("--force-device-scale-factor=1.25")
    if MATCH_FP:
        co.set_argument("--window-size=1051,797")
        co.set_user_agent(HEADFUL_UA)
    if OFFSCREEN:
        co.set_argument("--window-position=-3000,-3000")
    br = Chromium(co)
    page = br.latest_tab
    if MATCH_FP:
        page.run_cdp("Emulation.setDeviceMetricsOverride",
                     width=1028, height=706, deviceScaleFactor=1.25, mobile=False,
                     screenWidth=1536, screenHeight=864)
        fp = page.run_js("function(){return [screen.width,screen.height,window.outerWidth,"
                         "window.outerHeight,window.innerWidth,window.innerHeight,"
                         "window.devicePixelRatio,navigator.userAgent.indexOf('HeadlessChrome')];}")
        print("FP match:", fp, flush=True)
    try:
        try:
            page.get(S.EVENT, timeout=45)
        except Exception as e:
            print("goto err", str(e)[:80], flush=True)
        for i in range(28):
            time.sleep(1)
            if S.is_cleared(page.title):
                print("AUTO CLEARED (未弹滑块)", flush=True)
                return
            if get_frame(page):
                print(f"[{i+1}s] SLIDER READY force={force} headless={HEADLESS} fixua={FIXUA}", flush=True)
                break
        item = get_frame(page)
        if not item:
            print("NO FRAME", flush=True)
            return
        f, url, cls, geo = item
        print("install rec:", f.run_js("function(){return (" + REC_JS.strip() + ");}"), flush=True)
        play = align_seg(seg, geo) if ALIGN else seg
        t0 = prev = play[0]["ts"]
        for e in play:
            dt = max(0, e["ts"] - prev)
            if dt > 0:
                time.sleep(min(dt, 400) / 1000.0)
            prev = e["ts"]
            cx, cy = e["x"], e["y"]
            if e["t"] == "mousedown":
                cdp_mouse(page, "mousePressed", cx, cy, buttons=1, button="left",
                          click_count=1, force=force)
            elif e["t"] == "mousemove":
                bt = 1 if e.get("b", 0) else 0
                cdp_mouse(page, "mouseMoved", cx, cy, buttons=bt,
                          button="left" if bt else "none")
            elif e["t"] == "mouseup":
                cdp_mouse(page, "mouseReleased", cx, cy, buttons=0, button="left",
                          click_count=1, force=force)
        time.sleep(0.2)
        try:
            ev = f.run_js("function(){return window.__frec;}") or []
            g = f.run_js(P.FRAME_GEO_JS) or {}
        except Exception as ex:
            print("collect err", str(ex)[:60], flush=True)
            ev, g = [], {}
        pdwn = [e for e in ev if e["type"] == "pointerdown"]
        print("pointerdown:", pdwn, flush=True)
        print(f"mask={g.get('mask', {}).get('w')} slider={g.get('slider')} "
              f"immediate cleared={S.is_cleared(page.title)}", flush=True)
        for w in range(8):
            time.sleep(1)
            if S.is_cleared(page.title):
                print(f"*** CLEARED *** at +{w+1}s (force={force})", flush=True)
                return
        print(f"NOT CLEARED (force={force})", flush=True)
    finally:
        br.quit()
        H.kill_old_edgecore()
        shutil.rmtree(pd, ignore_errors=True)


def main():
    seg = pick_seg(json.load(open(os.path.join(HERE, "_manual_track.json"), encoding="utf-8"))["events"])
    print(f"seg={len(seg)} pts, dx={seg[-1]['x']-seg[0]['x']:.1f}, {seg[-1]['ts']-seg[0]['ts']}ms", flush=True)
    for r in range(ROUNDS):
        print(f"######## RUN {r+1}/{ROUNDS} ########", flush=True)
        run_one(seg, FORCE)


if __name__ == "__main__":
    main()
