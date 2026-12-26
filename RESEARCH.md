# 测试依据与结论

本文记录 StubHub / DataDome 滑块验证的完整逆向与对照实验过程。所有实验均在**全新空环境**（`fresh_env()`：杀旧进程 + 删复用 profile + 随机空目录，零反检测注入、零 cookie 注入）下进行，出口统一走本地代理。

---

## 1. 问题起点与假设收敛

现象：**真人手动滑动可过盾，程序拖动始终不过**。

逐项排除的实验：

| 排查方向 | 实验 | 结论 |
|---|---|---|
| cookie 注入 / 历史 profile | 核对 `user_data_path=None` 与 DP 固定 `--user-data-dir=...\userData\9222` | 发现根因：DP 复用固定 profile 带出上次过盾 `datadome` cookie（Cookies 49KB），导致「秒过不弹滑块」；`fresh_env()` 修复 |
| 拖动坐标 | `diag_cdp_aligned.py` 标定 CDP 坐标 ↔ iframe client | 1:1 对齐，无偏移；`slider.x 366.4→588.4`、`mask=226` 精确压到 target |
| 轨迹形态 / 时长 | 录制真人轨迹 `(402,422)→(626,431)`、68 按住点、1015ms、末尾 275ms 微调停顿，程序按原始 ts 回放 | 轨迹与坐标完全一致，手柄仍到位 |
| 输入管线 | CDP 逐点贝塞尔 / Win32 `SendInput` / DP 自带 `actions` 三种 | 三种都精确到位，仅 `SendInput`（物理鼠标）过盾 |
| UA 自洽 | 去掉强行设置的 `Chrome/159`，改用 EdgeCore159 真实 UA（含 `Edg/159.0.0.0`） | 非卡点 |

收敛结果：**坐标、轨迹、事件可信度、环境自洽全部排除，差异锁定在输入事件本身的物理属性**。

---

## 2. 决定性信号定位：`PointerEvent.pressure`

### 2.1 事件字段逐字段对照（`diag_signal_diff.py`）

同一会话、同一真人轨迹、坐标与时长全部一致，各抓 205 个事件：

| 字段 | CDP 组 | 物理鼠标组 | 是否区分 |
|---|---|---|---|
| `isTrusted` | 全 `true` | 全 `true` | ❌ 一致 |
| `coalesced` | 恒 `1` | 恒 `1` | ❌ 一致 |
| `pageEqScreen` | 全 `false` | 全 `false` | ❌ 一致 |
| `focus` / `pointerType` / `buttons` | `true / mouse / 1` | `true / mouse / 1` | ❌ 一致 |
| **`pointerdown.pressure`** | **`0`** | **`0.5`** | ✅ **唯一决定性差异** |
| `mask` / `slider.x` | `226 / 366.4→588.4` | `226 / 366.4→588.4` | ❌ 一致 |
| 最终结果 | ❌ NOT CLEARED（iframe 销毁重弹） | ✅ 3s CLEARED | — |

### 2.2 源码依据（外链脚本逆向）

下载滑块加载的外链 `ct.captcha-delivery.com/06e01ba597f87664.js`（619KB），关键采样点：

```js
// @198568 —— 监听首次 pointerdown
"mouse" === A.pointerType && A.buttons > 0 &&
  (g("623FWm", A.pressure), document.removeEventListener("pointerdown", B, !0))
```

- 上报 key `623FWm = A.pressure`，只在**按下的那一瞬间**采样一次。
- W3C Pointer Events 规范：鼠标不支持压感，处于按下状态（`buttons>0`）时 `pressure` 必须为 `0.5`，否则 `0`。这是规范强制的约定值，因此是 100% 稳定的二值特征。
- Chromium 把 CDP `Input.dispatchMouseEvent.force`（0~1，本为压感设备设计）直接映射为 `WebMouseEvent.force` → `PointerEvent.pressure`。
  - 真实鼠标：OS 上报 `force=0.5` → `pressure=0.5`
  - 默认 CDP / DP `actions`：不传 `force` → `0` → `pressure=0`
  - CDP 补 `force=0.5`：协议层复刻出与真鼠标同值的 `pressure=0.5`，`isTrusted` 仍为 `true`，事件层面完全同构

