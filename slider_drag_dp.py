#!/usr/bin/env python3
"""DrissionPage 驱动 EdgeCore159 过 DataDome Slider（贝塞尔曲线 + 微抖动）。

两种模式：
  python slider_drag_dp.py            # 自然访问：若自动无感过盾直接产 cookie；弹出滑块则拖动
  python slider_drag_dp.py force      # 强制挑战页：纯协议拿挑战参数拼 /captcha/ URL，强制渲染滑块再拖动

核心原理：
- 用 CDP Input.dispatchMouseEvent 发送输入事件（isTrusted=true），非页面 dispatchEvent
- 轨迹 = 三次贝塞尔曲线 + 非线性加减速 + 高频微抖动 + 起止停顿 + 不规则时序
- 浏览器与纯协议必须用同一出口（Clash 7897），cookie 绑定出口 IP
"""
import os, sys, time, json, glob, re, random, math, ast, urllib.parse

for k in ["HTTPS_PROXY", "HTTP_PROXY", "https_proxy", "http_proxy"]:
    os.environ.pop(k, None)
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from DrissionPage import Chromium, ChromiumOptions

_cands = glob.glob(r"C:\Program Files (x86)\Microsoft\EdgeCore\159.*\msedge.exe")
EDGE159 = sorted(_cands,
                 key=lambda p: [int(x) for x in re.findall(r"\d+", p.split("\\")[-2])])[-1] \
    if _cands else r"C:\Program Files (x86)\Microsoft\EdgeCore\159.0.4402.55\msedge.exe"
PROXY = os.environ.get("FARM_PROXY", "http://127.0.0.1:7897")
EVENT = ("https://www.stubhub.com/los-angeles-lakers-los-angeles-tickets-12-27-2026/"
         "event/161689731/")
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/159.0.0.0 Safari/537.36")
STEALTH = r"""
(() => {
  const gv = v => ({ get: () => v, configurable: true });
  Object.defineProperty(navigator, 'webdriver', gv(undefined));
  Object.defineProperty(navigator, 'languages', gv(['zh-CN','zh','en','en-GB','en-US']));
  Object.defineProperty(navigator, 'hardwareConcurrency', gv(16));
  Object.defineProperty(navigator, 'deviceMemory', gv(16));
  window.chrome = window.chrome || { runtime: {}, loadTimes: ()=>{}, csi: ()=>{}, app: {} };
  for (const k of Object.keys(window)) if (/cdc_|__playwright|__pw|selenium/i.test(k)) {
    try { delete window[k]; } catch(e) {}
  }
})();
"""
CLEAR_TITLES = ("Tickets", "Lakers", "湖人", "Memphis")


def get_challenge_url():
    """纯协议无 cookie 打演出页，从 403 响应的 var dd 拼出 /captcha/ 挑战 URL。"""
    from curl_cffi import requests as cr
    proxies = {"https": PROXY, "http": PROXY}
    r = cr.get(EVENT, impersonate="chrome124", proxies=proxies,
               headers={"accept-language": "zh-CN,zh;q=0.9"}, timeout=25)
    t = r.text
    m = re.search(r"var dd=(\{.*?\})</script>", t)
    if not m:
        print("[challenge] no var dd, status=", r.status_code, "len=", len(t), flush=True)
        return None, None
    dd = ast.literal_eval(m.group(1))
    qs = urllib.parse.urlencode({
        "initialCid": dd.get("cid", ""),
        "hash": dd.get("hsh", ""),
        "cid": dd.get("cookie", ""),
        "t": dd.get("t") or dd.get("b", ""),
        "s": dd.get("s", ""),
        "e": dd.get("e", ""),
        "dm": "cd",
        "referer": EVENT,
    })
    url = f"https://{dd.get('host', 'geo.captcha-delivery.com')}/captcha/?{qs}"
    print(f"[challenge] rt={dd.get('rt')} t={dd.get('t')} host={dd.get('host')} url={url[:120]}", flush=True)
    return url, dd


