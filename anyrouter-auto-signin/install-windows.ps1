#Requires -Version 5.1
<#
    Any Router 自动签到 · Windows 一键安装
    ------------------------------------------------------------------
    在本目录下执行：

        powershell -ExecutionPolicy Bypass -File .\install-windows.ps1

    指定起点时间 / 间隔：

        powershell -ExecutionPolicy Bypass -File .\install-windows.ps1 -StartTime 00:37 -IntervalMinutes 30

    它会建好一个计划任务（pythonw.exe 静默运行，不弹窗）：

        AnyRouterAutoSignin    每 30 分钟跑一次

    每 30 分钟跑一次不等于每 30 分钟签一次：脚本在 silent 模式下会读
    anyrouter.state，当天已签成的账号直接跳过、连站点都不碰。只有还没签成时
    才真的请求——等于「失败自动重试，成功就歇着」。

    之所以这么绕，是因为 Windows 计划任务不按退出码重试：RestartCount 只管
    「任务起不来」，跑完返回失败它不管。

    卸载：
        Unregister-ScheduledTask -TaskName "AnyRouterAutoSignin" -Confirm:$false
#>

param(
    [string]$StartTime = ("00:{0:D2}" -f (Get-Random -Minimum 0 -Maximum 60)),
    [int]$IntervalMinutes = 30
)

$ErrorActionPreference = "Stop"

$TaskName = "AnyRouterAutoSignin"
$ManualPythonw = ""   # 自动探测失败时，填完整路径，例如 C:\Python313\pythonw.exe
$ManualScript  = ""   # 例如 E:\AgentRouter\anyrouter-auto-signin\anyrouter_signin.py

function Resolve-Pythonw {
    if ($ManualPythonw) {
        if (-not (Test-Path -LiteralPath $ManualPythonw)) {
            throw "`$ManualPythonw 指向的文件不存在：$ManualPythonw"
        }
        return $ManualPythonw
    }
    $py = Get-Command py.exe -ErrorAction SilentlyContinue
    if ($py) {
        $probe = & $py.Source -3 -c "import os,sys;print(os.path.join(sys.base_prefix,'pythonw.exe'))" 2>$null
        if ($probe) {
            $candidate = $probe.Trim()
            if ($candidate -and (Test-Path -LiteralPath $candidate)) { return $candidate }
        }
    }
    $cmd = Get-Command pythonw.exe -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    $cmd = Get-Command python.exe -ErrorAction SilentlyContinue
    if ($cmd) {
        $candidate = Join-Path (Split-Path -Parent $cmd.Source) "pythonw.exe"
        if (Test-Path -LiteralPath $candidate) { return $candidate }
    }
    return $null
}

Write-Host ""
Write-Host "Any Router 自动签到 · 安装程序" -ForegroundColor Cyan
Write-Host "----------------------------------------------------------------" -ForegroundColor DarkGray

if ($ManualScript) {
    if (-not (Test-Path -LiteralPath $ManualScript)) {
        throw "`$ManualScript 指向的文件不存在：$ManualScript"
    }
    $ScriptPath = $ManualScript
} else {
    $ScriptPath = Join-Path $PSScriptRoot "anyrouter_signin.py"
}
if (-not (Test-Path -LiteralPath $ScriptPath)) {
    throw "找不到 anyrouter_signin.py（预期位置：$ScriptPath）"
}
Write-Host "[1/4] 脚本位置：" -NoNewline
Write-Host $ScriptPath -ForegroundColor Green

$ConfigPath = Join-Path (Split-Path -Parent $ScriptPath) "config.json"
if (Test-Path -LiteralPath $ConfigPath) {
    Write-Host "[2/4] 配置文件：" -NoNewline
    Write-Host $ConfigPath -ForegroundColor Green
} else {
    Write-Host "[2/4] 未找到 config.json" -ForegroundColor Yellow
    Write-Host "      先执行：Copy-Item config.example.json config.json" -ForegroundColor DarkGray
    Write-Host "      再填入 token 或 邮箱 + 密码，然后重跑本脚本。" -ForegroundColor Yellow
    exit 1
}

$Pythonw = Resolve-Pythonw
if (-not $Pythonw) {
    Write-Host "没有找到 pythonw.exe。请装 Python 3，或在脚本顶部填 `$ManualPythonw。" -ForegroundColor Red
    exit 1
}
Write-Host "[3/4] Pythonw：" -NoNewline
Write-Host $Pythonw -ForegroundColor Green

$Python = Join-Path (Split-Path -Parent $Pythonw) "python.exe"
if (Test-Path -LiteralPath $Python) {
    $prevPreference = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    & $Python -c "import requests" 2>$null | Out-Null
    $requestsReady = ($LASTEXITCODE -eq 0)
    $ErrorActionPreference = $prevPreference
    if (-not $requestsReady) {
        Write-Host "缺少依赖 requests。请执行：" -ForegroundColor Red
        Write-Host "    & `"$Python`" -m pip install requests" -ForegroundColor DarkGray
        exit 1
    }
    Write-Host "      依赖检查通过（requests 可用）" -ForegroundColor DarkGray
}

$action = New-ScheduledTaskAction `
    -Execute $Pythonw `
    -Argument "`"$ScriptPath`" silent" `
    -WorkingDirectory (Split-Path -Parent $ScriptPath)

$settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -StartWhenAvailable `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 10)

if ($StartTime -notmatch '^([01]\d|2[0-3]):[0-5]\d$') {
    throw "时间格式不对：'$StartTime'，请用 HH:mm，例如 00:37。"
}
if ($IntervalMinutes -lt 5 -or $IntervalMinutes -gt 720) {
    throw "-IntervalMinutes 应在 5~720 之间（当前 $IntervalMinutes）。"
}

# 每日触发器 + 嫁接过来的重复间隔：PowerShell 5.1 的 New-ScheduledTaskTrigger
# 不能一次同时给出这两者。
$trigger = New-ScheduledTaskTrigger -Daily -At $StartTime
$repeat  = New-ScheduledTaskTrigger -Once -At $StartTime `
    -RepetitionInterval (New-TimeSpan -Minutes $IntervalMinutes) `
    -RepetitionDuration (New-TimeSpan -Hours 23 -Minutes 55)
$trigger.Repetition = $repeat.Repetition

Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings -Force | Out-Null

Write-Host "[4/4] 计划任务已注册" -ForegroundColor Green
Write-Host ""
$task = Get-ScheduledTask -TaskName $TaskName
$info = Get-ScheduledTaskInfo -TaskName $TaskName
$next = if ($info.NextRunTime) { $info.NextRunTime } else { "-" }
Write-Host ("  {0,-24} {1,-10} 下次运行：{2}" -f $task.TaskName, $task.State, $next)
Write-Host ""
Write-Host ("每 {0} 分钟跑一次（起点 {1}）；已签成的账号当天会被状态文件跳过。" -f $IntervalMinutes, $StartTime) -ForegroundColor Cyan
Write-Host "查看日志： Get-Content anyrouter.log -Tail 5" -ForegroundColor DarkGray
Write-Host "手动验证： python anyrouter_signin.py auto" -ForegroundColor DarkGray
Write-Host "只探站点： python anyrouter_signin.py diagnose" -ForegroundColor DarkGray
Write-Host "卸载    ： Unregister-ScheduledTask -TaskName `"$TaskName`" -Confirm:`$false" -ForegroundColor DarkGray
Write-Host ""