这也解释了「把鼠标移到滑块不按下、跟随轨迹移动也失败」：`pressure` 只在 `pointerdown` 采样；不按下不产生采样，而一旦由 CDP/DP 发出按下动作，`pressure=0` 即暴露。

### 2.3 A/B 因果验证（`replay_cdp_force.py`）

| `force` | `pointerdown.pressure` | `mask` | 结果 |
|---|---|---|---|
| `0.5` | `0.5` | 226 | ✅ 1/1 + 3/3 全部 CLEARED（+1~2s） |
| `0` | `0` | 226 | ❌ NOT CLEARED |

其余字段两组完全一致，因果关系坐实：**不调用真实鼠标也能过盾**，只需在 `mousePressed` 补 `force=0.5`。

---

## 3. 挑战 JS 采集的信号全清单

全量扫描 `_dd_c.js` 调用的浏览器接口，实际采集面很窄：

| 类别 | 接口 / 字段 |
|---|---|
| navigator | `userAgent`(5)、`userAgentData`(2)、`onLine`(2)、`hardwareConcurrency`(1)、`platform`(1)、`languages`(1) |
| Canvas 2D | `toDataURL`、`getImageData`(3) |
| WebGL | `getContext`、`getExtension(WEBGL_debug_renderer_info)`、`getParameter`(2) |
| document / 性能 | `hasFocus`(2)、`referrer`、`createEvent`/`dispatchEvent`、`performance.now`(2)、`requestAnimationFrame`(2) |
| 输入事件 | `isTrusted`(3)、`getCoalescedEvents`(2)、`timeStamp`(3)、`pressure` |

**经典 headless / 自动化检测点全部 0 命中**：`webdriver`、`screen.*`、`outerWidth/Height`、`devicePixelRatio`、`Notification`、`permissions`、`chrome.runtime`、`userAgentData.getHighEntropyValues`、`AudioContext`、`callPhantom`、`__nightmare`、`domAutomation`。

上报信号（约 100 个 key）分三类：

1. **环境指纹 `user_env`**（生成函数 `@170635`）：`{ua, hc=hardwareConcurrency, pf=platform, mob=userAgentData.mobile, lgs=languages, onL=onLine, glvd/glrd=WebGL vendor/renderer}` + 两段 Canvas 2D SHA-256 哈希 XOR。不含 screen/dpr。
2. **输入物理属性**：`623FWm = A.pressure`（`@198598`）。
3. **行为分析 `mma`**（`g.exports.mma` `@553762`，只统计 `isTrusted` 事件）：直线度 `CVBBE2`、速度/分段/面积、`7b51GK=_untrustedEventsCount`、`G2eOvn=_coalescedEventsCount`、`4F6gjF=coalesced/coords`、`BbiwNt=_computeHash(initialCoordsList)`、`WPkQeF=document.hasFocus`；滑块控制器另有 `pageY==screenY && pageX==screenX` 计数。

---

## 4. 无头（headless）模式专项测试

### 4.1 逐级对照（`replay_cdp_force.py` 的开关）

| 配置 | iframe 状态 | pressure | mask | 结果 |
|---|---|---|---|---|
| 裸无头（零注入） | `hard_block`「你被封锁了。」 | — | — | ❌ 连滑块都不下发 |
| 无头 + 修正 UA（去 HeadlessChrome） | 滑块出现 | 0.5 | 0（坐标偏） | ❌ |
| + 坐标对齐（align） | 滑块 | 0.5 | 226 | ❌ |
| + 窗口/dpr 对齐 headful | 滑块 | 0.5 | 226 | ❌ |
| + 全量指纹对齐（CDP `Emulation.setDeviceMetricsOverride`） | 滑块 | 0.5 | 226 | ❌ |
| **headful（同 force=0.5）** | 滑块 | 0.5 | 226 | ✅ 4/4 CLEARED |
| **headful 离屏 `--window-position=-3000,-3000`** | 滑块 | 0.5 | 226 | ✅ 1s CLEARED |

### 4.2 全量指纹对比（`_diag_fp_full.py` 等）

30+ 字段中仅 4 项不同：

| 字段 | headful | 裸无头 |
|---|---|---|
| UA | `Chrome/159...Edg/159` | 多 `HeadlessChrome/159` |
| screen | `1536×864` (avail `1536×816`) | `800×600` |
| outer / inner | `1051×797` / `1028×706` | `780×580` / `754×487` |
| dpr | `1.25` | `1` |