def bezier_track(x0, y0, x1, y1, n=48):
    """三次贝塞尔 + 人类运动学：非线性加减速、垂直微弧、高频微抖动、起止停顿。"""
    dx = x1 - x0
    p0 = (x0, y0)
    p1 = (x0 + dx * random.uniform(0.18, 0.30), y0 + random.uniform(-4, 4))
    p2 = (x0 + dx * random.uniform(0.68, 0.82), y0 + random.uniform(-5, 5))
    p3 = (x1, y1)

    def cubic(t):
        mt = 1 - t
        return (mt**3*p0[0] + 3*mt**2*t*p1[0] + 3*mt*t**2*p2[0] + t**3*p3[0],
                mt**3*p0[1] + 3*mt**2*t*p1[1] + 3*mt*t**2*p2[1] + t**3*p3[1])

    raw = []
    for i in range(n + 1):
        u = i / n
        ease = u*u*(3 - 2*u)
        ease = 0.72 * ease + 0.28 * (1 - (1 - u)**3)
        raw.append(ease)
    for i in range(1, len(raw)):
        if raw[i] < raw[i-1]:
            raw[i] = raw[i-1]

    track = []
    for i, t in enumerate(raw):
        bx, by = cubic(t)
        amp = 0.0 if i in (0, n) else random.uniform(0.4, 1.4)
        jx, jy = random.gauss(0, amp), random.gauss(0, amp * 1.1)
        base = 26 - 10 * math.sin(math.pi * i / n)
        dt = max(8, int(base + random.gauss(0, 6)))
        track.append((bx + jx, by + jy, dt))
    return track


def cdp_mouse(page, typ, x, y, buttons=0, button="none", click_count=0):
    return page.run_cdp("Input.dispatchMouseEvent", type=typ, x=round(x, 2), y=round(y, 2),
                        button=button, buttons=buttons, clickCount=click_count,
                        pointerType="mouse")


def drag_slider(page, x0, y0, x1, y1):
    track = bezier_track(x0, y0, x1, y1)
    cdp_mouse(page, "mouseMoved", x0, y0)
    time.sleep(random.uniform(0.09, 0.16))
    cdp_mouse(page, "mousePressed", x0, y0, buttons=1, button="left", click_count=1)
    time.sleep(random.uniform(0.05, 0.11))
    for x, y, dt in track[1:]:
        cdp_mouse(page, "mouseMoved", x, y, buttons=1, button="left")
        time.sleep(dt / 1000.0)
    ex, ey, _ = track[-1]
    time.sleep(random.uniform(0.08, 0.18))
    cdp_mouse(page, "mouseReleased", ex, ey, buttons=0, button="left", click_count=1)
    print(f"[drag] {len(track)} pts ({x0:.0f},{y0:.0f}) -> ({ex:.0f},{ey:.0f})", flush=True)
    return len(track)


def find_slider(page):
    """全量枚举 captcha iframe（抗 iframe 反复重建/detached），返回 (off, geo)；找不到返回 None。"""
    try:
        frames = page.get_frames(timeout=0.3) or []
    except Exception:
        frames = []
    seen = set()
    for f in frames:
        try:
            url = f.url or ""
        except Exception:
            continue
        if "captcha-delivery" not in url or "/captcha/" not in url or url in seen:
            continue
        seen.add(url)
        try:
            geo = f.run_js(SLIDER_JS)
        except Exception:
            continue
        if geo and any(geo.get(k) for k in ("slider", "okslider")):
            off = {"x": 0, "y": 0}
            try:
                ifr = page('iframe[src*="captcha-delivery"]', timeout=1)
                off["x"], off["y"] = ifr.rect.viewport_location
            except Exception:
                pass
            return off, geo
    # 顶层挑战页（force 模式直接打开 /captcha/）
    try:
        geo = page.run_js(SLIDER_JS)
        if geo and any(geo.get(k) for k in ("slider", "okslider")):
            return {"x": 0, "y": 0}, geo
    except Exception:
        pass
    return None


SLIDER_JS = """function(){
  const g = s => { const e=document.querySelector(s); if(!e) return null;
    const r=e.getBoundingClientRect();
    return {x:r.x,y:r.y,w:r.width,h:r.height,cls:e.className||''}; };
  return {slider:g('.slider'), container:g('.sliderContainer'),
          target:g('.sliderTarget'), mask:g('.sliderMask'),
          okslider:g('.dd-slider'), captchaCls:(document.querySelector('#captcha-container')||{}).className||'',
          bodyCls:document.body.className};
}"""


def is_cleared(title):
    return any(k in (title or "") for k in CLEAR_TITLES)


