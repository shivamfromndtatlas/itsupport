<#
Set the desktop wallpaper on a Windows laptop - for a SureMDM "Run Script" job.

How to use
  1. Put the image somewhere every laptop can download it from (a direct link
     to a .jpg or .png, e.g. a public file on your website or storage bucket).
  2. Change the three settings below.
  3. SureMDM console > Jobs > New Job > Windows > Run Script: paste this
     whole file in, save the job.
  4. Push the job from the IT Support portal (Sure MDM > Deploy Software) to
     one device, several, or a whole category.

What it does
  * Downloads the image to C:\ProgramData\CompanyWallpaper\.
  * Sets it as the wallpaper for every user profile on the laptop, and for new
    users who sign in later (default profile).
  * Applies it straight away for whoever is signed in.
  * Optional lock: users can no longer change the wallpaper.

Runs as SYSTEM (SureMDM's default for Windows scripts). Exits 0 on success,
1 on failure, so the job status in SureMDM shows the result.
#>

# ---- Settings ---------------------------------------------------------------
$ImageUrl       = 'https://example.com/wallpaper.jpg'  # direct link to the image
$LocalImagePath = ''        # or: an image already on the laptop (skips the download)
$Style          = 'Fill'    # Fill, Fit, Stretch, Center, Tile or Span
$LockWallpaper  = $false    # $true = users cannot change the wallpaper
# -----------------------------------------------------------------------------
# (The IT Support portal's "Set Wallpaper" fills these four lines in itself and
#  sends the script, with the image packed in, as one .cmd file that SureMDM
#  copies to the laptop and runs. See apps/integrations/wallpaper.py.)

$ErrorActionPreference = 'Stop'

$StyleValues = @{
    Fill    = @('10', '0')
    Fit     = @('6', '0')
    Stretch = @('2', '0')
    Center  = @('0', '0')
    Tile    = @('0', '1')
    Span    = @('22', '0')
}

function Set-UserWallpaper {
    param([string]$HiveRoot, [string]$ImagePath, [string]$WallpaperStyle, [string]$Tile, [bool]$Lock)

    $desktop = "$HiveRoot\Control Panel\Desktop"
    if (-not (Test-Path $desktop)) { New-Item -Path $desktop -Force | Out-Null }
    Set-ItemProperty -Path $desktop -Name Wallpaper -Value $ImagePath
    Set-ItemProperty -Path $desktop -Name WallpaperStyle -Value $WallpaperStyle
    Set-ItemProperty -Path $desktop -Name TileWallpaper -Value $Tile
    # Switch off Windows Spotlight / slideshow backgrounds, which would replace the picture.
    $wallpapers = "$HiveRoot\Software\Microsoft\Windows\CurrentVersion\Explorer\Wallpapers"
    if (-not (Test-Path $wallpapers)) { New-Item -Path $wallpapers -Force | Out-Null }
    Set-ItemProperty -Path $wallpapers -Name BackgroundType -Value 0 -Type DWord

    $policy = "$HiveRoot\Software\Microsoft\Windows\CurrentVersion\Policies\System"
    $activeDesktop = "$HiveRoot\Software\Microsoft\Windows\CurrentVersion\Policies\ActiveDesktop"
    if ($Lock) {
        New-Item -Path $policy -Force | Out-Null
        Set-ItemProperty -Path $policy -Name Wallpaper -Value $ImagePath
        Set-ItemProperty -Path $policy -Name WallpaperStyle -Value $WallpaperStyle
        New-Item -Path $activeDesktop -Force | Out-Null
        Set-ItemProperty -Path $activeDesktop -Name NoChangingWallPaper -Value 1 -Type DWord
    }
    elseif (Test-Path $policy) {
        # Undo an earlier lock set by this script (only if it points at our image).
        $current = (Get-ItemProperty -Path $policy -ErrorAction SilentlyContinue).Wallpaper
        if ($current -and $current -like "$env:ProgramData\CompanyWallpaper\*") {
            Remove-ItemProperty -Path $policy -Name Wallpaper, WallpaperStyle -ErrorAction SilentlyContinue
            Remove-ItemProperty -Path $activeDesktop -Name NoChangingWallPaper -ErrorAction SilentlyContinue
        }
    }
}

try {
    if (-not $StyleValues.ContainsKey($Style)) { throw "Unknown Style '$Style'." }
    $wallpaperStyle, $tile = $StyleValues[$Style]

    # 1. Get the image: already on the laptop, or download it.
    $folder = Join-Path $env:ProgramData 'CompanyWallpaper'
    New-Item -ItemType Directory -Path $folder -Force | Out-Null
    if ($LocalImagePath -and $env:WALLPAPER_PACKAGE) {
        # Portal package: the image is base64 text at the end of the .cmd file running this script.
        $packed = ([IO.File]::ReadAllText($env:WALLPAPER_PACKAGE) -split ('#IMAGE-' + 'DATA#'), 2)[1]
        if (-not $packed) { throw 'The wallpaper package has no image data.' }
        [IO.File]::WriteAllBytes($LocalImagePath, [Convert]::FromBase64String($packed.Trim()))
    }
    if ($LocalImagePath) {
        if (-not (Test-Path -LiteralPath $LocalImagePath)) { throw "Image not found at $LocalImagePath." }
        $imagePath = $LocalImagePath
    }
    else {
        $extension = [IO.Path]::GetExtension(([Uri]$ImageUrl).AbsolutePath)
        if ($extension -notin '.jpg', '.jpeg', '.png', '.bmp') { $extension = '.jpg' }
        $imagePath = Join-Path $folder "wallpaper$extension"
        $download = "$imagePath.download"

        [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
        Invoke-WebRequest -Uri $ImageUrl -OutFile $download -UseBasicParsing
        if ((Get-Item $download).Length -lt 1024) { throw 'The downloaded file is too small to be an image; check ImageUrl.' }
        Move-Item -Path $download -Destination $imagePath -Force
    }
    if ((Get-Item -LiteralPath $imagePath).Length -lt 1024) { throw "$imagePath is too small to be an image." }
    # Standard users need to read it (S-1-5-32-545 = Users).
    icacls $folder /grant '*S-1-5-32-545:(OI)(CI)RX' | Out-Null
    Write-Output "Using image $imagePath"

    # 2. Device-wide, locked wallpaper (honoured on Windows Enterprise/Education).
    $csp = 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\PersonalizationCSP'
    if ($LockWallpaper) {
        New-Item -Path $csp -Force | Out-Null
        Set-ItemProperty -Path $csp -Name DesktopImagePath -Value $imagePath
        Set-ItemProperty -Path $csp -Name DesktopImageUrl -Value $imagePath
        Set-ItemProperty -Path $csp -Name DesktopImageStatus -Value 1 -Type DWord
    }
    elseif (Test-Path $csp) {
        Remove-ItemProperty -Path $csp -Name DesktopImagePath, DesktopImageUrl, DesktopImageStatus -ErrorAction SilentlyContinue
    }

    # 3. Every user profile (works on Windows Pro too), including the default
    #    profile that new users are created from.
    #    S-1-5-21-* = local/domain accounts, S-1-12-1-* = Microsoft Entra ID accounts.
    $profiles = Get-ChildItem 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\ProfileList' |
        Where-Object { $_.PSChildName -match '^S-1-(5-21|12-1)-' } |
        ForEach-Object {
            [pscustomobject]@{
                Key  = $_.PSChildName
                Hive = Join-Path ($_.GetValue('ProfileImagePath')) 'NTUSER.DAT'
            }
        }
    $profiles = @($profiles) + [pscustomobject]@{ Key = 'CompanyWallpaperDefault'; Hive = "$env:SystemDrive\Users\Default\NTUSER.DAT" }

    $updated = 0
    foreach ($userProfile in $profiles) {
        $loadedHere = $false
        $root = "Registry::HKEY_USERS\$($userProfile.Key)"
        try {
            if (-not (Test-Path $root)) {
                if (-not (Test-Path $userProfile.Hive)) { continue }
                & reg.exe load "HKU\$($userProfile.Key)" $userProfile.Hive 2>&1 | Out-Null
                if ($LASTEXITCODE -ne 0) { Write-Output "Skipped $($userProfile.Key): profile hive is in use or unreadable."; continue }
                $loadedHere = $true
            }
            Set-UserWallpaper -HiveRoot $root -ImagePath $imagePath -WallpaperStyle $wallpaperStyle -Tile $tile -Lock $LockWallpaper
            $updated++
        }
        finally {
            if ($loadedHere) {
                [GC]::Collect()
                [GC]::WaitForPendingFinalizers()
                & reg.exe unload "HKU\$($userProfile.Key)" 2>&1 | Out-Null
            }
        }
    }
    Write-Output "Wallpaper set for $updated profile(s)."

    # 4. Apply now for whoever is signed in: a one-off scheduled task that runs
    #    in each signed-in user's session (SYSTEM cannot change their desktop).
    $refresh = @"
Add-Type -TypeDefinition 'using System.Runtime.InteropServices; public static class CompanyWallpaper { [DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern int SystemParametersInfo(int action, int param, string value, int flags); }'
[CompanyWallpaper]::SystemParametersInfo(20, 0, '$imagePath', 3) | Out-Null
"@
    $encoded = [Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes($refresh))
    $usersGroup = ([Security.Principal.SecurityIdentifier]'S-1-5-32-545').Translate([Security.Principal.NTAccount]).Value
    $taskName = 'CompanyWallpaperRefresh'
    $action = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument "-NoProfile -NonInteractive -WindowStyle Hidden -EncodedCommand $encoded"
    $principal = New-ScheduledTaskPrincipal -GroupId $usersGroup -RunLevel Limited
    Register-ScheduledTask -TaskName $taskName -Action $action -Principal $principal -Force | Out-Null
    try {
        Start-ScheduledTask -TaskName $taskName
        Start-Sleep -Seconds 10
    }
    finally {
        Unregister-ScheduledTask -TaskName $taskName -Confirm:$false -ErrorAction SilentlyContinue
    }

    Write-Output 'Done. If the desktop has not changed yet, it will after the user signs out and back in.'
    exit 0
}
catch {
    Write-Output "Wallpaper job failed: $($_.Exception.Message)"
    exit 1
}
