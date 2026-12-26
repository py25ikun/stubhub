#!/usr/bin/env python3
"""StubHub DataDome 完整链路测试（自建 tlsfp + 补环境一致性）。

链路（严格按 HAR stubhub的js分析.har / stubhub的查询余票.har）：
  ① GET  https://www.stubhub.com/                   -> 首页 cookie(datadome=<cid>)
  ② GET  https://crowdcontrol.stubhub.com/d6631957--tags.js -> tags.js（拿到 payload 参数）
  ③ 补环境运行 tags.js 产出 jspl；POST https://crowdcontrol.stubhub.com/d6631957--js/
       body = jspl=...&eventCounters=[]&jsType=ch&cid=<cid>&ddk=AF5DB...&Referer=...
       -> 响应 {"status":200,"cookie":"datadome=<新cookie>; ..."}
  ④ 带新 cookie 访问两个目标：
       - 演出购票页 GET .../event/162772697/
       - 查询余票接口 POST .../event/162772697/?...&quantity=1&page=1

环境一致性：TLS 指纹 edge159 与 UA / Sec-CH-UA / Accept-Language / Sec-Fetch-* 全取 HAR 真机 Edge 159。
"""
import gzip
import json
import os
import re
import subprocess
import sys
import urllib.parse

sys.path.insert(0, r"D:/pythonProject/tlsfp/python")
from tlsfp import Client

HERE = os.path.dirname(os.path.abspath(__file__))
HOME = "https://www.stubhub.com/"
TAGS = "https://crowdcontrol.stubhub.com/d6631957--tags.js"
REFRESH = "https://crowdcontrol.stubhub.com/d6631957--js/"
EVENT = "https://www.stubhub.com/andy-lau-shanghai-tickets-2-14-2027/event/162772697/"
QUERY = (EVENT + "?backUrl=%2Fandy-lau-tickets%2Fperformer%2F1514923"
         "&lt=31.222&lg=121.458&quantity=1&page=1")
REFERER_QUERY = (EVENT + "?backUrl=%2Fandy-lau-tickets%2Fperformer%2F1514923"
                 "&lt=31.222&lg=121.458&quantity=1")
DDKEY = "AF5DBBCCAF4ECCFED0CBBA196347C5"

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/159.0.0.0 Safari/537.36 Edg/159.0.0.0")
SEC_CH_UA = '"Microsoft Edge";v="159", "Not/A)Brand";v="8", "Chromium";v="159"'
LANG = "zh-CN,zh;q=0.9,en;q=0.8,en-GB;q=0.7,en-US;q=0.6"

POST_BODY = json.dumps({
    "ShowAllTickets": True, "HideDuplicateTicketsV2": False, "Quantity": 1,
    "IsInitialQuantityChange": True,
    "PageVisitId": "F301D855-50A9-4CFD-91BC-CD3783CDC43D",
    "PageSize": 40, "CurrentPage": 1, "SortBy": "RECOMMENDED", "SortDirection": 1,
    "Sections": "", "Rows": "", "Seats": "", "SeatTypes": "", "TicketClasses": "",
    "ListingNotes": "", "PriceRange": "0,100", "InstantDelivery": False,
    "EstimatedFees": True, "BetterValueTickets": True, "PriceOption": "",
    "HasFlexiblePricing": False, "ExcludeSoldListings": False,
    "RemoveObstructedView": False, "PriceDropListingsOnly": False,
    "Favorites": False, "SelectedZoneFilter": False, "Method": "IndexSh",
    "CategoryId": 44041,
}, separators=(",", ":"))


def base_headers():
    return {
        "user-agent": UA,
        "accept-language": LANG,
        "sec-ch-ua": SEC_CH_UA,
        "sec-ch-ua-mobile": "?0",
        "sec-ch-ua-platform": '"Windows"',
        "cache-control": "no-cache",
        "pragma": "no-cache",
    }


def doc_headers(referer=None, site="none"):
    h = base_headers()
    h.update({
        "accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8,application/signed-exchange;v=b3;q=0.7",
        "sec-fetch-dest": "document",
        "sec-fetch-mode": "navigate",
        "sec-fetch-site": site,
        "sec-fetch-user": "?1",
        "upgrade-insecure-requests": "1",
    })
    if referer:
        h["referer"] = referer
    return h


def script_headers():
    h = base_headers()
    h.update({
        "accept": "*/*",
        "referer": HOME,
        "sec-fetch-dest": "script",
        "sec-fetch-mode": "no-cors",
        "sec-fetch-site": "same-site",
    })
    return h


def refresh_headers():
    h = base_headers()
    h.update({
        "accept": "*/*",
        "content-type": "application/x-www-form-urlencoded",
        "origin": HOME.rstrip("/"),
        "referer": HOME,
        "priority": "u=1, i",
        "sec-fetch-dest": "empty",
        "sec-fetch-mode": "cors",
        "sec-fetch-site": "same-site",
    })
    return h