def save_cookie(br, tag):
    ck = br.cookies(all_info=True)
    dd = next((x["value"] for x in ck if x["name"] == "datadome" and
               x.get("domain", "").endswith("stubhub.com")), None)
    if not dd:
        dd = next((x["value"] for x in ck if x["name"] == "datadome"), None)
    print(f"[{tag}] datadome len={len(dd or '')} prefix={(dd or '')[:45]}", flush=True)
    if dd and len(dd) > 100:
        json.dump({"datadome": dd, "cookies": ck},
                  open(os.path.join(HERE, "_e2e_cookie.json"), "w", encoding="utf-8"))
        print("SAVED _e2e_cookie.json", flush=True)
        return True
    return False


def run_once(force=False, attempt=1, weak=False):
    mode = "FORCE-CHALLENGE" + ("-WEAK" if weak else "") if force else "NATURAL"
    print(f"\n=== attempt {attempt} | {mode} | edge={os.path.basename(EDGE159)} ===", flush=True)
    co = ChromiumOptions()
    co.set_browser_path(EDGE159)
    co.set_proxy(PROXY)
    co.set_user_agent(UA)
    args = ["--no-first-run", "--no-default-browser-check", "--disable-infobars", "--lang=zh-CN"]
    if not weak:
        args.append("--disable-blink-features=AutomationControlled")
    for a in args:
        co.set_argument(a)
    co.set_local_port(random.randint(9300, 9900))
    br = Chromium(co)
    page = br.latest_tab
    if not weak:
        try:
            page.run_cdp("Page.addScriptToEvaluateOnNewDocument", source=STEALTH)
        except Exception as e:
            print("stealth err", str(e)[:80], flush=True)

    challenge_url = None
    if force:
        challenge_url, dd = get_challenge_url()
        if not challenge_url:
            br.quit()
            return False

    try:
        page.get(challenge_url or EVENT, timeout=45)
    except Exception as e:
        print("goto err", str(e)[:100], flush=True)

    # 自然模式若 3s 内已过盾，直接收工
    if not force:
        for i in range(3):
            time.sleep(1)
            if is_cleared(page.title):
                print(f"[{i+1}s] AUTO CLEARED (no slider) title={page.title[:55]}", flush=True)
                ok = save_cookie(br, "auto")
                br.quit()
                return ok

    found = None
    for i in range(26):
        time.sleep(1)
        found = find_slider(page)
        if found:
            print(f"[{i+1}s] SLIDER READY", flush=True)
            time.sleep(random.uniform(0.8, 1.4))
            break
        if is_cleared(page.title) and not force:
            print(f"[{i+1}s] AUTO CLEARED title={page.title[:55]}", flush=True)
            ok = save_cookie(br, "auto")
            br.quit()
            return ok
        if i in (5, 12, 20):
            print(f"[{i+1}s] waiting title={page.title[:50]}", flush=True)

    if not found:
        print(f"NO SLIDER, title={page.title[:60]}", flush=True)
        br.quit()
        return False

    off, geo = found
    print("offset", off, "geo", json.dumps(geo, ensure_ascii=False), flush=True)
    s = geo.get("slider") or geo.get("okslider")
    c = geo.get("container")
    t = geo.get("target")
    x0 = off["x"] + s["x"] + s["w"]/2
    y0 = off["y"] + s["y"] + s["h"]/2
    x1 = off["x"] + (t["x"] + t["w"]/2 if t else (c["x"] + c["w"] - s["w"]/2))
    print(f"drag ({x0:.0f},{y0:.0f}) -> ({x1:.0f},{y0:.0f}) dist={x1-x0:.0f}px", flush=True)
    drag_slider(page, x0, y0, x1, y0)

    for w in range(14):
        time.sleep(1)
        title = page.title
        if w in (2, 5, 9, 13):
            print(f"[{w+1}s] post-drag title={title[:55]} url={page.url[:80]}", flush=True)
        if title and is_cleared(title) and "captcha-delivery" not in page.url:
            print(f"[{w+1}s] CLEARED AFTER SLIDE title={title[:60]}", flush=True)
            ok = save_cookie(br, "slide")
            br.quit()
            return ok
    print("NOT CLEARED after slide, title=", page.title[:60], flush=True)
    save_cookie(br, "debug")
    br.quit()
    return False


if __name__ == "__main__":
    force = "force" in sys.argv
    weak = "weak" in sys.argv
    nums = [int(x) for x in sys.argv[1:] if x.isdigit()]
    n = nums[0] if nums else 2
    for a in range(1, n + 1):
        if run_once(force, a, weak):
            print("=== SUCCESS ===", flush=True)
            sys.exit(0)
        time.sleep(2)
    print("=== ALL FAILED ===", flush=True)