其余全一致：`webdriver=false`、GPU `ANGLE (Intel ... D3D11)`、plugins=5、mime=2、hardwareConcurrency=16、`chromeRuntime=false`、`hasFocus=true`、`visibility=visible`、notif=denied、languages、platform、UA-CH brands/mobile/platform。

### 4.3 补齐后的发现

- 用 `Emulation.setDeviceMetricsOverride(width=1028, height=706, deviceScaleFactor=1.25, screenWidth=1536, screenHeight=864)` + `--window-size=1051,797` + 修正 UA，把这 4 项完全对齐（顺带修掉 `--window-size=1536,864` 把 screen 压成 `512×384`、窗口比屏幕大 3 倍的新破绽）。
- 进一步验证：UA-CH 一致、Canvas 2D 全字节 FNV 哈希一致（`h1=89f475d7`、`h2=43060523`）、WebGL 一致；本地 HTTP server 抓 document 导航头，headful 与修正 UA 的 headless **逐字节一致**（`sec-ch-ua="Microsoft Edge";v="159"`、`Sec-Fetch-*` 全同）。
- 但 iframe 的 `user_env` 两边仍不同，且 `force=0.5` + 坐标对齐下仍 `NOT CLEARED`。

### 4.4 结论

- **识别无头的开关不是 JS 接口**，而是服务端第一跳读 HTTP `User-Agent` 中的 `HeadlessChrome` → 直接 `hard_block`；去掉即不再硬封、下发滑块。
- 修正 UA 并把所有 JS 可采指纹、HTTP 头、输入压力全部对齐后，headful 过、headless 仍不过 → 剩余判定在**后端设备情报 / 行为评分模型**（headless 底层运行特征），不在任何前端可调用接口里，因此「找某个检测接口补上」这条路不成立。
- **想要「后台无界面」的正确形态**：有头环境 + 窗口移出屏幕（`--window-position=-3000,-3000`），视觉不可见但保留完整 headful 环境，可稳定过盾。

---

## 5. 隐藏坑记录：物理鼠标两点标定

`slider_sysmouse_drag.py` / `replay_sysmouse_track.py` 中，`ClientToScreen(hwnd)` 返回窗口**客户区**原点 `(22,13)`，但 Edge 自绘标签栏/地址栏位于客户区内、占约 100 物理 px（80 CSS px × dpr 1.25），网页视口实际起点在 `(27,113)`。

诊断证据（`_diag_focus.py`）：焦点正确、光标屏幕落点精确 `(519,532)`，但 iframe 收到的 `mousedown` 为 `(393,335)`，y 比目标 `(397.9,414.96)` 少了约 80 CSS px —— 物理鼠标一直点在手柄上方，根本没抓到（`mask.w=0`）。

解决：用纯只读 `mousemove` 做**两点标定**反推 `screen = (27 + css*1.25, 113 + css*1.25)`，不写死工具栏高度、不依赖 dpr 假设。纯 CDP 方案因坐标与 iframe client 1:1，无需此步骤。

---

## 6. 端到端验收

过盾产出的通行 cookie 经纯协议复用（`tlsfp` `edge159`，与浏览器同一出口 7897）打演出页：

```
200 / 414789 B / X-Dd-B 空 / 526 条 listingId
```

证明该 cookie 为服务端真实签发的通行凭据，非前端假阳性；且整套流程可稳定复现（CDP `force=0.5` 连跑 4/4、物理鼠标版连续成功）。

---

## 7. 总收口

| 维度 | 结论 |
|---|---|
| 识别无头 | 服务端第一跳读 `User-Agent` 的 `HeadlessChrome`，非 JS 接口 |
| 过盾硬条件 1（输入层） | `pointerdown.pressure=0.5`，CDP 补 `force=0.5` 即可，无需真实鼠标 |
| 过盾硬条件 2（行为层） | 真人滑动轨迹（时长、变速、停顿、微调），程序 1s 直线拖不过 |
| 环境要求 | 有头（headful）或离屏有头；严格 `--headless` 后端拒绝，不建议继续投入 |
| 空环境 | 必须 `fresh_env()` 删除 DP 固定复用 profile，否则带旧 cookie 不复现挑战 |
