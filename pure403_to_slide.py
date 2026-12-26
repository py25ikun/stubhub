#!/usr/bin/env python3
"""纯协议把 IP 打到 403 → 预置 403 挑战 cid → DrissionPage 触发滑块 → 贝塞尔拖到终点。

链路：
  1. dirty_ip()      : 纯协议无 cookie 高频打演出页 / listing POST，全部吃 403 x-dd-b=3
  2. get_challenge() : 取最后一次 403 响应下发的挑战 datadome(cid) 与 var dd
  3. open_with_cid() : EdgeCore159 打开首页 → CDP Network.setCookie 种入挑战 cid → 访问演出页
  4. dump + 找滑块   : 枚举所有 iframe，读 #captcha-container.className 与 .slider 几何
  5. drag_slider()   : CDP Input.dispatchMouseEvent(isTrusted=true) + 贝塞尔 + 微抖动拖到终点
  6. 验证过盾        : title 判定 + 保存通行 cookie 到 _e2e_cookie.json，纯协议复用验收

用法：
  python pure403_to_slide.py [打脏轮数] [重试次数]
"""
import os, sys, time, json, re, ast, random

for k in ["HTTPS_PROXY", "HTTP_PROXY", "https_proxy", "http_proxy"]:
    os.environ.pop(k, None)
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, r"D:/pythonProject/tlsfp/python")

import slider_drag_dp as S
import test_datadome_chain as chain
from curl_cffi import requests as cr
from tlsfp import Client
from DrissionPage import Chromium, ChromiumOptions

PROXY = S.PROXY
EVENT = S.EVENT
QUERY = EVENT + "?quantity=1&page=1"
PR = {"https": PROXY, "http": PROXY}


def _dd(text):
    m = re.search(r"var dd=(\{.*?\})</script>", text)
    if not m:
        return None
    try:
        return ast.literal_eval(m.group(1))
    except Exception:
        return None


def dirty_ip(rounds=8):
    """纯协议无 cookie 高频请求，把出口打到持续 403，并返回最后一次挑战 cid/dd。"""
    print(f"\n### 阶段一：纯协议打脏 IP（{rounds} 轮）###", flush=True)
    last_cid, last_dd = None, None
    n403 = 0
    for i in range(1, rounds + 1):
        try:
            if i % 3 == 0:
                h = chain.query_headers()
                h["accept-encoding"] = "gzip, deflate, br, zstd"
                r = cr.post(QUERY, data=chain.POST_BODY, impersonate="chrome124",
                            proxies=PR, headers=h, timeout=20)
            elif i % 3 == 1:
                os.environ["HTTPS_PROXY"] = os.environ["HTTP_PROXY"] = PROXY
                with Client(fingerprint="edge159", timeout=25) as c:
                    h = chain.doc_headers(referer=chain.HOME, site="same-origin")
                    h["accept-encoding"] = "gzip, deflate, br, zstd"
                    r0 = c.get(EVENT, headers=h)
                status = r0.status
                xdb = (r0.headers or {}).get("X-Dd-B", "-")
                b = r0.body if isinstance(r0.body, bytes) else str(r0.body).encode()
                try:
                    import brotli
                    b = brotli.decompress(b)
                except Exception:
                    pass
                txt = b.decode("utf-8", "replace")
                sc = (r0.headers or {}).get("Set-Cookie", "")
                mc = re.search(r"datadome=([^;]+)", sc)
                last_cid = mc.group(1) if mc else last_cid
                dd = _dd(txt)
                if dd:
                    last_dd = dd
                if status == 403:
                    n403 += 1
                print(f"  [{i:02d}] status={status} x-dd-b={xdb} rt={dd.get('rt') if dd else '-'} "
                      f"cid={'Y' if mc else 'N'}", flush=True)
                time.sleep(random.uniform(0.2, 0.5))
                continue
            else:
                r = cr.get(EVENT, impersonate="chrome124", proxies=PR,
                           headers={"accept-language": "zh-CN,zh;q=0.9",
                                    "accept-encoding": "gzip, deflate, br, zstd"}, timeout=20)
            status = r.status_code
            xdb = r.headers.get("x-dd-b", "-")
            mc = re.search(r"datadome=([^;]+)", r.headers.get("set-cookie", ""))
            last_cid = mc.group(1) if mc else last_cid
            dd = _dd(r.text)
            if dd:
                last_dd = dd
            if status == 403:
                n403 += 1
            print(f"  [{i:02d}] status={status} x-dd-b={xdb} rt={dd.get('rt') if dd else '-'} "
                  f"cid={'Y' if mc else 'N'}", flush=True)
        except Exception as e:
            print(f"  [{i:02d}] ERR {str(e)[:80]}", flush=True)
        time.sleep(random.uniform(0.2, 0.5))
    print(f"  403={n403}/{rounds} challenge_cid={'Y' if last_cid else 'N'} "
          f"dd_rt={last_dd.get('rt') if last_dd else '-'}", flush=True)
    return last_cid, last_dd


