# StubHub DataDome 滑块过盾研究

针对 StubHub 演出页前置于 **DataDome** 的滑块人机验证，通过浏览器协议层输入与真人行为轨迹复现，实现稳定过盾并产出可直接复用的通行 `datadome` cookie。

本仓库记录了从「真人手动能过、程序拖动不过」到定位**决定性检测信号**的完整排查链，核心结论只有一句话：

> **DataDome 靠首次 `pointerdown` 的 `PointerEvent.pressure` 区分真鼠标与自动化输入；CDP `Input.dispatchMouseEvent` 补上 `force=0.5` 即可让纯协议输入与真实鼠标在该字段完全同构，无需调用 OS 物理鼠标。**

完整的测试依据、对照实验与逆向分析见 [RESEARCH.md](RESEARCH.md)。

---

## 环境要求

| 项 | 说明 |
|---|---|
| OS | Windows（物理鼠标方案依赖 Win32 `SendInput`；纯 CDP 方案无此限制） |
| Python | 3.10+ |
| 浏览器 | Microsoft EdgeCore 159（脚本自动探测 `C:\Program Files (x86)\Microsoft\EdgeCore\159.*\msedge.exe`） |
| 代理 | 出口代理，默认 `http://127.0.0.1:7897`（可通过环境变量 `FARM_PROXY` 覆盖）。**cookie 绑定出口 IP，浏览器与纯协议复用必须走同一出口** |
| 依赖 | `DrissionPage`、`curl_cffi`、`tlsfp`（纯协议验收用，位于 `../tlsfp/python`） |

```bash
pip install DrissionPage curl_cffi
```

> 关于「空环境」：DrissionPage 即使 `user_data_path=None` 也会固定复用 `%LOCALAPPDATA%\Temp\DrissionPage\userData\<port>`，带出上次过盾的 cookie 导致「秒过不弹滑块」。本仓库所有脚本启动前均执行 `fresh_env()`：**杀旧 EdgeCore 进程 + 删除复用 profile + 指定全新随机空目录**，退出时清除，保证每次都是真正无历史的环境。

---

## 快速开始

### 方案 A（推荐）：纯 CDP + `force=0.5`，不调用真实鼠标

```bash
# force / 轮数 / headless / fixua / align / match_win / match_fp / offscreen
python replay_cdp_force.py 0.5 1
```

默认参数：`force=0.5`、跑 1 轮、**headful（有头）**、全新空环境、零反检测注入（仅只读鼠标监听）。
按录制好的真人轨迹 `_manual_track.json` 回放，约 1~3 秒过盾，通行 cookie 落盘 `_e2e_cookie.json`。

关键代码就一行——`mousePressed` 补 `force`：

```python
page.run_cdp("Input.dispatchMouseEvent", type="mousePressed",
             x=cx, y=cy, button="left", buttons=1, clickCount=1,
             pointerType="mouse", force=0.5)   # ← 补上 force，pointerdown.pressure=0.5
```

A/B 对照（同脚本、同轨迹、同坐标，`slider.x 366.4→588.4` / `mask=226` 全一致）：

| `force` | `pointerdown.pressure` | 结果 |
|---|---|---|
| `0.5` | `0.5` | ✅ CLEARED（1~3s，连跑 4/4） |
| `0` | `0` | ❌ NOT CLEARED，iframe 销毁重弹 |

### 方案 B：自制真人轨迹

若想用自己的轨迹替换示例：

```bash
python record_manual_track.py
```

全新空环境打开页面，在弹窗中手动滑动滑块。脚本通过只读 `addEventListener` 逐帧记录鼠标坐标与原始时序，过盾后自动保存 `_manual_track.json`，再用方案 A 回放。

### 方案 C：Win32 物理鼠标（对照/备选）

```bash
python replay_sysmouse_track.py 2
```