def query_headers():
    h = base_headers()
    h.update({
        "accept": "*/*",
        "content-type": "application/json",
        "origin": HOME.rstrip("/"),
        "referer": REFERER_QUERY,
        "priority": "u=1, i",
        "sec-fetch-dest": "empty",
        "sec-fetch-mode": "cors",
        "sec-fetch-site": "same-origin",
    })
    return h


def body_text(resp):
    raw = resp.body if isinstance(resp.body, bytes) else str(resp.body).encode("utf-8")
    if raw[:2] == b"\x1f\x8b":
        raw = gzip.decompress(raw)
    return raw.decode("utf-8", "replace")


def get_cookie(resp):
    sc = (resp.headers or {}).get("Set-Cookie") or (resp.headers or {}).get("set-cookie") or ""
    vals = re.findall(r"datadome=([^;]+)", sc)
    return vals[-1] if vals else None


def show(tag, r):
    t = body_text(r)
    h = r.headers or {}
    dd = h.get("X-Datadome") or h.get("x-datadome") or "-"
    xdb = h.get("X-Dd-B") or h.get("x-dd-b") or "-"
    flag = "CHALLENGE" if ("captcha-delivery" in t or "Please enable JS" in t) else "OK"
    print(f"[{tag}] status={r.status} len={len(t)} x-datadome={dd} x-dd-b={xdb} -> {flag}")
    if flag == "CHALLENGE":
        m = re.search(r"var dd=(\{.*?\});", t)
        if m:
            print("   challenge dd:", m.group(1)[:260])
    return t


def solve_jspl(cid, cookie):
    inp = {
        "cid": cid,
        "ddjskey": DDKEY,
        "pageUrl": HOME,
        "cookie": f"datadome={cid}",
        "tagFile": "tags_readable.js",
    }
    inp_path = os.path.join(HERE, "_solve_in.json")
    with open(inp_path, "w", encoding="utf-8") as f:
        json.dump(inp, f)
    out = subprocess.check_output(
        ["node", os.path.join(HERE, "solve_jspl.mjs"), inp_path],
        text=True, encoding="utf-8", stderr=subprocess.DEVNULL,
    )
    line = [l for l in out.splitlines() if l.startswith("__RESULT__")][-1]
    return json.loads(line[len("__RESULT__"):])


def main():
    fp = sys.argv[1] if len(sys.argv) > 1 else "edge159"
    with Client(fingerprint=fp, timeout=30) as c:
        print(f"=== fingerprint={fp} ===")
        # ① 首页拿 cookie
        r1 = c.get(HOME, headers=doc_headers())
        t1 = show("1-home", r1)
        cid = get_cookie(r1)
        print("   home datadome cid:", (cid or "NONE")[:60], "len", len(cid or ""))
        if not cid:
            print("!! 首页无 datadome cookie"); return

        # ② tags.js（拿 payload 参数）
        r2 = c.get(TAGS, headers=script_headers())
        t2 = body_text(r2)
        print(f"[2-tags.js] status={r2.status} len={len(t2)} head={t2[:60].replace(chr(10),' ')}")

        # ③ 补环境产出 jspl + 交卷刷新 cookie
        sol = solve_jspl(cid, f"datadome={cid}")
        body = sol["body"]
        print(f"[3-solve] ok={sol['ok']} postUrl={sol['postUrl']} bodyLen={len(body)} signals={len(sol['signals'])}")
        q = urllib.parse.parse_qs(body)
        print("   body keys:", list(q.keys()), "cid match:", q.get("cid", [""])[0] == cid)
        if not body:
            print("!! 未产出 jspl"); return
        r3 = c.post(REFRESH, body=body, headers=refresh_headers())
        t3 = body_text(r3)
        print(f"[3-refresh] status={r3.status} len={len(t3)} body={t3[:300]}")
        new_cookie = None
        try:
            j = json.loads(t3)
            sc = j.get("cookie", "")
            m = re.search(r"datadome=([^;]+)", sc)
            new_cookie = m.group(1) if m else None
        except Exception:
            pass
        print("   new datadome cookie:", (new_cookie or "NONE")[:60], "changed:", new_cookie != cid)
        use_cookie = new_cookie or cid

        # ④ 带新 cookie 访问两个目标
        h4a = doc_headers(referer=HOME, site="same-origin")
        h4a["cookie"] = f"datadome={use_cookie}"
        r4a = c.get(EVENT, headers=h4a)
        show("4a-event-page", r4a)

        h4b = query_headers()
        h4b["cookie"] = f"datadome={use_cookie}"
        r4b = c.post(QUERY, body=POST_BODY, headers=h4b)
        show("4b-tickets-query", r4b)


if __name__ == "__main__":
    main()
