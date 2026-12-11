#Requires -Version 5.1
<#
    多站点自动签到 · Windows 一键安装
    ------------------------------------------------------------------
    在本目录下执行：

        powershell -ExecutionPolicy Bypass -File .\install-windows.ps1

    指定起点时间 / 间隔：

        powershell -ExecutionPolicy Bypass -File .\install-windows.ps1 -StartTime 00:37 -IntervalMinutes 30

    只注册**一个**计划任务，它跑统一入口、依次完成所有已启用站点（用 pythonw.exe
    静默运行，不弹窗口）：

        AutoCheckin    每 30 分钟跑一次 checkin.py silent

    每 30 分钟跑一次不等于每 30 分钟签一遍：各站点脚本在 silent 模式下会读自己的
    状态文件，当天已了结就跳过、连站点都不碰。只有还没签成才真的请求——等于
    「失败自动重试，成功就歇着」。

    之所以这么绕，是因为 Windows 计划任务不按退出码重试：RestartCount 只管
    「任务起不来」，跑完返回失败它不管。

    不指定起点时间时，脚本会随机挑一分钟，不同用户天然错峰。

    升级说明：早期版本装过 AgentRouterAutoSignin / AnyRouterAutoSignin 两个任务，
    本脚本注册新任务后会顺手清理它们，避免同一天被签两遍。

    卸载：
        Unregister-ScheduledTask -TaskName "AutoCheckin" -Confirm:$false
#>

param(
    [string]$StartTime = ("00:{0:D2}" -f (Get-Random -Minimum 0 -Maximum 60)),
    [int]$IntervalMinutes = 30
)

$ErrorActionPreference = "Stop"

# ---------------------------------------------------------------- 手动覆盖
# 自动探测失败时，把下面两项填成完整路径再重跑本脚本。
# 注意：这两项默认是空串，必须判空之后再 Test-Path，
# 否则 PowerShell 5.1 会崩在 Test-Path 的参数校验上。
$ManualPythonw = ""   # 例如 C:\Python313\pythonw.exe
$ManualScript  = ""   # 例如 E:\tools\agentrouter-auto-signin\checkin.py

$TaskName = "AutoCheckin"
# 旧版本的两个分站任务，注册新任务后顺手清掉。
$LegacyTasks = @("AgentRouterAutoSignin", "AnyRouterAutoSignin", "AgentRouterRetrySignin")

function Resolve-Pythonw {
    if ($ManualPythonw) {
        if (-not (Test-Path -LiteralPath $ManualPythonw)) {
            throw "`$ManualPythonw 指向的文件不存在：$ManualPythonw"
        }
        return $ManualPythonw
    }

    # 1) 优先问 py 启动器，它知道真实的安装位置
    $py = Get-Command py.exe -ErrorAction SilentlyContinue
    if ($py) {
        $probe = & $py.Source -3 -c "import os,sys;print(os.path.join(sys.base_prefix,'pythonw.exe'))" 2>$null
        if ($probe) {
            $candidate = $probe.Trim()
            if ($candidate -and (Test-Path -LiteralPath $candidate)) { return $candidate }
        }
    }

    # 2) PATH 里直接有 pythonw.exe
    $cmd = Get-Command pythonw.exe -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }

    # 3) PATH 里有 python.exe，同目录应该有 pythonw.exe
    $cmd = Get-Command python.exe -ErrorAction SilentlyContinue
    if ($cmd) {
        $candidate = Join-Path (Split-Path -Parent $cmd.Source) "pythonw.exe"
        if (Test-Path -LiteralPath $candidate) { return $candidate }
    }

    return $null
}

Write-Host ""
Write-Host "多站点自动签到 · 安装程序" -ForegroundColor Cyan
Write-Host "----------------------------------------------------------------" -ForegroundColor DarkGray

# ---------------------------------------------------------------- 定位入口
if ($ManualScript) {
    if (-not (Test-Path -LiteralPath $ManualScript)) {
        throw "`$ManualScript 指向的文件不存在：$ManualScript"
    }
    $ScriptPath = $ManualScript
} else {
    $ScriptPath = Join-Path $PSScriptRoot "checkin.py"
}

if (-not (Test-Path -LiteralPath $ScriptPath)) {
    throw "找不到 checkin.py（预期位置：$ScriptPath）。请把本脚本放在仓库目录下执行，或设置 `$ManualScript。"
}
Write-Host "[1/4] 统一入口：" -NoNewline
Write-Host $ScriptPath -ForegroundColor Green

# ---------------------------------------------------------------- 检查配置
$RepoRoot = Split-Path -Parent $ScriptPath
$ConfigPath = Join-Path $RepoRoot "config.json"
if (Test-Path -LiteralPath $ConfigPath) {
    Write-Host "[2/4] 配置文件：" -NoNewline
    Write-Host $ConfigPath -ForegroundColor Green
} else {
    Write-Host "[2/4] 未找到 config.json" -ForegroundColor Yellow
    Write-Host "      请先复制 config.example.json 为 config.json，按站点填好账号后再重跑本脚本。" -ForegroundColor Yellow
    Write-Host "      命令：Copy-Item config.example.json config.json" -ForegroundColor DarkGray
    exit 1
}

# ---------------------------------------------------------------- 定位 Python
$Pythonw = Resolve-Pythonw
if (-not $Pythonw) {
    Write-Host ""
    Write-Host "没有找到 pythonw.exe。" -ForegroundColor Red
    Write-Host "请先安装 Python 3（安装时勾选 Add python.exe to PATH），" -ForegroundColor Yellow
    Write-Host "或编辑本脚本顶部的 `$ManualPythonw 填成完整路径后重跑。" -ForegroundColor Yellow
    exit 1
}
Write-Host "[3/4] Pythonw：" -NoNewline
Write-Host $Pythonw -ForegroundColor Green