用 `SendInput` 驱动 OS 物理鼠标按真人轨迹拖动，需**两点标定**物理屏幕坐标 ↔ iframe client 坐标（Edge 自绘工具栏占客户区约 100 物理 px，`ClientToScreen` 直接换算会点在手柄上方而抓不到）。纯 CDP 方案无需标定，因此优先用方案 A。

---

## 文件说明

| 文件 | 作用 |
|---|---|
| `replay_cdp_force.py` | **主推**：全新空环境 + 纯 CDP `force=0.5` + 真人轨迹回放，含 headless/fixua/align/win/fp/offscreen 对照开关 |
| `record_manual_track.py` | 只读监听录制真人手动滑动轨迹（跨域 OOPIF iframe 内 `f.run_js` 挂载） |
| `replay_sysmouse_track.py` | Win32 `SendInput` 物理鼠标 + 真人轨迹 + 两点标定回放 |
| `replay_manual_track.py` | 纯 CDP 回放（未补 `force`，失败对照） |
| `_manual_track.json` | 录制的真人轨迹样本（373 事件，有效拖动段 68 点 / 1015ms / dx=224px，纯坐标时序，无 cookie） |
| `slider_drag_dp.py` | 公共库：`EDGE159`/`PROXY`/`EVENT`、`find_slider`、`cdp_mouse`、`SLIDER_JS` |
| `slider_sysmouse_drag.py` | 公共库：Win32 `SendInput`、窗口句柄/前景/视口原点标定 |
| `pure403_to_slide.py` | 公共库：`dump_frames`、`FRAME_GEO_JS`、`make_browser` |
| `save_captcha_html.py` | 公共库：`kill_old_edgecore` 等 |
| `test_datadome_chain.py` | 纯协议验收辅助（文档头构造） |
| `diag_*.py` | 检测点定位实验：`diag_input_detection` / `diag_cdp_aligned` / `diag_signal_diff` |

---

## 核心结论速览

1. **决定性检测点**：`PointerEvent.pressure`。DataDome 外链脚本 `ct.captcha-delivery.com/06e01ba597f87664.js` `@198568` 监听首次 `pointerdown`，在 `pointerType==='mouse' && buttons>0` 时采样 `A.pressure` 上报（key `623FWm`）。W3C 规范规定真实鼠标按下恒为 `0.5`；CDP `Input.dispatchMouseEvent` 无 `pressure` 参数，Chromium 恒填 `0`。DP 自带 `page.actions` 底层同为 CDP 且不传 `force`，所以必然暴露。
2. **其余信号非区分点**：`isTrusted`、`coalesced`、`pageEqScreen` 在 CDP 与物理鼠标两组中完全一致（均 `True / 1 / False`）；`mma` 行为分析器采集的直线度、速度、分段、面积、`_untrustedEventsCount`、`_coalescedEventsCount`、`hasFocus` 等也一致，但真人轨迹本身是过盾的必要行为条件。
3. **识别无头不靠 JS**：`_dd_c.js` 中 `webdriver` / `screen.*` / `outerWidth` / `devicePixelRatio` / `Notification` 等经典检测点全为 0 命中。裸无头被 `hard_block`（「你被封锁了。」）的直接原因是**第一跳 HTTP `User-Agent` 含 `HeadlessChrome`**，服务端在挑战下发前读取即拦截。补 UA 后下发滑块，但严格 `--headless` 即使把 UA/screen/dpr/Canvas/WebGL/HTTP 头全部对齐仍不过（后端综合评分）。**「后台无界面」的正确形态是有头 + `--window-position=-3000,-3000` 离屏**，可稳定过盾。
4. **过盾 cookie 可纯协议复用**：`tlsfp edge159` 打演出页 `200 / ~415KB / X-Dd-B 空 / ~526 条 listingId`。

详细实验数据、信号对照表与源码位置见 [RESEARCH.md](RESEARCH.md)。

---

## 免责声明

本项目为针对特定验证机制的技术研究与协议复现记录，仅用于安全研究与自动化测试环境。使用者应自行确保对目标系统的访问符合适用法律法规与服务条款，责任由使用者自行承担。
