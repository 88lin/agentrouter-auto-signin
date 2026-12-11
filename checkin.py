#!/usr/bin/env python3
"""多站点每日签到 · 统一入口。

一个仓库管所有站点：一份配置、一次安装、一个定时任务。加一个站点只需要
在 ``SITES`` 里注册一行、并把该站点的脚本放进根目录。

两种调用方式：

    python checkin.py auto          # 跑所有启用的站点，结果打到 stdout
    python checkin.py silent        # 给定时任务用，写 logs/checkin.log
    python checkin.py diagnose      # 只探站点可达性，不碰账号
    python checkin.py auto --site anyrouter   # 只跑某一个站点

为什么用子进程而不是 import：

1. 各站点脚本各自维护日志、状态文件和时间预算，进程隔离后互不干扰；
2. 一个站点崩溃、卡死或触发超时，不影响其余站点继续签；
3. 站点脚本里的全局状态（logging 配置、编码重设、凭据脱敏表）不会互相污染。

账号不进临时文件：两个站点脚本都支持用环境变量接收账号列表，本入口把
``config.json`` 里对应站点的 accounts 序列化后注入子进程即完成配置传递，
凭据全程只在本机内存与子进程环境中。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
DEFAULT_CONFIG_PATH = SCRIPT_DIR / "config.json"
LOG_DIR = SCRIPT_DIR / "logs"
SUMMARY_LOG_PATH = LOG_DIR / "checkin.log"

BEIJING_TZ = timezone(timedelta(hours=8))

# 单站点子进程的超时上限（秒）。站点脚本自身有 300 秒预算，这里留 60 秒余量。
SITE_TIMEOUT_SECONDS = 360

# 整轮运行的总预算（秒），略小于计划任务的 ExecutionTimeLimit（15 分钟 = 900 秒）。
# 站点数量多时不能简单用「单站超时 × 站点数」：5 个站点就是 1800 秒，任务会被
# 系统强杀、连汇总都写不出来。所以按总预算均分，跑不完的站点如实标「预算耗尽」。
TOTAL_TIMEOUT_SECONDS = 780

# 站点注册表。新增站点的唯一改动点：
#   1. 把脚本放进根目录
#   2. 在这里加一条 type -> 脚本与环境变量名
# 环境变量名必须与该站点脚本支持的名字一致，否则账号注入会失效。
SITES: dict[str, dict[str, str]] = {
    "agentrouter": {
        "script": "signin.py",
        "label": "AgentRouter",
        "accounts_env": "AGENTROUTER_ACCOUNTS_JSON",
        "base_url_env": "AGENTROUTER_BASE_URL",
        "log_env": "AGENTROUTER_LOG",
        "state_env": "AGENTROUTER_STATE",
    },
    "anyrouter": {
        "script": "anyrouter_signin.py",
        "label": "Any Router",
        "accounts_env": "ANYROUTER_ACCOUNTS_JSON",
        "base_url_env": "ANYROUTER_BASE_URL",
        "log_env": "ANYROUTER_LOG",
        "state_env": "ANYROUTER_STATE",
    },
}

VALID_MODES = ("auto", "silent", "diagnose")


class ConfigError(Exception):
    """配置缺失或非法。"""


def bjt_now() -> str:
    return datetime.now(BEIJING_TZ).strftime("%Y-%m-%d %H:%M:%S")


@dataclass
class SiteConfig:
    type: str
    enabled: bool = True
    accounts: list[dict[str, Any]] = field(default_factory=list)
    base_url: str = ""

    @property
    def label(self) -> str:
        return SITES.get(self.type, {}).get("label", self.type)


@dataclass
class SiteResult:
    """单个站点的执行结果。"""

    type: str
    label: str
    status: str = "unknown"   # ok / skipped / failed
    result_code: str = ""
    report: str = ""
    balance_usd: float = 0.0
    awarded_usd: float = 0.0
    checked_in: bool = False
    exit_code: int = 0
    detail: str = ""


def load_config(path: Path | None = None) -> list[SiteConfig]:
    """读取 ``config.json``，返回站点列表。

    支持两种结构：

    多站点（推荐）::

        {"sites": [{"type": "agentrouter", "accounts": [...]},
                   {"type": "anyrouter", "accounts": [...]}]}

    旧单站结构（兼容，仅作用于 AgentRouter）::

        {"accounts": [{"username": "...", "password": "..."}]}
    """

    path = path or Path(os.environ.get("CHECKIN_CONFIG") or DEFAULT_CONFIG_PATH)
    if not path.exists():
        raise ConfigError(
            f"找不到配置文件 {path}：请复制 config.example.json 为 config.json 并填写账号"
        )
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise ConfigError(f"{path} 不是合法 JSON：{exc}") from exc
    if not isinstance(raw, dict):
        raise ConfigError(f"{path} 的顶层必须是对象")

    sites: list[SiteConfig] = []

    if isinstance(raw.get("sites"), list):
        for index, item in enumerate(raw["sites"], start=1):
            if not isinstance(item, dict):
                raise ConfigError(f"sites 第 {index} 项不是对象")
            site_type = str(item.get("type") or "").strip()
            if site_type not in SITES:
                raise ConfigError(
                    f"sites 第 {index} 项的 type={site_type!r} 未注册。"
                    f"已支持：{', '.join(SITES)}"
                )
            accounts = item.get("accounts")
            if accounts is not None and not isinstance(accounts, list):
                raise ConfigError(f"{site_type} 的 accounts 必须是数组")
            enabled_raw = item.get("enabled", True)
            if not isinstance(enabled_raw, bool):
                # 写成 "false" 字符串时 bool("false") 是 True，会静默把站点跑起来。
                raise ConfigError(
                    f"{site_type} 的 enabled 必须是 true 或 false（当前 {enabled_raw!r}）"
                )
            sites.append(
                SiteConfig(
                    type=site_type,
                    enabled=enabled_raw,
                    accounts=accounts or [],
                    base_url=str(item.get("base_url") or "").strip(),
                )
            )
    elif isinstance(raw.get("accounts"), list):
        # 旧结构：只可能是 AgentRouter。这样老的 config.json 不用改也能跑。
        sites.append(SiteConfig(type="agentrouter", accounts=raw["accounts"]))
    else:
        raise ConfigError(
            "配置里既没有 sites 也没有 accounts：请参考 config.example.json"
        )

    if not sites:
        raise ConfigError("sites 是空数组：至少配置一个站点")

    # 同一站点配两次会共用同一份状态文件，后者覆盖前者，等于静默少跑一个。
    seen: set[str] = set()
    for site in sites:
        if site.type in seen:
            raise ConfigError(
                f"站点 {site.type} 重复配置：每个站点只能出现一次（状态与日志按站点共用）"
            )
        seen.add(site.type)
        if site.enabled and not site.accounts:
            raise ConfigError(f"{site.type} 已启用但没有配置 accounts")

    if not any(site.enabled for site in sites):
        raise ConfigError("所有站点都是 enabled=false，没有可执行的任务")

    return sites


def build_env(site: SiteConfig) -> dict[str, str]:
    """给子进程准备环境变量：账号、站点地址、日志与状态文件路径。"""

    meta = SITES[site.type]
    env = os.environ.copy()

    # 账号 JSON 注入。两个站点的脚本都把它排在配置文件之前，优先级最高。
    env[meta["accounts_env"]] = json.dumps(site.accounts, ensure_ascii=False)
    if site.base_url:
        env[meta["base_url_env"]] = site.base_url

    LOG_DIR.mkdir(parents=True, exist_ok=True)
    env[meta["log_env"]] = str(LOG_DIR / f"{site.type}.log")
    env[meta["state_env"]] = str(LOG_DIR / f"{site.type}.state")
    return env


def read_log_lines(path: Path) -> int:
    """日志行数。用来判断子进程这次到底有没有真的跑一趟。"""

    try:
        with path.open("rb") as handle:
            return sum(1 for _ in handle)
    except OSError:
        return 0


def read_last_json(path: Path, from_line: int) -> dict[str, Any]:
    """读取日志中 ``from_line`` 之后的第一条记录，解析成 dict。"""

    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return {}
    for line in lines[from_line:]:
        line = line.strip()
        if not line:
            continue
        # silent 模式的行格式：[时间] {json}
        payload = line.split("] ", 1)[-1] if line.startswith("[") else line
        try:
            data = json.loads(payload)
        except ValueError:
            continue
        if isinstance(data, dict):
            return data
    return {}


def run_site(site: SiteConfig, mode: str, timeout: int = SITE_TIMEOUT_SECONDS) -> SiteResult:
    """跑一个站点的脚本，把结果收敛成 SiteResult。"""

    meta = SITES[site.type]
    result = SiteResult(type=site.type, label=site.label)
    script = SCRIPT_DIR / meta["script"]
    if not script.exists():
        result.status = "failed"
        result.detail = f"找不到站点脚本：{meta['script']}"
        return result

    env = build_env(site)
    log_path = Path(env[meta["log_env"]])
    lines_before = read_log_lines(log_path)

    started = time.monotonic()
    try:
        completed = subprocess.run(
            [sys.executable, str(script), mode],
            cwd=str(SCRIPT_DIR),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
        stdout = (completed.stdout or "").strip()
        stderr = (completed.stderr or "").strip()
        result.exit_code = completed.returncode
    except subprocess.TimeoutExpired:
        result.status = "failed"
        result.detail = f"子进程超时（>{timeout} 秒）"
        return result
    except OSError as exc:
        result.status = "failed"
        result.detail = f"无法启动子进程：{exc}"
        return result
    elapsed = time.monotonic() - started

    # 站点脚本自己在 silent 模式下写日志；auto/diagnose 打到 stdout。
    payload: dict[str, Any] = {}
    if mode == "silent":
        payload = read_last_json(log_path, lines_before)
    else:
        for line in reversed(stdout.splitlines()):
            line = line.strip()
            if line.startswith("{"):
                try:
                    payload = json.loads(line)
                except ValueError:
                    continue
                break

    if payload:
        result.result_code = str(payload.get("result") or "")
        result.report = str(payload.get("report") or "")
        accounts = payload.get("accounts")
        if isinstance(accounts, list):
            result.checked_in = all(
                not a.get("error") and a.get("checked_in") for a in accounts
            )
            result.balance_usd = round(
                float(sum(float(a.get("balance_usd") or 0) for a in accounts)), 2
            )
            # 本次实际发放的额度：只有真签成才会有，字段名各站点略有不同。
            awarded = payload.get("total_awarded_usd")
            if awarded is None:
                awarded = sum(float(a.get("quota_awarded_usd") or 0) for a in accounts)
            result.awarded_usd = round(float(awarded or 0), 2)
    elif mode == "silent" and result.exit_code == 0:
        # 没有任何新记录但退出码为 0：站点脚本判定「今天已了结」直接跳过了。
        result.status = "skipped"
        result.result_code = "OK"
        result.report = "今日已了结，跳过（未联网）"
        return result

    if result.exit_code == 0 and result.result_code in ("OK", ""):
        result.status = "ok"
    elif result.exit_code == 1 and result.result_code == "PARTIAL":
        # 站内多账号部分成功：既不是全好也不是全坏，单独归一类，
        # 否则一个账号失败就会让整个站点在汇总里显示成「失败」。
        result.status = "partial"
        result.detail = result.report[:160]
    else:
        result.status = "failed"
        if not result.report:
            tail = stderr.splitlines()[-1] if stderr else ""
            result.detail = (tail or f"退出码 {result.exit_code}")[:200]

    if mode != "silent" and stdout and not os.environ.get("CHECKIN_QUIET"):
        print(f"\n── {site.label} ──")
        print(stdout if result.status != "failed" else f"{stdout}\n{stderr}".strip())
    if result.status == "failed":
        print(f"[{bjt_now()}] {site.label} 用时 {elapsed:.1f}s 失败：{result.detail}",
              file=sys.stderr)
    return result


def summarize(results: list[SiteResult], mode: str) -> tuple[str, str, int]:
    """汇总：返回 (结果码, 一句话报告, 退出码)。"""

    ok = [r for r in results if r.status in ("ok", "skipped")]
    partial = [r for r in results if r.status == "partial"]
    failed = [r for r in results if r.status == "failed"]
    done = ok + partial
    total_balance = round(sum(r.balance_usd for r in done), 2)
    total_awarded = round(sum(r.awarded_usd for r in done), 2)

    def describe(items: list[SiteResult], limit: int = 3) -> str:
        names = "、".join(f"{r.label}（{r.detail or r.report}）" for r in items[:limit])
        if len(items) > limit:
            names += f" 等 {len(items)} 个"
        return names

    if mode == "diagnose":
        # 探测模式不查余额、不签到，汇报可达性，别套用签到那套措辞。
        if not failed:
            return "OK", f"{len(ok)}/{len(results)} 个站点全部可达", 0
        names = describe(failed)
        if ok:
            return "PARTIAL", f"{len(ok)}/{len(results)} 个站点可达，异常：{names}", 1
        return "FAIL", f"全部站点不可达：{names}", 2

    if not failed and not partial:
        if total_awarded:
            report = (
                f"{len(done)} 个站点全部完成，本次获得 ${total_awarded:,.2f}，"
                f"总余额 ${total_balance:,.2f}"
            )
        else:
            # 跳过时站点脚本不联网，拿不到余额；别报成 $0.00，那会被误读成额度清零。
            report = (
                f"{len(done)} 个站点今日均已了结，总余额 ${total_balance:,.2f}"
                if total_balance
                else f"{len(done)} 个站点今日均已了结"
            )
        return "OK", report, 0

    if not failed:
        # 没有整站失败，但有站点只签上了一部分账号。
        return "PARTIAL", f"{len(done)}/{len(results)} 个站点完成，部分账号失败：{describe(partial)}", 1

    names = describe(failed + partial)
    if done:
        return "PARTIAL", f"{len(done)}/{len(results)} 个站点完成，失败：{names}", 1
    return "FAIL", f"全部站点失败：{names}", 2


def emit_summary(results: list[SiteResult], mode: str) -> int:
    code, report, exit_code = summarize(results, mode)
    payload = {
        "time": bjt_now(),
        "result": code,
        "report": report,
        "total_balance_usd": round(sum(r.balance_usd for r in results if r.status != "failed"), 2),
        "total_awarded_usd": round(sum(r.awarded_usd for r in results if r.status != "failed"), 2),
        "sites": [
            {
                "type": r.type,
                "label": r.label,
                "status": r.status,
                "result": r.result_code,
                "report": r.report,
                "balance_usd": r.balance_usd,
                "awarded_usd": r.awarded_usd,
                "checked_in": r.checked_in,
                "exit_code": r.exit_code,
                "detail": r.detail,
            }
            for r in results
        ],
    }
    line = json.dumps(payload, ensure_ascii=False)

    if mode == "silent":
        try:
            LOG_DIR.mkdir(parents=True, exist_ok=True)
            with SUMMARY_LOG_PATH.open("a", encoding="utf-8") as handle:
                handle.write(f"[{payload['time']}] {line}\n")
        except OSError as exc:
            print(f"写入汇总日志失败：{exc}", file=sys.stderr)
    else:
        print("\n── 汇总 ──")
        print(line)
    return exit_code


def usage() -> str:
    names = ", ".join(SITES)
    return (
        "用法：python checkin.py [auto|silent|diagnose] [--site 站点]\n"
        "  auto      跑所有启用的站点，结果打到 stdout（默认，手动用）\n"
        "  silent    给定时任务用：各站点当天已了结就跳过，汇总写入 logs/checkin.log\n"
        "  diagnose  只探各站点可达性，不碰账号\n"
        f"  --site    只跑指定站点，可选：{names}\n"
    )


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)

    for stream in (sys.stdout, sys.stderr):
        if stream is not None and hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (ValueError, OSError):
                pass

    if args and args[0] in ("-h", "--help", "help"):
        print(usage())
        return 0

    only_site = ""
    if "--site" in args:
        index = args.index("--site")
        if index + 1 >= len(args):
            print("--site 后面要跟站点名\n\n" + usage(), file=sys.stderr)
            return 2
        only_site = args[index + 1]
        del args[index : index + 2]

    mode = args[0] if args else "auto"
    if mode not in VALID_MODES:
        print(f"未知命令：{mode}\n\n{usage()}", file=sys.stderr)
        return 2
    if only_site and only_site not in SITES:
        print(f"未注册的站点：{only_site}。可选：{', '.join(SITES)}", file=sys.stderr)
        return 2

    try:
        sites = load_config()
    except ConfigError as exc:
        print(f"配置错误：{exc}", file=sys.stderr)
        if mode == "silent":
            try:
                LOG_DIR.mkdir(parents=True, exist_ok=True)
                with SUMMARY_LOG_PATH.open("a", encoding="utf-8") as handle:
                    handle.write(
                        f"[{bjt_now()}] "
                        + json.dumps(
                            {"time": bjt_now(), "result": "CONFIG_ERROR",
                             "report": f"配置错误：{exc}"},
                            ensure_ascii=False,
                        )
                        + "\n"
                    )
            except OSError:
                pass
        return 2

    selected = [
        s for s in sites
        if s.enabled and (not only_site or s.type == only_site)
    ]
    if not selected:
        print("没有可执行的站点（检查 enabled 或 --site 参数）", file=sys.stderr)
        return 2

    if mode != "silent":
        print(f"多站点签到 · {len(selected)} 个站点："
              + "、".join(s.label for s in selected))

    deadline = time.monotonic() + TOTAL_TIMEOUT_SECONDS
    results: list[SiteResult] = []
    try:
        for site in selected:
            remaining = deadline - time.monotonic()
            if remaining < 10:
                skipped = SiteResult(
                    type=site.type,
                    label=site.label,
                    status="failed",
                    detail="本轮总时间预算已耗尽，该站点未执行",
                )
                results.append(skipped)
                print(
                    f"[{bjt_now()}] {site.label} 未执行：本轮总预算 {TOTAL_TIMEOUT_SECONDS}s 已耗尽",
                    file=sys.stderr,
                )
                continue
            results.append(run_site(site, mode, min(SITE_TIMEOUT_SECONDS, int(remaining))))
    except KeyboardInterrupt:
        # 手动运行时按 Ctrl+C：说清楚哪些站点没跑，别甩一段 traceback。
        print("\n已中断：剩余站点未执行", file=sys.stderr)
        return 130
    return emit_summary(results, mode)


if __name__ == "__main__":
    sys.exit(main())