# ★ DrissionPage run_js 只认 function(){}，箭头函数 () => {} 会被当定义不执行、恒返回 null
FRAME_GEO_JS = """function(){
  const g = s => { const e=document.querySelector(s); if(!e) return null;
    const r=e.getBoundingClientRect();
    return {x:r.x,y:r.y,w:r.width,h:r.height,cls:e.className||''}; };
  const c = document.querySelector('#captcha-container');
  return {slider:g('.slider'), container:g('.sliderContainer'),
          target:g('.sliderTarget'), mask:g('.sliderMask'),
          okslider:g('.dd-slider'),
          captchaCls:c?c.className:'', bodyCls:document.body?document.body.className:''};
}"""


def dump_frames(page, verbose=False):
    """枚举 captcha iframe，返回 [(frame, url, cls, geo)]，对已 detached 的 frame 容错。"""
    out = []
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
            geo = f.run_js(FRAME_GEO_JS) or {}
            cls = geo.get("captchaCls", "")
        except Exception:
            cls, geo = "", {}
        out.append((f, url, cls, geo))
        if verbose:
            print(f"   FRAME {url[:95]} cls={cls} slider={bool(geo.get('slider'))}", flush=True)
    return out


# 降信任扰动：让 interstitial 的 Device check 拿低分、从无感升到滑块（而非直接硬封）
JITTER_JS = r"""
(() => {
  const gv = v => ({ get: () => v, configurable: true });
  Object.defineProperty(navigator, 'hardwareConcurrency', gv(2));
  Object.defineProperty(navigator, 'deviceMemory', gv(1));
  Object.defineProperty(navigator, 'languages', gv(['en-US','en']));
  Object.defineProperty(navigator, 'platform', gv('Win32'));
  try {
    const orig = HTMLCanvasElement.prototype.getContext;
    HTMLCanvasElement.prototype.getContext = function(...a) {
      const ctx = orig.apply(this, a);
      if (ctx && ctx.getImageData) {
        const og = ctx.getImageData.bind(ctx);
        ctx.getImageData = function(x,y,w,h) {
          const d = og(x,y,w,h);
          for (let i=0;i<d.data.length;i+=4) d.data[i]^= (i%7)+1;
          return d;
        };
      }
      return ctx;
    };
  } catch(e) {}
})();
"""


def make_browser(weak=False, headless=False, jitter=False):
    co = ChromiumOptions()
    co.set_browser_path(S.EDGE159)
    co.set_proxy(PROXY)
    co.set_user_agent(S.UA)
    args = ["--no-first-run", "--no-default-browser-check", "--disable-infobars", "--lang=zh-CN"]
    if not weak:
        args.append("--disable-blink-features=AutomationControlled")
    if headless:
        args.append("--headless=new")
    for a in args:
        co.set_argument(a)
    co.set_local_port(random.randint(9300, 9900))
    br = Chromium(co)
    page = br.latest_tab
    if not weak:
        page.run_cdp("Page.addScriptToEvaluateOnNewDocument", source=S.STEALTH)
    if jitter:
        page.run_cdp("Page.addScriptToEvaluateOnNewDocument", source=JITTER_JS)
    return br, page


