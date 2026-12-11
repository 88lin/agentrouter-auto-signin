# anyrouter-auto-signin

**Any Router 每日自动签到**（`https://anyrouter.top`）

签到入口在站点的「个人资料」页，对应接口 `POST /api/user/checkin`。
与 AgentRouter 不同，这里的签到是**独立接口**，不是登录的副作用，
所以脚本必须显式调用它。

- 单文件 Python，只依赖 `requests`
- 凭据只写在本机 `config.json`，不入仓库、不进日志
- 幂等：站点按 `(user_id, checkin_date)` 去重，同日重复调用返回「今日已签到」，脚本按成功处理

---

## 站点前置条件（先读这段）

| 事实 | 影响 |
|---|---|
| 站点开着**阿里云 WAF**，所有路径（含 `/api/status`）都先返回 `acw_sc__v2` 挑战页 | 脚本内置解题逻辑，会自动过墙；过不了就是出口 IP 被拦 |
| 签到开关 `checkin_enabled=true`，人机验证 `turnstile_check=false` | 纯脚本可行，不需要模拟浏览器 |
| **密码注册已关闭**（`password_register_enabled=false`），但密码登录开着 | 用 GitHub / LinuxDo 注册的账号**默认没有密码**，走密码模式会报「用户名或密码错误」 |
| 登录存在二次验证（`StartLoginVerification`）机制 | 若你开过邮箱验证码 / 2FA，脚本会明确报 `VERIFY_REQUIRED`，不会瞎重试 |

因此两种使用方式，**推荐第一种**：

1. **个人访问令牌（PAT）** —— 在面板 `/api/user/token` 生成一个长期令牌，填进 `config.json`。
   不需要密码、不触发二次验证、不受「密码注册关闭」影响。
2. **邮箱 + 密码** —— 需要账号已绑定邮箱并设置过密码（OAuth 账号可走「忘记密码」重置一次）。

---

## 快速开始

```bash
python -m pip install requests
Copy-Item config.example.json config.json     # 然后编辑 config.json
python anyrouter_signin.py diagnose           # 先确认站点可达、WAF 能过（不碰账号）
python anyrouter_signin.py auto               # 正式签到
```

看到 `"result": "OK"` 且 `report` 里有余额就通了，再去挂定时任务。

### 配置

`config.json`：

```json
{
  "base_url": "https://anyrouter.top",
  "accounts": [
    { "name": "主号", "token": "PAT-xxxxxxxx" },
    { "name": "备用", "username": "you@example.com", "password": "your-password" }
  ]
}
```

| 字段 | 说明 |
|---|---|
| `name` | 日志里的可读标签，可省略（省略时用账号名兜底） |
| `token` | 个人访问令牌，优先于账号密码 |
| `username` / `password` | 邮箱 + 密码，二者必须同时给 |
| `base_url` | 默认 `https://anyrouter.top` |
| `request_timeout` | 单次请求超时（秒），默认 25，夹到 5–120 |
| `budget_seconds` | 单次运行总预算（秒），默认 300，夹到 30–540 |

环境变量可覆盖：`ANYROUTER_CONFIG`、`ANYROUTER_LOG`、`ANYROUTER_STATE`、
`ANYROUTER_BASE_URL`、`ANYROUTER_ACCOUNTS_JSON`、`ANYROUTER_REQUEST_TIMEOUT`、
`ANYROUTER_BUDGET_SECONDS`。

---

## 子命令

```bash
python anyrouter_signin.py            # 等同 auto
python anyrouter_signin.py auto       # 立刻签到 + 查余额，结果打到 stdout
python anyrouter_signin.py silent     # 定时任务用：当天签成过就跳过，否则签到并写日志
python anyrouter_signin.py diagnose   # 只探站点（会打印签到开关、验证码、换算单位）
```

`auto` 不看也不写状态（你手动敲了就是要它跑）；`silent` 会读写 `anyrouter.state`，
按**账号**记录「今天已签成的日期」，跳过时连站点都不碰。

---

## 输出

每行一条 JSON：

```json
{"time":"2026-12-08 09:20:00","site":"https://anyrouter.top","result":"OK",
 "report":"签到成功 1 个账号，本次获得 $0.42，总余额 $12.86",
 "accounts":[{"name":"主号","account":"you*****","checked_in":true,
   "already_checked":false,"quota_awarded_usd":0.42,"balance_usd":12.86,
   "checkin_date":"2026-12-08","error":"","warning":""}],
 "total_balance_usd":12.86,"total_awarded_usd":0.42}
```

