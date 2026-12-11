#!/usr/bin/env python3
"""Any Router 每日自动签到（本地版）。

站点：https://anyrouter.top —— 签到入口在「个人资料」页，动作对应接口
``POST /api/user/checkin``。与 AgentRouter 不同，这里签到是**独立接口**，
不是登录的副作用，所以脚本要显式调用它。

核心流程（每个账号独立会话）：

1. 过阿里云 WAF：站点对**所有**路径（含 ``/api/status``）返回 ``acw_sc__v2``
   挑战页，需要先算出 cookie 才能拿到真正的响应。
2. 鉴权，二选一：
   - ``token``  个人访问令牌（PAT），直接 ``Authorization: Bearer <token>``；
   - ``password`` 邮箱 + 密码登录 ``POST /api/user/login``，取 ``access_token``。
3. 查状态 ``GET /api/user/checkin?month=YYYY-MM``，读 ``data.stats.checked_in_today``。
   已签到就跳过请求，直接查余额。
4. 签到 ``POST /api/user/checkin``（无请求体），成功返回 ``data.quota_awarded``。
5. 余额 ``GET /api/user/self``，按 ``/api/status`` 的 ``quota_per_unit`` 折算美元。
6. 输出一行 JSON。

用法：

    python anyrouter_signin.py             # 等同 auto
    python anyrouter_signin.py auto        # 立刻签到 + 查余额，结果打到 stdout
    python anyrouter_signin.py silent      # 给定时任务用：当天已签成过就跳过
    python anyrouter_signin.py diagnose    # 只看站点是否可达，不碰账号

退出码：

    0  全部账号成功（含 silent 判定「今天已签过、跳过」）
    1  部分账号失败
    2  全部账号失败、配置错误，或站点不可达

关于幂等：站点对 ``(user_id, checkin_date)`` 有唯一约束，同一天重复签到会返回
``success=false`` + 「Already checked in today」。这**不算失败**——脚本把它当作
「今日已签到」照常记成功，所以定时任务多跑几次没有副作用。
"""

from __future__ import annotations

import json
import logging
import os
import re
import sys
import time
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any

try:
    import requests
    from requests import Response
except ImportError:  # pragma: no cover - 只在依赖缺失时触发
    print(
        "缺少依赖，请先安装：python -m pip install requests",
        file=sys.stderr,
    )
    raise


SCRIPT_DIR = Path(__file__).resolve().parent
DEFAULT_CONFIG_PATH = SCRIPT_DIR / "config.json"
DEFAULT_LOG_PATH = SCRIPT_DIR / "anyrouter.log"
DEFAULT_STATE_PATH = SCRIPT_DIR / "anyrouter.state"

# 日志与输出统一使用北京时间（UTC+8）。站点的 checkin_date 按服务器时区（北京）
# 计算，脚本判断「今天」必须跟它一致，否则跨时区会判错一整天。
BEIJING_TZ = timezone(timedelta(hours=8))

# ``/api/status`` 返回的兜底换算单位（该站点当前就是 500000）。
FALLBACK_QUOTA_PER_UNIT = 500000

DEFAULT_BUDGET_SECONDS = 300
MAX_BUDGET_SECONDS = 540

# 瞬时故障（WAF 重新挑战、5xx、响应不是 JSON）的重试次数与退避。
MAX_ATTEMPTS = 2
RETRY_BACKOFF_SECONDS = 3

# WAF cookie 失效后重新解题的次数上限：一次就够，连着解不开说明是被真拦了。
MAX_WAF_SOLVES = 2

ACCOUNT_INTERVAL_SECONDS = 2
MAX_ACCOUNTS = 10

# 阿里云 acw_sc__v2 该模式使用的固定密钥（与 arg1 逐字节异或）。
WAF_SECRET = "3000176000856006061501533003690027800375"

# 站点回报「今天已经签过了」的措辞（中英双语 + 常见 fork 变体）。
ALREADY_MARKERS = (
    "already checked in",
    "今日已签到",
    "今天已经签到",
    "已签到",
)

MASK_SUFFIX = "*****"
log = logging.getLogger("anyrouter")

# 站点只返回英文文案，原样透出到中文报告里很难读；同时分类逻辑按中文关键词走，
# 不归一化就会把「密码错」误判成「脚本运行异常」。这里做一层最小翻译。
SITE_MESSAGE_ZH = {
    "username or password is incorrect, or user has been banned":
        "用户名或密码错误，或账号已被封禁",
    "user has been banned": "账号已被封禁",
    "invalid parameters": "参数不合法（用户名或密码为空）",
    "password login has been disabled by administrator": "站点已关闭密码登录",
    "already checked in today": "今日已签到",
    "check-in feature is not enabled": "签到功能未开启",
    "unauthorized, invalid access token": "鉴权失败（令牌无效或已过期）",
}


def normalize_message(message: str) -> str:
    """把站点返回的英文文案翻译成中文；认不出就原样返回。"""

    text = str(message or "").strip()
    return SITE_MESSAGE_ZH.get(text.lower(), text)


# 判定为「凭据类失败」的关键词，中英都要有：站点文案可能是英文。
AUTH_MARKERS = (
    "密码", "账号", "鉴权", "令牌", "登录",
    "password", "banned", "unauthorized", "token",
)


class ConfigError(Exception):
    """配置缺失或非法。"""


