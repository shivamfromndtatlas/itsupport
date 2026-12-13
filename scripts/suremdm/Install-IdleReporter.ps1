<#
Install the keyboard/mouse idle reporter on a Windows laptop - for a SureMDM
"Run Script" job.

How to use
  1. On the portal server, set DEVICE_ACTIVITY_TOKEN in the backend .env to a
     long random value and restart the backend.
  2. Change the settings below: the portal address the laptops can reach, and
     the same token.
  3. SureMDM console > Jobs > New Job > Windows > Run Script: paste this whole
     file in, save the job.
  4. Push the job from the IT Support portal (Sure MDM > Deploy Software) to
     the laptops to track.
  To remove it from a laptop, push the same script with $Uninstall = $true.

What it does
  * Writes the reporter to C:\ProgramData\CompanyIdleReporter\.
  * Registers a scheduled task that runs in the signed-in user's session every
    few minutes (and at sign-in), reads how long ago the last keyboard or
    mouse input was (Windows GetLastInputInfo) and posts it to the portal.
    Only the idle time, the Windows user name, the serial number and the
    computer name are sent: never keystrokes, screen contents or apps.
  * Runs hidden: no window flashes up for the user.

Runs as SYSTEM (SureMDM's default for Windows scripts). Exits 0 on success,
1 on failure, so the job status in SureMDM shows the result.
#>

# ---- Settings ---------------------------------------------------------------
$PortalUrl       = 'https://itsupport.example.com'  # portal address the laptops can reach
$Token           = 'paste-DEVICE_ACTIVITY_TOKEN-here'
$IntervalMinutes = 5        # how often to report (1-30)
$Uninstall       = $false   # $true = remove the reporter from this laptop
# -----------------------------------------------------------------------------

$ErrorActionPreference = 'Stop'
$TaskName = 'CompanyIdleReporter'
$Folder = Join-Path $env:ProgramData 'CompanyIdleReporter'

# The reporter itself: runs as the signed-in user, so GetLastInputInfo sees
# that user's keyboard and mouse (it would see nothing when run as SYSTEM).
$Reporter = @'
$ErrorActionPreference = 'Stop'
$config = Get-Content -Raw -LiteralPath (Join-Path $PSScriptRoot 'config.json') | ConvertFrom-Json
Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
public static class CompanyIdle {
    [StructLayout(LayoutKind.Sequential)]
    public struct LASTINPUTINFO { public uint cbSize; public uint dwTime; }
    [DllImport("user32.dll")]
    static extern bool GetLastInputInfo(ref LASTINPUTINFO info);
    public static long IdleSeconds() {
        LASTINPUTINFO info = new LASTINPUTINFO();
        info.cbSize = (uint)Marshal.SizeOf(typeof(LASTINPUTINFO));
        if (!GetLastInputInfo(ref info)) return -1;
        // Both values are milliseconds since boot and wrap together every ~49.7 days.
        return unchecked((uint)Environment.TickCount - info.dwTime) / 1000;
    }
}
"@
$idle = [CompanyIdle]::IdleSeconds()
if ($idle -lt 0) { exit 1 }
$body = @{
    serial_number = $config.SerialNumber
    device_name   = $env:COMPUTERNAME
    windows_user  = "$env:USERDOMAIN\$env:USERNAME"
    idle_seconds  = [int][Math]::Min($idle, 604800)
} | ConvertTo-Json -Compress
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
Invoke-RestMethod -Method Post -Uri $config.Endpoint -Body $body -ContentType 'application/json' `
    -Headers @{ 'X-Device-Token' = $config.Token } -TimeoutSec 20 -UseBasicParsing | Out-Null
'@

# Starts PowerShell with no window (powershell -WindowStyle Hidden still flashes one).
$Launcher = @'
Set shell = CreateObject("WScript.Shell")
shell.Run "powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File ""C:\ProgramData\CompanyIdleReporter\Report-Idle.ps1""", 0, False
'@

try {
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue

    if ($Uninstall) {
        if (Test-Path $Folder) { Remove-Item -LiteralPath $Folder -Recurse -Force }
        Write-Output 'Idle reporter removed.'
        exit 0
    }

    if ($PortalUrl -notmatch '^https?://' -or $PortalUrl -like '*example.com*') { throw 'Set $PortalUrl to the portal address.' }
    if (-not $Token -or $Token -like 'paste-*') { throw 'Set $Token to the portal''s DEVICE_ACTIVITY_TOKEN.' }
    $interval = [Math]::Max(1, [Math]::Min(30, [int]$IntervalMinutes))

    New-Item -ItemType Directory -Path $Folder -Force | Out-Null
    $serial = (Get-CimInstance -ClassName Win32_BIOS).SerialNumber
    $config = @{
        Endpoint     = $PortalUrl.TrimEnd('/') + '/api/integrations/device-activity/'
        Token        = $Token
        SerialNumber = "$serial".Trim()
    } | ConvertTo-Json
    Set-Content -LiteralPath (Join-Path $Folder 'config.json') -Value $config -Encoding UTF8
    Set-Content -LiteralPath (Join-Path $Folder 'Report-Idle.ps1') -Value $Reporter -Encoding UTF8
    Set-Content -LiteralPath (Join-Path $Folder 'Run-Hidden.vbs') -Value $Launcher -Encoding ASCII
    # Users may read and run the files but not change them (SYSTEM and Administrators keep full control).
    icacls $Folder /inheritance:r /grant:r '*S-1-5-18:(OI)(CI)F' '*S-1-5-32-544:(OI)(CI)F' '*S-1-5-32-545:(OI)(CI)RX' | Out-Null

    # Runs in each signed-in user's session (Users group), at sign-in and every $interval minutes.
    $usersGroup = ([Security.Principal.SecurityIdentifier]'S-1-5-32-545').Translate([Security.Principal.NTAccount]).Value
    $action = New-ScheduledTaskAction -Execute 'wscript.exe' -Argument "//B //Nologo `"$Folder\Run-Hidden.vbs`""
    $repeat = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) `
        -RepetitionInterval (New-TimeSpan -Minutes $interval) -RepetitionDuration (New-TimeSpan -Days 3650)
    $logon = New-ScheduledTaskTrigger -AtLogOn
    $principal = New-ScheduledTaskPrincipal -GroupId $usersGroup -RunLevel Limited
    $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
        -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 2) -StartWhenAvailable
    Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger @($repeat, $logon) `
        -Principal $principal -Settings $settings -Description 'Reports keyboard/mouse idle time to the IT Support portal.' | Out-Null

    Write-Output "Idle reporter installed (serial $serial, every $interval min, to $PortalUrl)."
    exit 0
}
catch {
    Write-Output "Idle reporter install failed: $($_.Exception.Message)"
    exit 1
}