# ---------------------------------------------------------------- 检查依赖
$Python = Join-Path (Split-Path -Parent $Pythonw) "python.exe"
if (Test-Path -LiteralPath $Python) {
    # 原生命令往 stderr 写内容时，配合全局 Stop 策略在部分 PowerShell 版本上
    # 会被引擎当成错误抛出，这里临时降为 Continue，只信任退出码。
    $prevPreference = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    & $Python -c "import requests" 2>$null | Out-Null
    $requestsReady = ($LASTEXITCODE -eq 0)
    $ErrorActionPreference = $prevPreference

    if (-not $requestsReady) {
        Write-Host ""
        Write-Host "缺少依赖 requests。" -ForegroundColor Red
        Write-Host "请先在仓库目录执行：" -ForegroundColor Yellow
        Write-Host "    & `"$Python`" -m pip install -r requirements.txt" -ForegroundColor DarkGray
        Write-Host "装好后重跑本脚本。" -ForegroundColor Yellow
        exit 1
    }
    Write-Host "      依赖检查通过（requests 可用）" -ForegroundColor DarkGray
}

# ---------------------------------------------------------------- 注册任务
$action = New-ScheduledTaskAction `
    -Execute $Pythonw `
    -Argument "`"$ScriptPath`" silent" `
    -WorkingDirectory $RepoRoot

$settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -StartWhenAvailable `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 15)

# StartWhenAvailable：关机错过的任务会在下次开机后补跑。
if ($StartTime -notmatch '^([01]\d|2[0-3]):[0-5]\d$') {
    throw "时间格式不对：'$StartTime'。请用 24 小时制 HH:mm，例如 00:37。"
}
if ($IntervalMinutes -lt 5 -or $IntervalMinutes -gt 720) {
    throw "-IntervalMinutes 应在 5~720 之间（当前 $IntervalMinutes）。"
}

# 每日触发 + 重复间隔：New-ScheduledTaskTrigger 不能一次同时给出这两者，
# 所以先单独造一个带 Repetition 的「一次性」触发器，再把它的 Repetition
# 嫁接到每日触发器上。这是 PowerShell 5.1 下可用的写法。
$trigger = New-ScheduledTaskTrigger -Daily -At $StartTime
$repeat  = New-ScheduledTaskTrigger -Once -At $StartTime `
    -RepetitionInterval (New-TimeSpan -Minutes $IntervalMinutes) `
    -RepetitionDuration (New-TimeSpan -Hours 23 -Minutes 55)
$trigger.Repetition = $repeat.Repetition

Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings -Force | Out-Null

# 清理旧版分站任务，避免同一天被签两遍。
$cleaned = @()
foreach ($legacy in $LegacyTasks) {
    if (Get-ScheduledTask -TaskName $legacy -ErrorAction SilentlyContinue) {
        Unregister-ScheduledTask -TaskName $legacy -Confirm:$false
        $cleaned += $legacy
    }
}

Write-Host "[4/4] 计划任务已注册" -ForegroundColor Green
if ($cleaned.Count -gt 0) {
    Write-Host ("      已清理旧任务：" + ($cleaned -join "、")) -ForegroundColor DarkGray
}
Write-Host ""
Write-Host "任务清单" -ForegroundColor Cyan
Write-Host "----------------------------------------------------------------" -ForegroundColor DarkGray

$task = Get-ScheduledTask -TaskName $TaskName
$info = Get-ScheduledTaskInfo -TaskName $TaskName
$next = if ($info.NextRunTime) { $info.NextRunTime } else { "-" }
Write-Host ("  {0,-16} {1,-10} 下次运行：{2}" -f $task.TaskName, $task.State, $next)

Write-Host ""
Write-Host ("每 {0} 分钟跑一次（起点 {1}）。各站点当天已了结的部分会读到状态文件" -f $IntervalMinutes, $StartTime) -ForegroundColor Cyan
Write-Host "直接退出、连站点都不碰；只有还没签成时才真的请求——等于失败自动重试。" -ForegroundColor Cyan
Write-Host ""
Write-Host "任务开了「错过后尽快补跑」：关机错过的话，下次开机登录后会自动补上。" -ForegroundColor Cyan
Write-Host ""
Write-Host "查看日志" -ForegroundColor Cyan
Write-Host "  Get-Content logs\checkin.log -Tail 3      # 汇总，每行一条 JSON" -ForegroundColor DarkGray
Write-Host "  Get-Content logs\anyrouter.log -Tail 3    # 分站明细" -ForegroundColor DarkGray
Write-Host ""
Write-Host "先手动跑一次确认能签上（有输出，便于排查）：" -ForegroundColor Cyan
Write-Host "  python checkin.py auto" -ForegroundColor DarkGray
Write-Host "只确认站点可达：" -ForegroundColor Cyan
Write-Host "  python checkin.py diagnose" -ForegroundColor DarkGray
Write-Host "只跑某一个站点：" -ForegroundColor Cyan
Write-Host "  python checkin.py auto --site anyrouter" -ForegroundColor DarkGray
Write-Host ""
Write-Host "卸载" -ForegroundColor Cyan
Write-Host "  Unregister-ScheduledTask -TaskName `"$TaskName`" -Confirm:`$false" -ForegroundColor DarkGray
Write-Host ""