class UpstreamError(Exception):
    """HTTP 响应或响应格式异常。"""

    def __init__(self, message: str, retryable: bool = False, kind: str = ""):
        super().__init__(message)
        self.retryable = retryable
        self.kind = kind


class BeijingLogFormatter(logging.Formatter):
    def formatTime(self, record: logging.LogRecord, datefmt: str | None = None) -> str:
        current = datetime.fromtimestamp(record.created, BEIJING_TZ)
        return current.strftime(datefmt or "%Y-%m-%d %H:%M:%S")


# ============================================================================
# 配置
# ============================================================================

@dataclass
class Config:
    base_url: str = "https://anyrouter.top"
    accounts: list[dict[str, str]] = field(default_factory=list)
    request_timeout: int = 25
    budget_seconds: int = DEFAULT_BUDGET_SECONDS
    log_path: Path = DEFAULT_LOG_PATH
    config_path: Path = DEFAULT_CONFIG_PATH
    warnings: list[str] = field(default_factory=list)


def _env(name: str) -> str:
    value = os.environ.get(name)
    return value.strip() if value and value.strip() else ""


def _env_int(name: str, default: int, warnings: list[str]) -> int:
    raw = _env(name)
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        warnings.append(f"{name} 不是合法整数（{raw!r}），已改用默认值 {default}")
        return default


def _config_int(raw: dict[str, Any], key: str, default: int, warnings: list[str]) -> int:
    value = raw.get(key)
    if value is None or value == "":
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        warnings.append(f"{key} 不是合法整数（{value!r}），已改用默认值 {default}")
        return default


def _clamp(value: int, low: int, high: int, label: str, warnings: list[str]) -> int:
    if value < low:
        warnings.append(f"{label} 过小（{value}），已夹到 {low}")
        return low
    if value > high:
        warnings.append(f"{label} 过大（{value}），已夹到 {high}")
        return high
    return value


def resolve_log_path() -> Path:
    return Path(_env("ANYROUTER_LOG") or DEFAULT_LOG_PATH)


def resolve_state_path() -> Path:
    return Path(_env("ANYROUTER_STATE") or DEFAULT_STATE_PATH)


def load_config(config_path: Path | None = None, require_accounts: bool = True) -> Config:
    """加载配置：先读 ``config.json``，再用环境变量覆盖。

    ``diagnose`` 只是探站点、不碰账号，所以允许在没有账号的情况下运行——
    首次安装时可以先确认站点通不通，再填凭据。
    """

    warnings: list[str] = []
    path = config_path or Path(_env("ANYROUTER_CONFIG") or DEFAULT_CONFIG_PATH)

    raw: dict[str, Any] = {}
    if path.exists():
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
        except ValueError as exc:
            raise ConfigError(f"{path} 不是合法 JSON：{exc}") from exc
        if not isinstance(loaded, dict):
            raise ConfigError(f"{path} 的顶层必须是对象")
        raw = loaded

    config = Config(config_path=path, warnings=warnings)
    config.log_path = resolve_log_path()

    config.base_url = (
        _env("ANYROUTER_BASE_URL")
        or str(raw.get("base_url") or "").strip()
        or Config.base_url
    ).rstrip("/")

    # ---- 账号 ----
    accounts_json = _env("ANYROUTER_ACCOUNTS_JSON")
    if accounts_json:
        try:
            payload = json.loads(accounts_json)
        except ValueError as exc:
            raise ConfigError(f"ANYROUTER_ACCOUNTS_JSON 不是合法 JSON：{exc}") from exc
        if not isinstance(payload, list):
            raise ConfigError("ANYROUTER_ACCOUNTS_JSON 必须是数组")
        raw_accounts = payload
    else:
        raw_accounts = raw.get("accounts")

    if raw_accounts is None:
        config.accounts = []
    elif isinstance(raw_accounts, list):
        parsed: list[dict[str, str]] = []
        for index, item in enumerate(raw_accounts, start=1):
            if not isinstance(item, dict):
                raise ConfigError(f"accounts 第 {index} 项不是对象")
            parsed.append(
                {
                    "name": str(item.get("name") or "").strip(),
                    "username": str(item.get("username") or "").strip(),
                    "password": str(item.get("password") or ""),
                    "token": str(item.get("token") or "").strip(),
                }
            )
        config.accounts = parsed
    else:
        raise ConfigError("accounts 必须是数组")

    # ---- 超时与预算 ----
    config.request_timeout = _env_int(
        "ANYROUTER_REQUEST_TIMEOUT",
        _config_int(raw, "request_timeout", Config.request_timeout, warnings),
        warnings,
    )
    config.budget_seconds = _env_int(
        "ANYROUTER_BUDGET_SECONDS",
        _config_int(raw, "budget_seconds", Config.budget_seconds, warnings),
        warnings,
    )
    config.request_timeout = _clamp(config.request_timeout, 5, 120, "request_timeout", warnings)
    config.budget_seconds = _clamp(
        config.budget_seconds, 30, MAX_BUDGET_SECONDS, "budget_seconds", warnings
    )

    if not config.base_url.startswith("https://"):
        raise ConfigError(f"base_url 必须使用 https://（当前为 {config.base_url!r}）")
    if require_accounts and not config.accounts:
        raise ConfigError(
            "未配置任何账号：多站点模式请用 python checkin.py 运行；单独运行本脚本时"
            "需设置 ANYROUTER_ACCOUNTS_JSON（或在旧结构的 config.json 里配 accounts）"
        )
    if len(config.accounts) > MAX_ACCOUNTS:
        raise ConfigError(
            f"账号数超过上限：配了 {len(config.accounts)} 个，最多 {MAX_ACCOUNTS} 个。"
            "本工具面向个人自用"
        )

    # 每个账号都必须能鉴权：要么给 PAT，要么给邮箱 + 密码。
    for index, account in enumerate(config.accounts, start=1):
        has_token = bool(account.get("token"))
        has_password = bool(account.get("username")) and bool(account.get("password"))
        if not has_token and not has_password:
            raise ConfigError(
                f"第 {index} 个账号缺少凭据：请填 token（个人访问令牌），"
                "或同时填 username 与 password"
            )
        if not account.get("name"):
            # name 只是日志里的可读标签，缺了就用账号名兜底，不必报错。
            account["name"] = account.get("username") or f"token-{index}"

    return config