def run_once(attempt=1, seed_cid=True, weak=False, dump=False, headless=False, jitter=False):
    print(f"\n### 阶段二：DrissionPage 打开页面（attempt {attempt}, seed={seed_cid}, "
          f"weak={weak}, headless={headless}, jitter={jitter}）###", flush=True)
    cid, dd = dirty_ip(8)
    br, page = make_browser(weak, headless, jitter)
    try:
        page.get(chain.HOME, timeout=40)
        if seed_cid and cid:
            page.run_cdp("Network.setCookie", name="datadome", value=cid,
                         domain=".stubhub.com", path="/", secure=True)
            print("  已预置 403 挑战 cid", cid[:40], flush=True)
        try:
            page.get(EVENT, timeout=45)
        except Exception as e:
            print("  goto err", str(e)[:90], flush=True)

        for i in range(28):
            time.sleep(1)
            if S.is_cleared(page.title):
                print(f"  [{i+1}s] AUTO CLEARED title={page.title[:55]}", flush=True)
                ok = S.save_cookie(br, "auto")
                return ok
            finfo = dump_frames(page, verbose=dump or i in (3, 8, 15, 22))
            for f, url, cls, geo in finfo:
                s = geo.get("slider") or geo.get("okslider")
                if s and ("captcha-custom" in cls or "slider" in cls.lower() or s.get("w", 0) > 0):
                    print(f"  [{i+1}s] SLIDER FOUND cls={cls}", flush=True)
                    print("  geo =", json.dumps(geo, ensure_ascii=False), flush=True)
                    # 计算 iframe 视口偏移
                    off = {"x": 0, "y": 0}
                    try:
                        ifr = page('iframe[src*="captcha-delivery"]', timeout=1)
                        off["x"], off["y"] = ifr.rect.viewport_location
                    except Exception:
                        pass
                    c = geo.get("container")
                    t = geo.get("target")
                    x0 = off["x"] + s["x"] + s["w"] / 2
                    y0 = off["y"] + s["y"] + s["h"] / 2
                    x1 = off["x"] + (t["x"] + t["w"] / 2 if t else (c["x"] + c["w"] - s["w"] / 2))
                    print(f"  drag ({x0:.0f},{y0:.0f}) -> ({x1:.0f},{y0:.0f}) dist={x1-x0:.0f}px",
                          flush=True)
                    S.drag_slider(page, x0, y0, x1, y0)
                    # ★ 拖动后 iframe 会被销毁，不要再对 f 调 run_js，只跟踪主页面
                    for w in range(18):
                        time.sleep(1)
                        if S.is_cleared(page.title) and "captcha-delivery" not in page.url:
                            print(f"  [{w+1}s] CLEARED AFTER SLIDE title={page.title[:60]}", flush=True)
                            return S.save_cookie(br, "slide")
                        if w in (3, 8, 12):
                            print(f"  [{w+1}s] post-slide title={page.title[:50]} "
                                  f"frames={len(dump_frames(page))}", flush=True)
                    print("  NOT CLEARED after slide", flush=True)
                    S.save_cookie(br, "debug")
                    return False
            if i in (5, 12, 20):
                print(f"  [{i+1}s] waiting title={page.title[:45]} "
                      f"frames={len(dump_frames(page))}", flush=True)
        print("  NO SLIDER final title=", page.title[:60], flush=True)
        return False
    finally:
        br.quit()


if __name__ == "__main__":
    import save_captcha_html as H
    H.kill_old_edgecore()
    nums = [int(x) for x in sys.argv[1:] if x.isdigit()]
    retries = nums[0] if nums else 2
    dump = "dump" in sys.argv
    weak = "weak" in sys.argv
    headless = "headless" in sys.argv
    jitter = "jitter" in sys.argv
    for a in range(1, retries + 1):
        if run_once(a, seed_cid=True, weak=weak, dump=dump, headless=headless, jitter=jitter):
            print("=== SUCCESS ===", flush=True)
            sys.exit(0)
        time.sleep(2)
    print("=== ALL FAILED ===", flush=True)
