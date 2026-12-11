<div align="center">

<img src="assets/cover.jpg" alt="多站点自动签到 —— 一次装好，每天自动完成所有站点" width="100%">

# 🚀 agentrouter-auto-signin

**一次装好，每天自动完成多个 AI 平台的签到，并把余额查回给你**

[![License: MIT](https://img.shields.io/badge/License-MIT-8B5CF6?style=flat&logo=opensourceinitiative&logoColor=white)](LICENSE)
[![Platform](https://img.shields.io/badge/Platform-Win%20%7C%20macOS%20%7C%20Linux-F43F5E?style=flat&logo=windows&logoColor=white)]()
[![Python](https://img.shields.io/badge/Python-3.8%2B-3776AB?style=flat&logo=python&logoColor=white)]()
[![Stars](https://img.shields.io/github/stars/88lin/agentrouter-auto-signin?style=flat&logo=github&logoColor=white&color=F59E0B)](https://github.com/88lin/agentrouter-auto-signin/stargazers)

</div>

各个平台每天签到能领额度，但得你自己记着去点一下——忘一天，就少一天。

**这个仓库替你记，而且只用一个定时任务管所有站点。** 一份配置、一个入口、一条安装命令；
每个站点各自用独立进程运行，一个站点出问题不影响其他站点。

- 单文件 Python，只依赖 `requests`，读得完也改得动
- 账号只写在本机 `config.json`，仓库里没有任何凭据
- 日志里账号只留前 4 位（`alic*****`），错误信息里的密码会被替换成 `***`
- 各站点当天签成过就直接跳过，连站点都不碰；没签成才重试
- 一次性故障（被风控拦、站点 5xx）自动重试一次，不为一次抽风白丢一天

---

## 💖 赞助商

<table>
<tr>
<td width="180" align="center" valign="middle">
  <a href="https://www.sheapi.top/sign-up?aff=MvcR"><img src="https://raw.githubusercontent.com/88lin/picx-images-hosting/master/ScreenShot_2026-08-06_174058_726.webp" alt="SheApi" width="150"></a>
</td>
<td valign="middle"><b><a href="https://www.sheapi.top/sign-up?aff=MvcR">SheApi</a></b>&nbsp;是一家可靠高效的 API 中转服务提供商，主要提供 claude-opus-5.5、GPT-6.2 Astra、gpt-6.2-sol、deepseek-v4.1-flash、gpt-image-2.6 等主流模型的高稳定中转能力，Codex 倍率补贴低至 0.06，gpt-image-2.6生图每张0.04。受邀注册送$1 体验金，每日签到还可领取专属免费额度。</td>
</tr>
<tr>
<td width="180" align="center" valign="middle">
  <a href="https://agentrouter.org/register?aff=G5Sl"><img src="https://raw.githubusercontent.com/88lin/picx-images-hosting/master/90C5FAD072EA247822CB88BB32512A41.webp" alt="Agent Router" width="150"></a>
</td>
<td valign="middle"><b><a href="https://agentrouter.org/register?aff=G5Sl">Agent Router</a></b>&nbsp;是免费公益大模型API平台，支持gemini-4-carbon、gemini-4-neon、GPT-6.2 Sol、deepseek-v4.1-flash等主流模型，国内直连。注册送＄175（每日签到得＄25，被邀得＄50），支持GitHub/LinuxDo登录。</td>
</tr>
<tr>
<td width="180" align="center" valign="middle">
  <a href="https://anyrouter.top/register?aff=woX5"><img src="https://raw.githubusercontent.com/88lin/picx-images-hosting/master/%E5%BE%AE%E4%BF%A1%E5%9B%BE%E7%89%87_20260907170036_114_2.webp" alt="Any Router" width="150"></a>
</td>
<td valign="middle"><b><a href="https://anyrouter.top/register?aff=woX5">Any Router</a></b>&nbsp;是免费公益大模型API平台，可用gemini-4-carbon、gemini-4-neon、gpt-6.1-sol等顶级模型。被邀得＄50，每日签到随机额度。</td>
</tr>
<tr>
<td width="180" align="center" valign="middle">
  <a href="https://www.workbuddy.cn/events/invite?inviteCode=zfq2zjs0sxqt"><img src="https://raw.githubusercontent.com/88lin/picx-images-hosting/master/workbuddy-logo.png" alt="WorkBuddy" width="150"></a>
</td>
<td valign="middle"><b><a href="https://www.workbuddy.cn/events/invite?inviteCode=zfq2zjs0sxqt">WorkBuddy</a></b>&nbsp;是腾讯出品的全能 AI 工作台，是中国最受欢迎的效率 AI 智能体服务，说出要求、开始执行任务、交付完整成果。其中Hy4 flash模型限时免费使用，注册即可获取2000积分，每月再赠送500积分，可用MiniMax-M4、Kimi-K3.1Pro、GLM-5.4、Deepseek-V4.1-Flash等模型。</td>
</tr>
</table>

---

## 支持的站点

| 站点 | 签到方式 | 鉴权方式 | 状态 |
|---|---|---|:--:|
| [AgentRouter](https://agentrouter.org/register?aff=ugVO) | **登录动作本身即签到** | 邮箱 + 密码 | ✅ |
| [Any Router](https://anyrouter.top/register?aff=woX5) | 独立接口 `POST /api/user/checkin` | 个人访问令牌（优先）或邮箱 + 密码 | ✅ |

加一个新站点只需两步：把它的脚本放进仓库根目录、在 `checkin.py` 的 `SITES` 里注册一行。
不需要新建仓库，也不需要多装一个定时任务。

> **为什么合在一个仓库里**：如果每个站点单独一个项目，你有 N 个站点就要拉 N 次代码、
> 写 N 份配置、挂 N 个定时任务、分别排查 N 份日志——站点越多越麻烦。这里的取舍是
> **一套基础设施 + 多个站点适配器**，扩展成本是「加一个文件 + 一行注册」。

## 目录结构

```text
agentrouter-auto-signin/
├── checkin.py                  # 统一入口：读配置，依次跑所有启用的站点
├── signin.py                   # 站点适配器：AgentRouter
├── anyrouter_signin.py         # 站点适配器：Any Router
├── config.json                 # 你的账号（git 忽略，不入库）
├── config.example.json         # 配置模板
├── install-windows.ps1         # Windows 一键安装（只注册一个任务）
├── logs/                       # 运行产物（git 忽略）
│   ├── checkin.log             # 汇总：每行一条 JSON
│   ├── agentrouter.log/.state  # AgentRouter 明细 + 「今天已了结」状态
│   └── anyrouter.log/.state    # Any Router 明细 + 状态
└── requirements.txt
```

---

## 📋 前置条件

### AgentRouter

- 已注册 [AgentRouter](https://agentrouter.org/register?aff=ugVO)
- ✅ **账号已绑定邮箱，并用「邮箱 + 密码」登录过一次**（必须）

绑定邮箱的步骤：

1. 在站点**绑定邮箱**
2. **退出登录**
3. 点「**忘记密码**」重新设置一次密码
4. 之后用**邮箱 + 密码**登录

> [!IMPORTANT]
> 站点支持 GitHub / LinuxDo 登录，但脚本走的是**邮箱 + 密码**。没做上面这四步，
> 登录会一直失败（报 `AUTH_ERROR`）。

### Any Router

| 事实 | 影响 |
|---|---|
| 站点开着**阿里云 WAF**，所有路径（含 `/api/status`）先返回 `acw_sc__v2` 挑战页 | 脚本内置解题逻辑自动过墙；过不了说明出口 IP 被拦 |
| 签到开关 `checkin_enabled=true`，人机验证 `turnstile_check=false` | 纯脚本可行，不需要模拟浏览器 |
| **密码注册已关闭**，但密码登录开着 | 用 GitHub / LinuxDo 注册的账号**默认没有密码** |

所以 Any Router 优先用**个人访问令牌（PAT）**：在面板 `/api/user/token` 生成一个长期令牌，
不需要密码、不触发二次验证、不受「密码注册关闭」影响。

---

## 🚀 快速开始

```bash
python -m pip install requests
cp config.example.json config.json      # Windows: Copy-Item config.example.json config.json
# 编辑 config.json，按站点填写账号
python checkin.py diagnose              # 先确认各站点可达（不碰账号）
python checkin.py auto                  # 正式签到，两站一起跑
```

看到 `"result": "OK"`、`report` 里报出余额，就通了。接着挂[定时任务](#-挂上定时任务windows)。

### 配置（`config.json`）

```json
{
  "sites": [
    {
      "type": "agentrouter",
      "enabled": true,
      "accounts": [
        { "username": "you@example.com", "password": "your-password" }
      ]
    },
    {
      "type": "anyrouter",
      "enabled": true,
      "base_url": "https://anyrouter.top",
      "accounts": [
        { "name": "主号", "token": "nap_xxxxxxxx" }
      ]
    }
  ]
}
```

| 字段 | 说明 |
|---|---|
| `type` | 站点标识，必须是 `checkin.py` 里已注册的（`agentrouter` / `anyrouter`） |
| `enabled` | `false` 表示本次不跑该站点，配置留着 |
| `base_url` | 可选，覆盖站点默认域名 |
| `accounts` | 账号数组，字段见下 |

各站点账号字段：

| 站点 | 必填 | 可选 |
|---|---|---|
| `agentrouter` | `username`（邮箱）、`password` | — |
| `anyrouter` | `token` 或 `username`+`password` | `name`（日志里的可读标签） |

> 兼容旧配置：若 `config.json` 顶层只有 `accounts`，会被当成只有 AgentRouter 的旧结构。

环境变量：`CHECKIN_CONFIG` 可指定配置文件路径；各站点脚本还支持
`AGENTROUTER_ACCOUNTS_JSON` / `ANYROUTER_ACCOUNTS_JSON` 等（由统一入口自动注入，一般不用手写）。

---

## 🛠️ 命令

```bash
python checkin.py            # 等同 auto
python checkin.py auto       # 跑所有启用站点，结果打到 stdout（手动用）
python checkin.py silent     # 给定时任务用：各站当天已了结就跳过，汇总写入 logs/checkin.log
python checkin.py diagnose   # 只探各站点可达性，不碰账号
python checkin.py auto --site anyrouter    # 只跑某一个站点
```

**想单独调试某个站点**，直接跑它的适配器也可以（账号需在该站点的环境变量或旧结构配置里）：

```bash
python signin.py auto            # AgentRouter
python anyrouter_signin.py auto  # Any Router
```

`auto` 不看也不写状态（你手动敲了就是要它跑）；`silent` 会读写 `logs/<站点>.state`，
当天已了结就跳过，连站点都不碰。

## 📊 输出

汇总写在 `logs/checkin.log`，每行一条 JSON：

```json
{"time":"2026-12-11 08:11:04","result":"OK",
 "report":"2 个站点全部完成，本次获得 $25.00，总余额 $23,015.50",
 "total_balance_usd":23015.5,"total_awarded_usd":25.0,
 "sites":[{"type":"agentrouter","status":"ok","result":"OK","balance_usd":19568.2},
          {"type":"anyrouter","status":"ok","result":"OK","balance_usd":3447.3}]}
```

站点级 `status`：`ok`（已执行）、`skipped`（今日已了结，未联网）、`partial`（站内多账号部分成功）、`failed`。

| 汇总 `result` | 含义 | 退出码 |
|---|---|:--:|
| `OK` | 全部完成（含「今日已了结」的跳过） | 0 |
| `PARTIAL` | 部分站点失败 | 1 |
| `FAIL` | 全部站点失败 | 2 |
| `CONFIG_ERROR` | 配置有问题 | 2 |

单个站点内部的细分结果码（`AUTH_ERROR`、`NO_EXIT`、`NETWORK`、`TIMEOUT` 等）
见各站点章节；它们会原样出现在该站点的 `result` 字段里。

---

## ⏰ 挂上定时任务（Windows）

```powershell
powershell -ExecutionPolicy Bypass -File .\install-windows.ps1
```

只注册 **一个** 任务：

| 任务 | 频率 | 干什么 |
|---|---|---|
| `AutoCheckin` | 每 30 分钟 | 依次跑所有启用站点；当天已了结的站点直接跳过，不联网 |

```powershell
Get-Content logs\checkin.log -Tail 3        # 汇总
Get-Content logs\anyrouter.log -Tail 3      # 分站明细
Get-ScheduledTaskInfo -TaskName "AutoCheckin"
Unregister-ScheduledTask -TaskName "AutoCheckin" -Confirm:$false
```

- 起点时间默认随机挑一分钟（`00:xx`），不同用户天然错开；想自己定：`-StartTime 00:17`
- 开了 `StartWhenAvailable`：关机错过会在下次开机登录后补跑
- 升级自动清理：早期版本的 `AgentRouterAutoSignin` / `AnyRouterAutoSignin` 会被本脚本删掉，
  避免同一天被签两遍

macOS：参照 `checkin.plist.example` 配 launchd（模板里已指向 `checkin.py silent`）。
Linux cron：

```cron
@reboot      sleep 60 && cd /path/to/agentrouter-auto-signin && /usr/bin/python3 checkin.py silent
13,43 * * * * cd /path/to/agentrouter-auto-signin && /usr/bin/python3 checkin.py silent
```

时区不用配：各站点「今天」的边界不同（AgentRouter 按北京时间，Any Router 按 UTC），
由各自脚本按站点规则处理。

---

## 🔍 站点细节

### AgentRouter

| 步骤 | 接口 | 作用 |
|:---:|---|---|
| 1️⃣ | `GET /api/status` | 确认站点可达，读出余额换算单位 `quota_per_unit` |
| 2️⃣ | `POST /api/user/login` | 每个账号独立会话登录，**登录成功即完成签到** |
| 3️⃣ | `GET /api/user/self` | 带 `New-API-User` 头读 `quota`，折算美元 |

站点域名：默认 `https://ps.air-outer.com`（新域名，国内较稳），也可用 `https://agentrouter.org`；
改配置里的 `base_url` 或设 `AGENTROUTER_BASE_URL` 即可切换。

几个接口细节：

1. **登录失败也返回 HTTP 200**，必须看响应体的 `success` 字段——按状态码判断会误判。
2. `quota_per_unit` 从接口读，不写死；站点改比例时余额不会算错。
3. 密码错误和账号被封禁返回**同一句话**，站点不区分。
4. 登录响应里的 `quota` 恒为 `0`、`checked_in` 恒为 `true`，都不能用来判断；真实余额只在 `/api/user/self`。
5. **只有瞬时故障会重试**（WAF 拦截、5xx、响应不是 JSON），最多一次、间隔 3 秒；密码错误不重试。
6. 多账号之间隔 2 秒再登录下一个，避免被风控当成异常流量。

结果码：`OK` / `PARTIAL` / `AUTH_ERROR` / `NO_EXIT` / `NETWORK` / `TIMEOUT` / `CONFIG_ERROR` / `ERROR`。

### Any Router

签到入口在「个人资料」页，对应接口 `POST /api/user/checkin`——与 AgentRouter 不同，
这里签到是**独立接口**，不是登录的副作用。

| 步骤 | 接口 | 作用 |
|:---:|---|---|
| 0️⃣ | 任意路径 | 先过阿里云 WAF：算出 `acw_sc__v2` cookie 才能拿到真实响应 |
| 1️⃣ | `GET /api/status` | 读 `checkin_enabled`、`turnstile_check`、`quota_per_unit` |
| 2️⃣ | `POST /api/user/login` 或 Bearer 令牌 | 取 `access_token`，或直接用 PAT |
| 3️⃣ | `GET /api/user/checkin?month=YYYY-MM` | 读 `data.stats.checked_in_today` |
| 4️⃣ | `POST /api/user/checkin` | 无请求体；成功返回 `data.quota_awarded` + `checkin_date` |
| 5️⃣ | `GET /api/user/self` | 读 `quota`，除以 `quota_per_unit` 得美元 |

三个必须知道的行为：

1. **签到日按站点 UTC 计算**，不是北京时间。北京的日切比站点早 8 小时，所以每天的实际
   签到发生在**北京时间 08:00 之后**的第一次运行。若按北京日期判日，会把 00:00–08:00 的
   「站点仍算前一天、且前一天已签」误判成「新的一天已完成」，导致当天漏签——脚本已按
   UTC 判日修正。
2. **幂等**：同日重复调用返回 `success=false` + `Already checked in today`，脚本按「今日已签到」
   处理，不报失败。站点对 `(user_id, checkin_date)` 有唯一约束。
3. **WAF cookie 有时效**：批次中途失效会重新解一次再重放，但同一请求最多重解 2 次，
   防止在「解开了又被挑战」的循环里空转到超时。

结果码：`OK` / `PARTIAL` / `AUTH_ERROR` / `VERIFY_REQUIRED`（登录触发二次验证）/
`CHECKIN_DISABLED` / `NO_EXIT`（WAF 未过）/ `NETWORK` / `TIMEOUT` / `CONFIG_ERROR` / `ERROR`。

---

## 🧪 排错

先跑 `python checkin.py diagnose`：它只探站点、不碰账号，直接告诉你是可达、被 WAF 拦，还是网络不通。

| 现象 | 处理 |
|---|---|
| `AUTH_ERROR`（AgentRouter） | 确认填的是**邮箱**，且已按「前置条件」绑定邮箱并重置过密码。改好后手动跑一次 `auto` 或删掉 `logs/agentrouter.state`，否则当天会被记成「到此为止」 |
| `AUTH_ERROR`（Any Router） | 令牌失效就重新生成 PAT；用密码则确认账号设过密码 |
| `VERIFY_REQUIRED` | 登录触发邮箱验证码 / 2FA，脚本无法自动完成；改用 PAT |
| `NO_EXIT` | 出口 IP 被风控拦（WAF 挑战页或 403），站点本身是通的。**换网络环境**再试，别查断网 |
| `NETWORK` | 真连不上：断网、DNS、本地防火墙。AgentRouter 可换另一个官方域名 |
| `TIMEOUT` | 网络严重超时，已成功的部分照常记录，剩余等下次任务重试 |
| `CONFIG_ERROR` | 没建 `config.json`、站点未注册、账号为空等，报错信息会写明是哪一项 |
| 某个站点失败、其他正常 | 汇总 `result=PARTIAL`，退出码 1；失败原因在该站点的 `detail` 里 |
| `logs/*.log` 是空的 | 只有 `silent` 模式才写日志，手动 `auto` 只打到屏幕 |
| 任务没跑 | `Get-ScheduledTaskInfo -TaskName "AutoCheckin"` 看 `LastTaskResult` |

---

## ➕ 新增一个站点

1. 把站点脚本放进仓库根目录（单文件、支持 `auto` / `silent` / `diagnose`、输出一行 JSON 最佳）
2. 在 `checkin.py` 的 `SITES` 里注册一行，写明脚本名，以及账号、地址、日志、状态四项环境变量名
3. 在 `config.example.json` 里加一个示例站点
4. 本 README 的「支持的站点」表加一行

不需要改安装脚本，也不需要多挂任务——统一入口会自动带上它。

---

## 🔐 安全与隐私

- 仓库不含、不内嵌、不传输任何第三方密钥；账号只在你本机的 `config.json`
- `config.json` 与 `logs/` 已在 `.gitignore` 中——**别提交、别贴到聊天记录**
- 日志里账号只保留前 4 位，异常信息里的密码会替换成 `***`
- 令牌等同于密码：怀疑泄露就立即在面板重新生成
- 只重试瞬时故障；密码错误不会被重试，不存在拿账号反复试密码

## ⚠️ 合规与免责

本工具面向**个人真实使用**：帮你别漏签、顺手看余额。请照各站点的使用规范使用，
不要用于多账号批量刷额度、倒卖账号等违规行为——脚本也把账号数硬限制在 10 个以内。

- **光签到不用，额度可能被收回**：站点按「真实、持续使用」动态调整资源，长期无真实调用的账号可能被缩减。
- 具体条款以各站点官方页面当前内容为准，它们会不时修订。

> [!WARNING]
> 本项目为**非官方**工具，与上述任何站点无隶属关系。接口来自站点前端，可能随时变动且不另行通知。使用风险自负。

---

## 📄 协议

[MIT](LICENSE) © 2026 [88lin](https://github.com/88lin) · 仓库：[github.com/88lin/agentrouter-auto-signin](https://github.com/88lin/agentrouter-auto-signin)