# ============================================================================
# 运行期辅助
# ============================================================================

class Deadline:
    """单次运行的时间预算。"""

    def __init__(self, seconds: int):
        self._end = time.monotonic() + seconds

    def expired(self) -> bool:
        return time.monotonic() >= self._end

    def seconds_left(self) -> float:
        return self._end - time.monotonic()

    def remaining(self, cap: int) -> int:
        return max(1, min(cap, int(self.seconds_left())))


def mask_account(value: str) -> str:
    """脱敏，只保留前四个字符；已脱敏的原样返回。"""

    value = str(value or "")
    if value.endswith(MASK_SUFFIX):
        return value
    keep = 4 if len(value) > 4 else max(1, len(value) // 2)
    return f"{value[:keep]}{MASK_SUFFIX}"


CONFIG_REF: list[Config | None] = [None]


def safe_error(error: object) -> str:
    """清理错误信息里的凭据（密码、令牌），长度 >= 4 才参与替换。"""

    message = str(error)
    config = CONFIG_REF[0]
    secrets: list[str] = []
    if config is not None:
        for account in config.accounts:
            secrets.append(account.get("password", ""))
            secrets.append(account.get("token", ""))
    for secret in sorted({s for s in secrets if s}, key=len, reverse=True):
        if len(secret) >= 4:
            message = message.replace(secret, "***")
    return message[:500]


def bjt_now() -> str:
    return datetime.now(BEIJING_TZ).strftime("%Y-%m-%d %H:%M:%S")


def bjt_date() -> str:
    return datetime.now(BEIJING_TZ).strftime("%Y-%m-%d")


def site_date() -> str:
    """站点侧的「今天」。

    实测结论：站点按 **UTC** 计算签到日，不是北京时间。证据是 2026-12-10
    00:30（北京）运行时，站点记录里最新的签到是 12-09，但 ``checked_in_today``
    返回 true——只有站点「今天」仍停留在 UTC 12-09 才成立。

    用北京日期判断会出事：北京 00:00–08:00 这段，站点 UTC 日期还是前一天，
    一旦前一天已签，脚本会把**新的北京日期**标记成已完成，北京 08:00 之后
    UTC 进入新一天时反而整天被跳过，当天漏签（2026-12-10、12-11 各漏一次）。

    所以「今天」一律按站点 UTC 日期算；日志时间戳仍用北京时间，便于人看。
    """

    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def quota_to_usd(quota: Any, quota_per_unit: int) -> float:
    try:
        return round(float(quota or 0) / quota_per_unit, 2)
    except (TypeError, ValueError, ZeroDivisionError):
        return 0.0


def read_state(path: Path) -> tuple[dict[str, str], dict[str, dict[str, str]]]:
    """读出状态：(已签成的账号 -> 日期, 当天不再重试的失败账号 -> 原因)。

    任何异常都当作没记录：状态文件只是省请求的优化，坏了最多多签一次
    （站点幂等，没有副作用），不能因此让签到跑不起来。
    """

    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}, {}
    if not isinstance(data, dict):
        return {}, {}

    done_raw = data.get("done")
    done = (
        {str(k): str(v) for k, v in done_raw.items()}
        if isinstance(done_raw, dict)
        else {}
    )
    blocked_raw = data.get("blocked")
    blocked: dict[str, dict[str, str]] = {}
    if isinstance(blocked_raw, dict):
        for key, value in blocked_raw.items():
            if isinstance(value, dict) and value.get("date"):
                blocked[str(key)] = {
                    "date": str(value["date"]),
                    "reason": str(value.get("reason") or ""),
                }
    return done, blocked


def write_state(
    path: Path, done: dict[str, str], blocked: dict[str, dict[str, str]]
) -> None:
    """只保留今天的记录，避免状态文件无限膨胀。"""

    today = site_date()
    payload = {
        "done": {k: v for k, v in done.items() if v == today},
        "blocked": {
            k: v for k, v in blocked.items() if v.get("date") == today
        },
        "updated": bjt_now(),
    }
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    except OSError as exc:
        log.warning("写入状态文件失败：%s", exc)


# ============================================================================
# 阿里云 WAF（acw_sc__v2）
# ============================================================================

