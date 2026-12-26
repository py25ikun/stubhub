#!/usr/bin/env python3
"""录制真人手动滑动滑块的真实轨迹（只读监听，不改环境）。

只在所有 document 挂 addEventListener 记录 mouse 事件坐标/时序，
不修改 navigator/canvas/任何属性、不注入反检测、不注入 cookie。
Python 侧边滑边轮询 iframe 缓存轨迹快照，避免过盾时 iframe 销毁导致丢失。
"""
import os, sys, time, json, re, shutil, tempfile, uuid

for k in ["HTTPS_PROXY", "HTTP_PROXY", "https_proxy", "http_proxy"]:
    os.environ.pop(k, None)
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import slider_drag_dp as S
import pure403_to_slide as P
import save_captcha_html as H
from DrissionPage import Chromium, ChromiumOptions

# 纯只读监听脚本：addEventListener 捕获鼠标事件，不改任何属性
# 直接注入到 captcha 跨域 iframe 内部（OOPIF，addScriptToEvaluateOnNewDocument 进不去）
RECORDER_JS = r"""
(function(){
  if (window.__dd_rec) return 'already';
  window.__dd_rec = true;
  window.__dd_track = [];
  var T = window.__dd_track;
  function rec(e){
    if (T.length > 8000) return;
    T.push({t:e.type, x:e.clientX, y:e.clientY,
            sx:e.screenX, sy:e.screenY,
            ts:Math.round(performance.now()), b:e.buttons,
            cl:(e.target&&e.target.className)?String(e.target.className).slice(0,48):''});
  }
  document.addEventListener('mousedown', rec, true);
  document.addEventListener('mousemove', rec, true);
  document.addEventListener('mouseup', rec, true);
  return 'installed';
})()
"""

def fresh_env():
    """每次启动全新空环境：杀旧 EdgeCore + 删除 DP 固定 profile + 用全新随机空目录。"""
    H.kill_old_edgecore()
    base = os.path.join(os.environ.get("LOCALAPPDATA", tempfile.gettempdir()), "Temp", "DrissionPage", "userData")
    # 删除 DP 按端口固定的复用 profile（带着上次过盾 cookie 的元凶）
    for name in os.listdir(base) if os.path.isdir(base) else []:
        shutil.rmtree(os.path.join(base, name), ignore_errors=True)
    # 再显式指定一个全新空目录，双保险
    new_dir = os.path.join(base, "fresh_" + uuid.uuid4().hex[:10])
    shutil.rmtree(new_dir, ignore_errors=True)
    return new_dir

PROFILE_DIR = fresh_env()
co = ChromiumOptions()
co.set_browser_path(S.EDGE159)
co.set_proxy(S.PROXY)
co.set_user_data_path(PROFILE_DIR)
br = Chromium(co)
page = br.latest_tab

print("=== 录制模式：全新空环境 + 只读鼠标监听（不改任何属性/cookie）===", flush=True)
print(f"profile={PROFILE_DIR}", flush=True)
try:
    page.get(S.EVENT, timeout=45)
except Exception as e:
    print("goto err", str(e)[:100], flush=True)
print(">>> 请在窗口中手动滑动滑块；轨迹会被逐帧缓存 <<<", flush=True)

tracks = {}   # url -> 最新轨迹快照
cleared = False
installed = set()

def poll_tracks():
    """遍历 captcha iframe：幂等挂只读监听（文档重建自动重装），逐帧读取 __dd_track。"""
    try:
        frames = page.get_frames(timeout=0.2) or []
    except Exception:
        return
    for f in frames:
        try:
            url = f.url or ""
        except Exception:
            continue
        if "captcha-delivery" not in url or "/captcha/" not in url:
            continue
        try:
            st = f.run_js("function(){return (" + RECORDER_JS.strip() + ");}")
            if st == "installed":
                print(f"[rec] iframe 注入只读监听 url={url[:70]}", flush=True)
            arr = f.run_js("function(){return window.__dd_track||[];}")
            if arr and len(arr) > (len(tracks.get(url, []))):
                tracks[url] = arr
        except Exception:
            pass

t_start = time.time()
try:
    for i in range(1600):
        time.sleep(0.15)
        sec = int(time.time() - t_start)
        poll_tracks()
        ttl = page.title or ""
        if S.is_cleared(ttl) and "captcha-delivery" not in (page.url or ""):
            if not cleared:
                print(f"[{sec}s] *** CLEARED *** title={ttl[:65]}（保持窗口打开，等你手动滑以录制轨迹）", flush=True)
            cleared = True
        if i % 100 == 99:
            total = sum(len(v) for v in tracks.values())
            print(f"[{sec}s] 等待中 title={ttl[:40]} 已录事件={total}", flush=True)
        # 录到足够真人滑动轨迹且已过盾，才收尾退出；否则一直保持窗口打开
        if cleared:
            best_now = max((len(v) for v in tracks.values()), default=0)
            if best_now >= 40:
                print(f"[{sec}s] 已录到 {best_now} 个事件，收尾保存", flush=True)
                break
    else:
        print("TIMEOUT 未录够轨迹", flush=True)

    # 选点数最多的轨迹作为真人滑动记录
    best_url, best = "", []
    for url, arr in tracks.items():
        if len(arr) > len(best):
            best_url, best = url, arr
    print(f"best track: {len(best)} events, url={best_url[:90]}", flush=True)
    if best:
        # 保存完整轨迹 + 分段统计
        out = {"url": best_url, "cleared": cleared, "events": best}
        json.dump(out, open(os.path.join(HERE, "_manual_track.json"), "w", encoding="utf-8"),
                  ensure_ascii=False, indent=1)
        # 打印分段（按 mousedown 切）
        segs, cur = [], []
        for e in best:
            if e["t"] == "mousedown" and cur:
                segs.append(cur); cur = []
            cur.append(e)
        if cur: segs.append(cur)
        print(f"segments={len(segs)}", flush=True)
        for si, seg in enumerate(segs):
            mv = [e for e in seg if e["t"] == "mousemove"]
            down = [e for e in seg if e["t"] == "mousedown"]
            up = [e for e in seg if e["t"] == "mouseup"]
            if not down: continue
            x0, y0 = down[0]["x"], down[0]["y"]
            xe, ye = (up[-1]["x"], up[-1]["y"]) if up else ((mv[-1]["x"], mv[-1]["y"]) if mv else (x0,y0))
            dur = (seg[-1]["ts"] - seg[0]["ts"])
            print(f"  seg{si}: {len(seg)} ev, move={len(mv)}, "
                  f"({x0:.0f},{y0:.0f})->({xe:.0f},{ye:.0f}) dx={xe-x0:.0f} dur={dur}ms", flush=True)
        print("SAVED _manual_track.json", flush=True)
    else:
        print("NO TRACK CAPTURED", flush=True)
finally:
    br.quit()
    H.kill_old_edgecore()
    shutil.rmtree(PROFILE_DIR, ignore_errors=True)