| `result` | 含义 | 退出码 |
|---|---|:--:|
| `OK` | 签到成功，或今日已签到 | 0 |
| `PARTIAL` | 多账号里有一部分失败 | 1 |
| `AUTH_ERROR` | 令牌失效 / 密码错误 / 账号被封 | 2 |
| `VERIFY_REQUIRED` | 登录触发二次验证，需人工处理或改用 PAT | 2 |
| `CHECKIN_DISABLED` | 站点关了签到功能 | 2 |
| `NO_EXIT` | WAF 未通过，出口 IP 被拦 | 2 |
| `NETWORK` | 连不上站点 | 2 |
| `TIMEOUT` | 已达时间预算 | 2 |
| `CONFIG_ERROR` | 配置有问题 | 2 |

---

## 挂上定时任务（Windows）

```powershell
powershell -ExecutionPolicy Bypass -File .\install-windows.ps1
```

注册任务 `AnyRouterAutoSignin`，每 30 分钟以 `pythonw.exe` 静默跑一次
`anyrouter_signin.py silent`，并开启 `StartWhenAvailable`（关机错过会在开机后补跑）。

```powershell
Get-Content anyrouter.log -Tail 5
Get-ScheduledTaskInfo -TaskName "AnyRouterAutoSignin"
Unregister-ScheduledTask -TaskName "AnyRouterAutoSignin" -Confirm:$false
```

macOS / Linux 可参照上一级 `agentrouter-auto-signin` 的 launchd / cron 写法，
把脚本换成 `anyrouter_signin.py`、间隔仍是 30 分钟即可。

---

## 接口依据（便于日后站点改动时对照）

| 用途 | 请求 | 说明 |
|---|---|---|
| 站点信息 | `GET /api/status` | 公开；给 `checkin_enabled`、`turnstile_check`、`quota_per_unit` |
| 登录 | `POST /api/user/login` `{username,password}` | 返回 `data.access_token`（`token_type: Bearer`）；触发二次验证时返回 challenge |
| 签到状态 | `GET /api/user/checkin?month=YYYY-MM` | `data.stats.checked_in_today` |
| 签到 | `POST /api/user/checkin`（无请求体） | 成功 `data.quota_awarded` + `checkin_date`；重复返回「Already checked in today」 |
| 余额 | `GET /api/user/self` | `data.quota`，除以 `quota_per_unit`（当前 500000）得美元 |

鉴权：新版（`v1.0.0-rc.x`）用 `Authorization: Bearer <token>`；登录模式下脚本还会带上
`New-Api-User: <id>`，兼容需要该头的老 fork。

WAF：挑战页里给出 `arg1` 与置换表，按置换表重排后与固定密钥逐字节异或即得
`acw_sc__v2` cookie。cookie 有有效期，脚本在请求时发现挑战页会重新解一次再重放。

### 签到日按站点 UTC 计算（重要）

站点用 **UTC** 切分签到日，不是北京时间。实测证据：2026-12-10 00:30（北京）运行时，
站点记录里最新签到是 12-09，但 `checked_in_today` 返回 `true`——只有站点「今天」仍是
UTC 12-09 才能成立。

因此「今天是否已签」必须按站点 UTC 日期判断，脚本的 `site_date()` 就是干这个的；
日志时间戳仍用北京时间便于阅读。北京的日切比站点早 8 小时，所以每天的实际签到会
发生在**北京时间 08:00 之后**的第一次运行，而不是 00:00。

> 用北京日期判日会把北京 00:00–08:00 的「站点仍算前一天、且前一天已签」误判成
> 「新的一天已完成」，导致 UTC 进入新一天后整天被跳过。2026-12-10、12-11 各漏签
> 一次，就是这个问题；现已修正。状态文件里的日期是**站点日期**，与日志里的北京时间
> 可能相差一天，这是预期行为。

---

## 注意事项

- 本项目为**非官方**工具，接口来自站点前端，站点改动可能导致失效，且不另行通知。
- 只作用于你**自己**的账号；账号数硬限制在 10 个以内。
- 光签到不使用，站点仍可能按「真实使用情况」调整额度。
- 令牌等同于密码：`config.json` 已在 `.gitignore` 中，别提交、别贴到聊天记录。