def solve_waf(html: str) -> str:
    """从挑战页算出 ``acw_sc__v2`` 的值。

    页面里给出 ``arg1`` 和一张置换表 ``m``：先按置换表把 arg1 重排
    （arg1 第 i 个字符放到「值为 i+1 的那一格」），再与固定密钥逐字节异或，
    结果拼成 hex 就是 cookie 值。算法来自站点页面自身，不依赖外部服务。
    """

    arg1_match = re.search(r"arg1='([0-9A-Fa-f]+)'", html)
    perm_match = re.search(r"m=\[([0-9a-fx,\s]+)\]", html)
    if not arg1_match or not perm_match:
        raise UpstreamError("WAF 挑战页结构变化，找不到 arg1 / 置换表", kind="waf")

    arg1 = arg1_match.group(1)
    perm = [int(x.strip(), 16) for x in perm_match.group(1).split(",") if x.strip()]

    boxes: list[str] = [""] * len(perm)
    for i, char in enumerate(arg1):
        for j, slot in enumerate(perm):
            if slot == i + 1:
                boxes[j] = char

    rearranged = "".join(boxes)
    out = []
    for i in range(0, min(len(rearranged), len(WAF_SECRET)), 2):
        out.append(f"{int(rearranged[i:i + 2], 16) ^ int(WAF_SECRET[i:i + 2], 16):02x}")
    return "".join(out)


def is_waf_challenge(text: str) -> bool:
    return "arg1=" in text and "acw_sc__v2" in text


