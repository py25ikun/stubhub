#!/usr/bin/env python3
"""定位 DataDome 对 CDP 输入 vs 物理鼠标的检测点。

同一 captcha iframe 内挂只读监听，分别用 CDP dispatchMouseEvent 与 Win32 SendInput
触发短距离移动（不拖到终点，避免过盾销毁 iframe），抓取完整事件对象逐字段对比；
同时把 iframe 外链/内联 JS 拉下来搜索输入信号采集代码。
全程全新空环境、零反检测注入。
"""
import os, sys, time, json, shutil, tempfile, uuid, ctypes, re

for k in ["HTTPS_PROXY", "HTTP_PROXY", "https_proxy", "http_proxy"]:
    os.environ.pop(k, None)
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import slider_drag_dp as S
import save_captcha_html as H
import slider_sysmouse_drag as M
from DrissionPage import Chromium, ChromiumOptions
from ctypes import wintypes

PROPS_JS = r"""
(function(){
  if (window.__dcap) return 'already';
  window.__dcap = [];
  window.__tag = '';
  function props(e){
    return {
      tag: window.__tag, type: e.type,
      ctor: (e.constructor && e.constructor.name) || '',
      isTrusted: e.isTrusted,
      cx: e.clientX, cy: e.clientY, sx: e.screenX, sy: e.screenY,
      px: e.pageX, py: e.pageY, mx: e.movementX, my: e.movementY,
      buttons: e.buttons, button: e.button, which: e.which,
      ts: Math.round(e.timeStamp*100)/100, pnow: Math.round(performance.now()*100)/100,
      pid: e.pointerId, ptype: e.pointerType, isPrimary: e.isPrimary,
      pressure: e.pressure, width: e.width, height: e.height,
      tiltX: e.tiltX, tiltY: e.tiltY, twist: e.twist,
      bubbles: e.bubbles, cancelable: e.cancelable,
      coalesced: e.getCoalescedEvents ? e.getCoalescedEvents().length : -1,
      predicted: e.getPredictedEvents ? e.getPredictedEvents().length : -1
    };
  }
  ['mousedown','mousemove','mouseup','pointerdown','pointermove','pointerup',
   'pointerrawupdate','mouseover','mouseenter'].forEach(function(t){
    document.addEventListener(t, function(e){ if(window.__dcap.length<4000) window.__dcap.push(props(e)); }, true);
  });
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


def cdp_probe(page, x0, y0):
    page.run_js("function(){window.__tag='CDP';}")
    for i in range(8):
        x = x0 + i * 3
        t = "mousePressed" if i == 0 else ("mouseReleased" if i == 7 else "mouseMoved")
        bt = 1 if 0 < i < 7 else 0
        S.cdp_mouse(page, t, x, y0, buttons=bt,
                    button="left" if bt or i in (0, 7) else "none",
                    click_count=1 if i in (0, 7) else 0)
        time.sleep(0.012)


def sys_probe(x0, y0, bx, by, kx, ky):
    M.move_abs(bx + x0 * kx, by + y0 * ky)
    time.sleep(0.05)
    M.left_down()
    for i in range(1, 8):
        M.move_abs(bx + (x0 + i * 3) * kx, by + y0 * ky)
        time.sleep(0.012)
    M.left_up()


def main():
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
        f = None
        for i in range(28):
            time.sleep(1)
            if S.is_cleared(page.title):
                print("AUTO CLEARED", flush=True); return
            frames = [x for x in (page.get_frames(timeout=0.3) or [])
                      if "captcha-delivery" in (x.url or "") and "/captcha/" in (x.url or "")]
            if frames:
                try:
                    g = frames[0].run_js(S.SLIDER_JS)
                    if g and g.get("slider"):
                        f = frames[0]; break
                except Exception:
                    pass
        if not f:
            print("NO SLIDER", flush=True); return

        print("[1] install recorder", f.run_js("function(){return (" + PROPS_JS.strip() + ");}"), flush=True)
        # iframe script 源码采集
        scripts = f.run_js("function(){return Array.from(document.scripts).map(function(s){"
                           "return {src:s.src||'', inline:s.textContent||''};});}") or []
        print(f"[2] iframe scripts count={len(scripts)}", flush=True)
        for s in scripts:
            print(f"    src={s['src'][:120]} inline_len={len(s['inline'])}", flush=True)
        # 搜关键词
        kw = ["isTrusted", "getCoalescedEvents", "movementX", "pointerrawupdate",
              "pointermove", "mousemove", "pointerType", "pointerId", "screenX",
              "webdriver", "cdp", "Runtime", "automation", "timeStamp", "pressure"]
        blob = "\n".join((s["src"] + "\n" + s["inline"]) for s in scripts)
        print("[3] keyword hits in inline html/scripts:", {k: blob.lower().count(k.lower()) for k in kw}, flush=True)

        # 两点标定物理鼠标映射
        hwnd, _ = M.find_edgecore_hwnd()
        M.foreground(hwnd)
        ox, oy = M.viewport_origin(hwnd)
        f.run_js("function(){window.__cal={x:0,y:0};document.addEventListener('mousemove',"
                 "function(e){window.__cal={x:e.clientX,y:e.clientY};},true);}")
        got = []
        for sx, sy in [(ox + 250, oy + 250), (ox + 550, oy + 450)]:
            M.move_abs(sx, sy); time.sleep(0.15)
            c = f.run_js("function(){return window.__cal;}") or {"x": 0, "y": 0}
            got.append((sx, sy, c["x"], c["y"]))
        (sx1, sy1, cx1, cy1), (sx2, sy2, cx2, cy2) = got
        kx = (sx2 - sx1) / (cx2 - cx1) if cx2 != cx1 else 1.0
        ky = (sy2 - sy1) / (cy2 - cy1) if cy2 != cy1 else 1.0
        bx, by = sx1 - cx1 * kx, sy1 - cy1 * ky
        print(f"[4] calibrate screen=({bx:.1f}+css*{kx:.3f},{by:.1f}+css*{ky:.3f})", flush=True)

        f.run_js("function(){window.__dcap=[];}")
        cdp_probe(page, 300, 415)
        time.sleep(0.2)
        tag_cdp = f.run_js("function(){window.__tag='SYS';return 1;}")
        sys_probe(340, 415, bx, by, kx, ky)
        ev = f.run_js("function(){return window.__dcap;}") or []
        json.dump({"events": ev, "cal": [bx, by, kx, ky],
                   "scripts": [s["src"] for s in scripts]},
                  open(os.path.join(HERE, "_input_diag.json"), "w", encoding="utf-8"),
                  ensure_ascii=False, indent=1)
        print(f"[5] captured {len(ev)} events -> _input_diag.json", flush=True)

        # 分 tag 汇总字段
        for tag in ("CDP", "SYS"):
            sub = [e for e in ev if e.get("tag") == tag]
            print(f"=== {tag} ({len(sub)} events) ===", flush=True)
            keys = ["type", "ctor", "isTrusted", "coalesced", "predicted", "pid", "ptype",
                    "isPrimary", "pressure", "width", "height", "twist", "mx", "my",
                    "sx", "sy", "cx", "cy", "buttons"]
            for k in keys:
                vals = list(dict.fromkeys(str(e.get(k)) for e in sub))
                print(f"  {k:12s}: {vals[:6]}", flush=True)
    finally:
        br.quit()
        H.kill_old_edgecore()
        shutil.rmtree(pd, ignore_errors=True)


if __name__ == "__main__":
    main()
