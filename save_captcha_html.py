#!/usr/bin/env python3
"""关旧实例 → DrissionPage 进页面触发滑块 → 保存渲染后 HTML 落盘分析滑块位置。

关键修正：DrissionPage 的 run_js 只认 function(){} 形式，不认箭头函数 () => {}。
用法：
  python save_captcha_html.py [seed|natural] [headless]
"""
import os, sys, time, json, re, ast, random

for k in ["HTTPS_PROXY", "HTTP_PROXY", "https_proxy", "http_proxy"]:
    os.environ.pop(k, None)
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, r"D:/pythonProject/tlsfp/python")

import slider_drag_dp as S
import pure403_to_slide as P
import test_datadome_chain as chain
from curl_cffi import requests as cr
from DrissionPage import Chromium, ChromiumOptions

PROXY = S.PROXY
EVENT = S.EVENT
PR = {"https": PROXY, "http": PROXY}

# ★ 正确写法：function(){} 开头，DrissionPage 才用 Runtime.callFunctionOn 执行
HTML_JS = "function(){return document.documentElement ? document.documentElement.outerHTML : '';}"
DOM_JS = """function(){
  const g = s => { const e=document.querySelector(s); if(!e) return null;
    const r=e.getBoundingClientRect();
    return {x:r.x,y:r.y,w:r.width,h:r.height,cls:e.className||'',id:e.id||'',
            vis:getComputedStyle(e).display!=='none' && getComputedStyle(e).visibility!=='hidden'}; };
  const all=[];
  document.querySelectorAll('*').forEach(e=>{
    const cls=(typeof e.className==='string'?e.className:'');
    if(/slider|puzzle|handle|thumb|track|hard_block|device_check|captcha__human|captcha__contact|captcha-container/i.test(cls)){
      const r=e.getBoundingClientRect();
      all.push({tag:e.tagName,cls:cls.slice(0,100),id:e.id,
                x:Math.round(r.x),y:Math.round(r.y),w:Math.round(r.width),h:Math.round(r.height),
                vis:getComputedStyle(e).display!=='none'&&getComputedStyle(e).visibility!=='hidden',
                txt:(e.innerText||'').slice(0,60)});
    }
  });
  return {title:document.title, bodyCls:document.body?document.body.className:'',
          rs:document.readyState, len:(document.documentElement?document.documentElement.outerHTML:'').length,
          cap:g('#captcha-container'), slider:g('.slider'), container:g('.sliderContainer'),
          target:g('.sliderTarget'), mask:g('.sliderMask'), text:g('.sliderText'),
          canvases:document.querySelectorAll('canvas').length,
          els:all.slice(0,40), head:(document.body?document.body.innerText:'').slice(0,300)};
}"""


def kill_old_edgecore():
    """只关闭 EdgeCore 自动化实例，不动系统 Edge。"""
    try:
        import psutil
        killed = 0
        for p in psutil.process_iter(["name", "exe"]):
            try:
                exe = p.info.get("exe") or ""
                if "EdgeCore" in exe and (p.info.get("name") or "").lower() == "msedge.exe":
                    p.terminate(); killed += 1
            except Exception:
                pass
        if killed:
            print(f"[cleanup] terminated {killed} old EdgeCore processes", flush=True)
            time.sleep(0.8)
    except Exception as e:
        print("[cleanup] psutil err", str(e)[:60], flush=True)


def get_403_cid():
    r = cr.get(EVENT, impersonate="chrome124", proxies=PR,
               headers={"accept-language": "zh-CN,zh;q=0.9"}, timeout=25)
    m = re.search(r"datadome=([^;]+)", r.headers.get("set-cookie", ""))
    print(f"[pure403] status={r.status_code} x-dd-b={r.headers.get('x-dd-b')} cid={'Y' if m else 'N'}",
          flush=True)
    return m.group(1) if m else None


def main():
    seed = "natural" not in sys.argv
    headless = "headless" in sys.argv
    kill_old_edgecore()
    cid = get_403_cid() if seed else None

    br, page = P.make_browser(weak=False, headless=headless, jitter=False)
    try:
        page.get(chain.HOME, timeout=40)
        if cid:
            page.run_cdp("Network.setCookie", name="datadome", value=cid,
                         domain=".stubhub.com", path="/", secure=True)
        try:
            page.get(EVENT, timeout=45)
        except Exception as e:
            print("goto err", str(e)[:90], flush=True)

        saved = False
        for i in range(30):
            time.sleep(1)
            title = page.title or ""
            if S.is_cleared(title):
                print(f"[{i+1}s] AUTO CLEARED title={title[:55]}", flush=True)
                break
            # 保存主页面 HTML（首次）
            if i == 2:
                try:
                    mh = page.run_js(HTML_JS)
                    if mh:
                        open(os.path.join(HERE, "_captcha_main.html"), "w", encoding="utf-8").write(mh)
                        print(f"[save] main html {len(mh)}B -> _captcha_main.html", flush=True)
                except Exception as e:
                    print("main html err", str(e)[:80], flush=True)
            # 取 captcha iframe
            try:
                frames = page.get_frames(timeout=0.3) or []
            except Exception:
                frames = []
            cf = None
            for f in frames:
                try:
                    if "captcha-delivery" in (f.url or "") and "/captcha/" in (f.url or ""):
                        cf = f; break
                except Exception:
                    pass
            if cf:
                try:
                    dom = cf.run_js(DOM_JS)
                except Exception as e:
                    dom = None
                    print(f"[{i+1}s] frame DOM_JS err {str(e)[:90]}", flush=True)
                if dom and dom.get("len", 0) > 500:
                    print(f"[{i+1}s] FRAME DOM len={dom['len']} title={dom.get('title')} "
                          f"capcls={dom.get('cap') and dom['cap']['cls']} "
                          f"slider={bool(dom.get('slider'))} canvases={dom.get('canvases')}", flush=True)
                    # 落盘完整 HTML
                    try:
                        fh = cf.run_js(HTML_JS)
                        if fh:
                            open(os.path.join(HERE, "_captcha_frame.html"), "w", encoding="utf-8").write(fh)
                            json.dump({"url": cf.url, "dom": dom},
                                      open(os.path.join(HERE, "_captcha_dom.json"), "w", encoding="utf-8"),
                                      ensure_ascii=False, indent=2)
                            print(f"[save] frame html {len(fh)}B -> _captcha_frame.html, dom -> _captcha_dom.json",
                                  flush=True)
                            saved = True
                            if dom.get("slider") or dom.get("container"):
                                print("*** SLIDER ELEMENT FOUND ***", flush=True)
                                break
                    except Exception as e:
                        print("frame html err", str(e)[:90], flush=True)
            if i in (5, 12, 20):
                print(f"[{i+1}s] waiting title={title[:45]} frames={len(frames or [])}", flush=True)
        print("DONE saved=", saved, flush=True)
    finally:
        br.quit()
        kill_old_edgecore()


if __name__ == "__main__":
    main()