class SiteSession:
    """带 WAF 自动过墙的 requests.Session。

    站点的 WAF cookie 有有效期，跑长批次或跨小时复用时可能中途失效，
    所以每次请求都检查响应是不是挑战页，是就重新解一次再重放。
    """

    def __init__(self, config: Config, deadline: Deadline):
        self.config = config
        self.deadline = deadline
        self.session = requests.Session()
        self.session.headers.update(
            {
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/125.0.0.0 Safari/537.36"
                ),
                "Accept": "application/json, text/plain, */*",
                "Accept-Language": "zh-CN,zh;q=0.9",
                "Referer": f"{config.base_url}/profile",
                "Origin": config.base_url,
            }
        )

    def close(self) -> None:
        self.session.close()

    def pass_waf(self) -> None:
        """向站点要一张挑战页并解掉，把 cookie 装进会话。"""

        for attempt in range(1, MAX_WAF_SOLVES + 1):
            try:
                response = self.session.get(
                    f"{self.config.base_url}/api/status",
                    timeout=self.deadline.remaining(self.config.request_timeout),
                )
            except requests.RequestException as exc:
                raise UpstreamError(f"WAF 探测请求失败：{exc}", kind="network") from exc

            if not is_waf_challenge(response.text):
                # 本来就没挑战（cookie 还有效，或站点撤了风控）——直接算过。
                return

            try:
                cookie = solve_waf(response.text)
            except UpstreamError:
                raise
            except Exception as exc:  # 解析失败按 WAF 处理，给出可诊断的信息
                raise UpstreamError(f"WAF 解题失败：{exc}", kind="waf") from exc

            self.session.cookies.set("acw_sc__v2", cookie, domain=self._cookie_domain())
            log.info("已通过 WAF 挑战（第 %d 次）", attempt)
            # 装好 cookie 后重放一次：这次能拿到真实响应才算过。
            try:
                probe = self.session.get(
                    f"{self.config.base_url}/api/status",
                    timeout=self.deadline.remaining(self.config.request_timeout),
                )
            except requests.RequestException as exc:
                raise UpstreamError(f"WAF 复检请求失败：{exc}", kind="network") from exc
            if not is_waf_challenge(probe.text):
                return

        raise UpstreamError("WAF 挑战反复出现，当前出口 IP 可能被拦", kind="waf")

    def _cookie_domain(self) -> str:
        host = self.config.base_url.split("://", 1)[-1].split("/")[0]
        return host.split(":")[0]

    def request(self, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        """发请求并解析成 JSON 对象。

        WAF 挑战可能在批次中途出现（cookie 到期），这里重新解一次再重放；
        但把它限死在 ``MAX_WAF_SOLVES`` 次，避免在「解开了又被挑战」的循环里
        空转到时间预算耗尽。
        """

        url = path if path.startswith("http") else f"{self.config.base_url}{path}"
        attempt = 0
        waf_solves = 0
        while True:
            attempt += 1
            try:
                response = self.session.request(
                    method,
                    url,
                    timeout=self.deadline.remaining(self.config.request_timeout),
                    **kwargs,
                )
                if is_waf_challenge(response.text):
                    waf_solves += 1
                    if waf_solves > MAX_WAF_SOLVES:
                        raise UpstreamError(
                            f"{path} 反复被 WAF 挑战，当前出口 IP 可能被拦", kind="waf"
                        )
                    log.info("遇到 WAF 挑战，重新解题后重放（第 %d 次）", waf_solves)
                    self.pass_waf()
                    continue
                return self._parse(response, path)
            except requests.RequestException as exc:
                # 连接层异常统一转成 NETWORK 类，别让它冒到兜底 except 里被
                # 报成「脚本运行异常」——那会把断网引向错误排查方向。
                raise UpstreamError(
                    f"{path} 请求失败：{type(exc).__name__}: {exc}", kind="network"
                ) from exc
            except UpstreamError as exc:
                no_time_left = self.deadline.seconds_left() <= RETRY_BACKOFF_SECONDS + 1
                if attempt >= MAX_ATTEMPTS or not exc.retryable or no_time_left:
                    raise
                log.warning(
                    "%s 失败（%s），%d 秒后重试",
                    path,
                    safe_error(exc),
                    RETRY_BACKOFF_SECONDS,
                )
                time.sleep(RETRY_BACKOFF_SECONDS)

    @staticmethod
    def _parse(response: Response, endpoint: str) -> dict[str, Any]:
        if response.status_code == 401:
            raise UpstreamError(f"{endpoint} 未通过鉴权（HTTP 401）", kind="auth")
        if response.status_code == 403:
            raise UpstreamError(f"{endpoint} 返回 HTTP 403（可能被风控）", retryable=True, kind="waf")
        if response.status_code >= 400:
            retryable = response.status_code in {408, 429} or response.status_code >= 500
            raise UpstreamError(
                f"{endpoint} 返回 HTTP {response.status_code}", retryable=retryable
            )
        try:
            payload = response.json()
        except ValueError as exc:
            raise UpstreamError(f"{endpoint} 返回的不是 JSON", retryable=True) from exc
        if not isinstance(payload, dict):
            raise UpstreamError(f"{endpoint} 返回的 JSON 结构异常", retryable=True)
        return payload


# ============================================================================
# 结果数据结构
# ============================================================================

@dataclass
class AccountResult:
    """单个账号的签到结果。"""

    name: str
    account: str = ""
    checked_in: bool = False
    already_checked: bool = False
    quota_awarded_usd: float = 0.0
    balance_usd: float = 0.0
    checkin_date: str = ""
    error: str = ""
    warning: str = ""

    def __post_init__(self) -> None:
        self.account = mask_account(self.account or self.name)


# ============================================================================
# 站点接口
# ============================================================================

def fetch_site_info(site: SiteSession) -> dict[str, Any]:
    payload = site.request("GET", "/api/status")
    if payload.get("success") is not True:
        raise UpstreamError("/api/status 返回 success != true", retryable=True)
    data = payload.get("data")
    return data if isinstance(data, dict) else {}


def login_with_password(
    site: SiteSession, account: dict[str, str]
) -> tuple[str, dict[str, Any], str]:
    """邮箱 + 密码登录，返回 ``(access_token, user_data, 错误信息)``。"""

    try:
        payload = site.request(
            "POST",
            "/api/user/login",
            json={"username": account["username"], "password": account["password"]},
        )
    except UpstreamError as exc:
        if exc.kind == "auth":
            return "", {}, "登录接口拒绝请求（HTTP 401）"
        return "", {}, safe_error(exc)

    if payload.get("success") is not True:
        message = normalize_message(payload.get("message") or "登录失败")
        lowered = str(payload.get("message") or "").lower()
        if "verification" in lowered or payload.get("data", {}).get("require_verification"):
            return "", {}, "登录需要二次验证（邮箱验证码 / 2FA），脚本无法自动完成"
        return "", {}, message

    data = payload.get("data")
    if not isinstance(data, dict):
        return "", {}, "登录响应缺少 data"
    if data.get("require_verification"):
        return "", {}, "登录需要二次验证（邮箱验证码 / 2FA），脚本无法自动完成"
    token = str(data.get("access_token") or "")
    if not token:
        return "", {}, "登录成功但响应里没有 access_token"
    user = data.get("user") if isinstance(data.get("user"), dict) else {}
    log.info("登录成功：%s", mask_account(account.get("username") or account.get("name") or ""))
    return token, user, ""


def checkin_status(
    site: SiteSession, headers: dict[str, str]
) -> tuple[bool | None, dict[str, Any], str]:
    """查今天是否已签到。

    返回 ``(是否已签到, 统计信息, 错误)``。``None`` 表示这次读不到状态，
    调用方应直接尝试签到（签到本身幂等，不必因为读不到状态就放弃）。
    """

    month = site_date()[:7]
    try:
        payload = site.request("GET", f"/api/user/checkin?month={month}", headers=headers)
    except UpstreamError as exc:
        if exc.kind == "auth":
            return None, {}, "鉴权失败（令牌无效或已过期）"
        return None, {}, safe_error(exc)

    if payload.get("success") is not True:
        raw_message = str(payload.get("message") or "")
        message = normalize_message(raw_message)
        if "未启用" in message or "not enabled" in raw_message.lower():
            return None, {}, f"签到功能未开启：{message}"
        return None, {}, f"签到状态接口返回失败：{message or '未知原因'}"

    data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
    stats = data.get("stats") if isinstance(data.get("stats"), dict) else {}
    return bool(stats.get("checked_in_today")), stats, ""


def do_checkin(
    site: SiteSession, headers: dict[str, str], quota_per_unit: int
) -> tuple[float, str, bool, str]:
    """执行签到，返回 ``(本次获得额度美元, checkin_date, 是否今日已签, 错误)``。"""

    try:
        payload = site.request("POST", "/api/user/checkin", headers=headers)
    except UpstreamError as exc:
        if exc.kind == "auth":
            return 0.0, "", False, "鉴权失败（令牌无效或已过期）"
        return 0.0, "", False, safe_error(exc)

    raw_message = str(payload.get("message") or "")
    if payload.get("success") is True:
        data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
        awarded = quota_to_usd(data.get("quota_awarded"), quota_per_unit)
        return awarded, str(data.get("checkin_date") or site_date()), False, ""

    lowered = raw_message.lower()
    if any(marker in lowered for marker in ALREADY_MARKERS):
        return 0.0, site_date(), True, ""
    message = normalize_message(raw_message)
    if "未启用" in message or "not enabled" in lowered:
        return 0.0, "", False, f"签到功能未开启：{message}"
    return 0.0, "", False, f"签到失败：{message or '站点未返回原因'}"


def get_balance(
    site: SiteSession, headers: dict[str, str], quota_per_unit: int
) -> tuple[float, str]:
    try:
        payload = site.request("GET", "/api/user/self", headers=headers)
    except UpstreamError as exc:
        return 0.0, f"余额查询失败：{safe_error(exc)}"
    if payload.get("success") is not True:
        return 0.0, "余额接口返回 success != true"
    data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
    return quota_to_usd(data.get("quota"), quota_per_unit), ""


def process_account(
    config: Config, account: dict[str, str], quota_per_unit: int, deadline: Deadline
) -> AccountResult:
    result = AccountResult(name=account["name"], account=account.get("username") or account["name"])
    if deadline.expired():
        result.error = "已达时间预算，未执行"
        return result

    site = SiteSession(config, deadline)
    try:
        # 先过 WAF：没过就谈不上登录或签到。
        try:
            site.pass_waf()
        except UpstreamError as exc:
            result.error = safe_error(exc) if exc.kind == "network" else "被站点 WAF 拦截，换网络环境再试"
            return result

        headers: dict[str, str] = {"Accept": "application/json"}
        if account.get("token"):
            headers["Authorization"] = f"Bearer {account['token']}"
            log.info("使用个人访问令牌鉴权：%s", mask_account(account["name"]))
        else:
            token, user, error = login_with_password(site, account)
            if error:
                result.error = error
                return result
            headers["Authorization"] = f"Bearer {token}"
            if user.get("id"):
                # 兼容老 fork：部分版本除 Bearer 外还要求 New-Api-User 头。
                headers["New-Api-User"] = str(user["id"])

        already_today, stats, error = checkin_status(site, headers)
        if error:
            result.error = error
            return result

        if already_today is True:
            result.checked_in = True
            result.already_checked = True
            result.checkin_date = site_date()
            log.info("%s 今日已签到，跳过签到请求", account["name"])
        else:
            awarded, checkin_date, already, error = do_checkin(site, headers, quota_per_unit)
            if error:
                result.error = error
                return result
            result.checked_in = True
            result.already_checked = already
            result.quota_awarded_usd = awarded
            result.checkin_date = checkin_date or bjt_date()

        result.balance_usd, result.warning = get_balance(site, headers, quota_per_unit)
        return result
    finally:
        site.close()


# ============================================================================
# 汇总与输出
# ============================================================================

def is_terminal_error(error: str) -> bool:
    """这个失败今天还值得重试吗？

    凭据类失败（密码错、令牌失效）、二次验证、签到关闭都属于「不改配置就不会
    变好」，反复重试只是拿错凭据连续撞站点，容易被风控盯上。网络类失败相反，
    过一会儿多半自愈，必须留给下一次定时运行。
    """

    text = str(error or "").lower()
    if any(k in text for k in ("二次验证", "未开启")):
        return True
    return any(k in text for k in AUTH_MARKERS)


def judge(results: list[AccountResult]) -> str:
    if not results:
        return "ERROR"
    successful = [r for r in results if not r.error]
    if len(successful) == len(results):
        return "OK"
    failed = [r for r in results if r.error]
    if successful:
        return "PARTIAL"
    if all("时间预算" in r.error for r in failed):
        return "TIMEOUT"
    if all("签到功能未开启" in r.error for r in failed):
        return "CHECKIN_DISABLED"
    if all("二次验证" in r.error for r in failed):
        return "VERIFY_REQUIRED"
    if all(any(k in r.error.lower() for k in AUTH_MARKERS) for r in failed):
        return "AUTH_ERROR"
    if all(any(k in r.error for k in ("WAF", "风控", "HTTP 403")) for r in failed):
        return "NO_EXIT"
    if all(
        any(k in r.error for k in ("Failed to establish", "Max retries", "timed out",
                                   "Connection", "返回的不是 JSON", "HTTP 5"))
        for r in failed
    ):
        return "NETWORK"
    return "ERROR"


def build_report(results: list[AccountResult], result_code: str) -> str:
    successful = [r for r in results if not r.error]
    total_balance = sum(r.balance_usd for r in successful)
    total_awarded = sum(r.quota_awarded_usd for r in successful)
    new_checkins = [r for r in successful if not r.already_checked]
    already = [r for r in successful if r.already_checked]

    if result_code == "OK":
        if new_checkins and already:
            return (
                f"签到完成：{len(new_checkins)} 个新签得 ${total_awarded:,.2f}，"
                f"{len(already)} 个今日已签；总余额 ${total_balance:,.2f}"
            )
        if new_checkins:
            return (
                f"签到成功 {len(new_checkins)} 个账号，"
                f"本次获得 ${total_awarded:,.2f}，总余额 ${total_balance:,.2f}"
            )
        return f"今日均已签到（{len(already)} 个账号），总余额 ${total_balance:,.2f}"

    if result_code == "PARTIAL":
        failed = [r for r in results if r.error]
        return (
            f"{len(results)} 个账号中 {len(successful)} 个成功，"
            f"总余额 ${total_balance:,.2f}；{failed[0].name} 失败：{failed[0].error[:120]}"
        )
    if result_code == "AUTH_ERROR":
        first = results[0].error
        return first[:180] if first.startswith("鉴权失败") else f"鉴权失败：{first[:160]}"
    if result_code == "VERIFY_REQUIRED":
        return "登录触发了二次验证，需手动登录一次或改用个人访问令牌"
    if result_code == "CHECKIN_DISABLED":
        return "站点当前未开启签到功能"
    if result_code == "NO_EXIT":
        return "被站点 WAF 拦截：当前出口 IP 被拦，换个网络环境再试"
    if result_code == "NETWORK":
        return "网络不可达：无法连接站点，签到未执行"
    if result_code == "TIMEOUT":
        return "已达本次运行时间预算，没有账号完成签到，等下次定时任务重试"
    if result_code == "CONFIG_ERROR":
        return "配置错误，请检查 config.json 或环境变量"
    first = results[0] if results else None
    detail = f"：{first.error[:160]}" if first and first.error else ""
    return f"脚本运行异常{detail}"


def build_payload(
    config: Config, results: list[AccountResult], result_code: str
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "time": bjt_now(),
        "site": config.base_url,
        "result": result_code,
        "report": build_report(results, result_code),
    }
    if results:
        successful = [r for r in results if not r.error]
        payload["accounts"] = [asdict(r) for r in results]
        payload["total_balance_usd"] = round(float(sum(r.balance_usd for r in successful)), 2)
        payload["total_awarded_usd"] = round(float(sum(r.quota_awarded_usd for r in successful)), 2)
    if config.warnings:
        payload["config_warning"] = config.warnings
    return payload


def emit(config: Config, payload: dict[str, Any], silent: bool) -> None:
    line = json.dumps(payload, ensure_ascii=False)
    if not silent:
        print(line, flush=True)
        return
    try:
        config.log_path.parent.mkdir(parents=True, exist_ok=True)
        with config.log_path.open("a", encoding="utf-8") as handle:
            handle.write(f"[{payload.get('time', bjt_now())}] {line}\n")
    except OSError as exc:
        print(f"写入日志文件失败：{exc}", file=sys.stderr)


# ============================================================================
# 子命令
# ============================================================================

def run_checkin(config: Config, silent: bool) -> int:
    # 判日一律用站点日期（UTC），不用北京日期，原因见 site_date() 的说明。
    today = site_date()
    state_path = resolve_state_path()
    done, blocked = read_state(state_path) if silent else ({}, {})

    if silent and config.accounts and all(
        done.get(a["name"]) == today
        or blocked.get(a["name"], {}).get("date") == today
        for a in config.accounts
    ):
        log.info("今天所有账号都已了结（签成或已判定不再重试），跳过本次运行")
        return 0

    deadline = Deadline(config.budget_seconds)

    # 先确认站点可达并把 WAF 过掉：这一步失败就不用逐个账号重复等超时。
    probe = SiteSession(config, deadline)
    try:
        try:
            site_info = fetch_site_info(probe)
        except UpstreamError as exc:
            if exc.kind == "waf":
                reason = "被站点 WAF 拦截，当前出口 IP 被拦"
                result_code = "NO_EXIT"
            elif exc.kind == "network":
                reason = f"网络不可达，无法连接站点：{safe_error(exc)[:120]}"
                result_code = "NETWORK"
            else:
                reason = f"站点探测失败：{safe_error(exc)}"
                result_code = "ERROR"
            results = [
                AccountResult(name=a["name"], account=a.get("username") or a["name"], error=reason)
                for a in config.accounts
            ]
            emit(config, build_payload(config, results, result_code), silent)
            return 2
    finally:
        probe.close()

    if site_info.get("checkin_enabled") is False:
        results = [
            AccountResult(
                name=a["name"],
                account=a.get("username") or a["name"],
                error="签到功能未开启：站点 /api/status 报告 checkin_enabled=false",
            )
            for a in config.accounts
        ]
        emit(config, build_payload(config, results, "CHECKIN_DISABLED"), silent)
        return 2

    if site_info.get("turnstile_check") is True:
        # 该站点当前是关闭的；一旦开启，纯脚本过不了验证码，得提前说清楚。
        log.warning("站点开启了 Turnstile 验证码，签到请求需要人工过验证")

    quota_per_unit = site_info.get("quota_per_unit")
    try:
        quota_per_unit = int(quota_per_unit)
        if quota_per_unit <= 0:
            raise ValueError
    except (TypeError, ValueError):
        quota_per_unit = FALLBACK_QUOTA_PER_UNIT

    log.info("站点可达，开始签到，共 %d 个账号", len(config.accounts))

    results: list[AccountResult] = []
    for index, account in enumerate(config.accounts):
        name = account["name"]
        if silent and done.get(name) == today:
            results.append(
                AccountResult(
                    name=name,
                    account=account.get("username") or name,
                    checked_in=True,
                    already_checked=True,
                    checkin_date=today,
                )
            )
            continue
        if silent and blocked.get(name, {}).get("date") == today:
            # 今天已判定「到此为止」的失败（如密码错），不再打站点；但仍如实
            # 出现在结果里，让退出码和报告反映真实状态。
            results.append(
                AccountResult(
                    name=name,
                    account=account.get("username") or name,
                    error=f"今日已判定失败，不再重试：{blocked[name].get('reason', '')}",
                )
            )
            continue

        if index and not deadline.expired():
            time.sleep(ACCOUNT_INTERVAL_SECONDS)
        result = process_account(config, account, quota_per_unit, deadline)
        results.append(result)

        if silent and result.checked_in and not result.error:
            done[name] = result.checkin_date or today
        elif silent and result.error and is_terminal_error(result.error):
            # 密码错、令牌失效能重试出结果吗？不能，但反复重试会拿错凭据连续
            # 撞站点，容易被判异常流量。记下来，今天不再尝试。
            blocked[name] = {"date": today, "reason": result.error[:200]}

    result_code = judge(results)
    payload = build_payload(config, results, result_code)
    emit(config, payload, silent)
    log.info("完成：%s", payload["report"])

    if silent and (done or blocked):
        write_state(state_path, done, blocked)

    if result_code == "OK":
        return 0
    if result_code == "PARTIAL":
        return 1
    return 2


def run_diagnose(config: Config, silent: bool) -> int:
    deadline = Deadline(config.budget_seconds)
    site = SiteSession(config, deadline)
    ok = False
    detail = ""
    kind = ""
    data: dict[str, Any] = {}
    try:
        data = fetch_site_info(site)
        ok = True
    except UpstreamError as exc:
        detail = safe_error(exc)
        kind = exc.kind or "network"
    finally:
        site.close()

    if ok:
        print(f"OK   站点可达（{config.base_url}），WAF 已通过")
        print(f"     站点名称：{data.get('system_name')}")
        print(f"     版本：{data.get('version')}")
        print(f"     签到开关：{data.get('checkin_enabled')}")
        print(f"     人机验证（Turnstile）：{data.get('turnstile_check')}")
        print(f"     密码登录：{data.get('password_login_enabled')}")
        print(f"     换算单位：{data.get('quota_per_unit')} quota = 1 美元")
    else:
        print(f"FAIL 无法访问 {config.base_url}")
        print(f"     {detail}")
        if kind == "waf":
            print("     站点 WAF 未通过（挑战页算不出来，或出口 IP 被拦）：换网络环境再试。")

    result_code = "OK" if ok else ("NO_EXIT" if kind == "waf" else "NETWORK")
    payload = {
        "time": bjt_now(),
        "result": result_code,
        "report": (
            f"站点可达（{data.get('system_name') or config.base_url}）"
            if ok
            else f"站点不可达：{detail[:160]}"
        ),
        "reachable": ok,
    }
    if not ok:
        payload["failure_kind"] = kind
    if config.warnings:
        payload["config_warning"] = config.warnings
    emit(config, payload, silent)
    return 0 if ok else 2


# ============================================================================
# 入口
# ============================================================================

def usage() -> str:
    return (
        "用法：python anyrouter_signin.py [auto|silent|diagnose]\n"
        "  auto      立刻签到 + 查余额，结果打到 stdout（默认，手动用）\n"
        "  silent    给定时任务用：当天已签成过就跳过，否则签到并写入日志文件\n"
        "  diagnose  只确认站点是否可达、WAF 能否通过，不碰任何账号\n"
    )


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv

    for stream in (sys.stdout, sys.stderr):
        if stream is not None and hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (ValueError, OSError):
                pass

    if args and args[0] in ("-h", "--help", "help"):
        print(usage())
        return 0

    command = args[0] if args else "auto"
    if command not in ("auto", "silent", "diagnose"):
        print(f"未知命令：{command}\n\n{usage()}", file=sys.stderr)
        return 2

    if sys.stderr is not None:
        logging.basicConfig(
            level=logging.INFO,
            format="%(asctime)s [%(levelname)s] %(message)s",
            stream=sys.stderr,
        )
        for handler in logging.getLogger().handlers:
            handler.setFormatter(
                BeijingLogFormatter("%(asctime)s [%(levelname)s] %(message)s")
            )
    else:
        logging.disable(logging.CRITICAL)

    silent = command == "silent"
    config: Config | None = None
    try:
        config = load_config(require_accounts=command != "diagnose")
        CONFIG_REF[0] = config
        if command == "diagnose":
            return run_diagnose(config, silent)
        return run_checkin(config, silent)
    except ConfigError as exc:
        log.error("配置错误：%s", exc)
        fallback = config or Config(log_path=resolve_log_path())
        payload = {
            "time": bjt_now(),
            "result": "CONFIG_ERROR",
            "report": f"配置错误：{exc}",
            "hint": "请参考 config.example.json 创建 config.json",
        }
        emit(fallback, payload, silent)
        return 2
    except Exception as exc:  # 兜底：异常绝不静默丢失
        detail = safe_error(exc)
        log.error("脚本运行异常：%s", detail)
        fallback = config or Config(log_path=resolve_log_path())
        payload = {
            "time": bjt_now(),
            "result": "ERROR",
            "report": f"脚本运行异常：{detail}",
            "error_type": type(exc).__name__,
        }
        emit(fallback, payload, silent)
        return 2


if __name__ == "__main__":
    sys.exit(main())
