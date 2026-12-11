$ErrorActionPreference = 'Stop'
$installer = $env:COVAS_UPDATE_INSTALLER
$ready = $env:COVAS_UPDATE_READY
$deadline = [Diagnostics.Stopwatch]::StartNew()

try {
    $parent = [Diagnostics.Process]::GetProcessById([int]$env:COVAS_UPDATE_PARENT)
    $null = $parent.Handle
    [IO.File]::WriteAllText($env:COVAS_UPDATE_STATUS, 'Opened the old app process')
    $processes = Get-CimInstance Win32_Process
    $oldPids = [Collections.Generic.HashSet[int]]::new()
    foreach ($id in ($env:COVAS_UPDATE_PIDS -split ',')) {
        if ($id) { $null = $oldPids.Add([int]$id) }
    }
    $null = $oldPids.Add($parent.Id)
    do {
        $count = $oldPids.Count
        foreach ($process in $processes) {
            # The detached launcher is itself a descendant of the old app.
            if ($process.ProcessId -ne $PID -and $oldPids.Contains([int]$process.ParentProcessId)) {
                $null = $oldPids.Add([int]$process.ProcessId)
            }
        }
    } while ($count -ne $oldPids.Count)

    $tracked = foreach ($id in $oldPids) {
        $process = Get-Process -Id $id -ErrorAction SilentlyContinue
        if ($process) {
            try { $null = $process.Handle; $process }
            catch { if (-not $process.HasExited) { throw } }
        }
    }
    [IO.File]::WriteAllText($ready, '')
    [IO.File]::WriteAllText($env:COVAS_UPDATE_STATUS, 'Waiting for the old app to exit')
    if (-not $parent.WaitForExit(60000)) { throw 'COVAS:NEXT did not close in time.' }

    $appName = [IO.Path]::GetFileNameWithoutExtension($env:COVAS_UPDATE_APP)
    $backendName = [IO.Path]::GetFileNameWithoutExtension($env:COVAS_UPDATE_BACKEND)
    do {
        $running = $tracked | Where-Object { -not $_.HasExited }
        $sameInstall = Get-Process -Name $appName, $backendName -ErrorAction SilentlyContinue |
            Where-Object { $_.Path -eq $env:COVAS_UPDATE_APP -or $_.Path -eq $env:COVAS_UPDATE_BACKEND }
        if (-not $running -and -not $sameInstall) { break }
        if ($deadline.Elapsed.TotalSeconds -ge 60) { throw 'Processes from the old version are still running.' }
        Start-Sleep -Milliseconds 250
    } while ($true)

    if ((Get-FileHash -LiteralPath $installer -Algorithm SHA256).Hash -ne $env:COVAS_UPDATE_DIGEST) {
        throw 'The downloaded installer failed verification.'
    }
    $result = Start-Process -FilePath $installer -PassThru
    if (-not $result) { throw 'Windows Installer could not be opened.' }
    $result.WaitForExit()
    if ($result.ExitCode -notin @(0, 1641, 3010)) {
        throw "Windows Installer did not complete successfully (exit code $($result.ExitCode))."
    }
} catch {
    if (-not (Test-Path -LiteralPath $ready)) {
        throw
    } else {
        Add-Type -AssemblyName System.Windows.Forms
        $message = "The COVAS:NEXT update could not be installed. The installer may have been blocked or quarantined, or the old app may still be running. Review Windows Security or your antivirus history and try the official release page manually.`n`n$($_.Exception.Message)`n`nOpen the release page?"
        $answer = [Windows.Forms.MessageBox]::Show($message, 'COVAS:NEXT Update', 'YesNo', 'Warning')
        if ($answer -eq 'Yes') {
            Start-Process 'https://github.com/RatherRude/Elite-Dangerous-AI-Integration/releases/latest'
        }
    }
} finally {
    if (Test-Path -LiteralPath $ready) {
        Remove-Item -LiteralPath (Split-Path -Parent $installer) -Recurse -Force -ErrorAction SilentlyContinue
    }
}
