# Go from the setups of before 3.0.0 to this one, which installs LedFx for one user.
# Whatever happens on the way, there is one LedFx at the end, and it runs.
param([Parameter(Mandatory)][string]$Setup)
$ErrorActionPreference = "Stop"
if (-not $env:CI) { throw "Only for CI: this deletes LedFx's config folder" }
$Setup = Resolve-Path $Setup

$old = "C:\Program Files\LedFx"
$new = "$env:LOCALAPPDATA\LedFx"
$config = "$env:APPDATA\.ledfx"
$windows = "Software\Microsoft\Windows\CurrentVersion"

function Expect($what, $is, $wanted) {
  if ("$is" -ne "$wanted") { throw "$($what): '$is' instead of '$wanted'" }
  "ok: $($what): $is"
}
function Get-Value($key, $name) { (Get-ItemProperty $key -ErrorAction SilentlyContinue).$name }
function Invoke-Setup($file, $options = "/S") { (Start-Process $file -ArgumentList $options -PassThru -Wait).ExitCode }
function New-Link($link, $target) {
  New-Item -ItemType Directory $target | Out-Null
  Set-Content "$target\kept.txt" "Not LedFx's"
  New-Item -ItemType Junction $link -Target $target | Out-Null
}
function Set-Options($icon, $options, $folder, $program = "$old\LedFx.exe") {
  $icon = (New-Object -ComObject WScript.Shell).CreateShortcut($icon)
  $icon.TargetPath = $program
  $icon.Arguments = $options
  $icon.WorkingDirectory = $folder
  $icon.Save()
}
function Get-Options($icon) {
  $icon = (New-Object -ComObject WScript.Shell).CreateShortcut($icon)
  "$($icon.TargetPath) $($icon.Arguments)"
}
function Get-Shortcuts {
  $shell = New-Object -ComObject WScript.Shell
  Get-ChildItem "$env:USERPROFILE\Desktop", "$env:PUBLIC\Desktop", "$env:APPDATA\Microsoft\Windows\Start Menu", "$env:ProgramData\Microsoft\Windows\Start Menu" -Recurse -Filter *.lnk |
    ForEach-Object { $shell.CreateShortcut($_.FullName).TargetPath } | Where-Object { $_ -like "*\LedFx\*" }
}
function Wait-LedFx($port = 8888) {
  foreach ($try in 1..60) {
    try { return Invoke-RestMethod "http://127.0.0.1:$port/api/info" -TimeoutSec 5 } catch { Start-Sleep 1 }
  }
  throw "LedFx doesn't answer"
}
function Get-Setup($version) {
  gh release download "v$version" --repo LedFx/LedFx --pattern "*-win-x64-setup.zip" --dir "old-$version"
  if ($LASTEXITCODE) { throw "No setup of $version" }
  7z x "old-$version\*.zip" "-oold-$version" | Out-Null
  (Get-ChildItem "old-$version\*.exe").FullName
}

# For another user, with the rights that programs have without Windows' question. That
# question gets its answer from Windows here: No for a user, Yes for an administrator.
$env:SECOND = "Aa1-" + "$([guid]::NewGuid())".Substring(0, 8)
function New-User($name, $group) {
  net user $name $env:SECOND /add | Out-Null
  if ($LASTEXITCODE) { throw "No user $name" }
  if ($group -ne "Users") { net localgroup $group $name /add | Out-Null }
}
function Invoke-SetupAs($name) {
  Copy-Item $Setup "$env:PUBLIC\setup.exe"
  Invoke-As $name "$env:PUBLIC\setup.exe" "/S"
}
function Invoke-As($name, $program, $options) {
  $env:OTHER, $env:PROGRAM, $env:OPTIONS = $name, $program, $options
  # Windows PowerShell: the newer one hands over the environment of the first user.
  powershell -NoProfile -OutputFormat Text -Command {
    $other = New-Object pscredential $env:OTHER, (ConvertTo-SecureString $env:SECOND -AsPlainText -Force)
    $run = Start-Process $env:PROGRAM -ArgumentList $env:OPTIONS -Credential $other -LoadUserProfile -WorkingDirectory $env:PUBLIC -PassThru
    $run.Handle | Out-Null # or there is no exit code
    if (-not $run.WaitForExit(120000)) { $run.Kill() }
    exit $run.ExitCode
  }
}

# The old LedFx as people have it: with a light, on login, and running.
function Install-Old($version) {
  Expect "setup of $version" (Invoke-Setup $setups[$version] "/S /D=$old") 0
  Set-ItemProperty "HKLM:\$windows\Run" LedFx "`"$old\LedFx.exe`""
  Start-Process "$old\LedFx.exe" -ArgumentList "--offline"
  Expect "running" (Wait-LedFx).version $version
  $light = @{ type = "dummy"; config = @{ name = "Kept"; pixel_count = 50 } } | ConvertTo-Json
  Invoke-RestMethod http://127.0.0.1:8888/api/devices -Method Post -Body $light -ContentType application/json | Out-Null
  $script:files = (Get-ChildItem $old -Recurse -File).Count
}
function Test-OnlyTheOld {
  Get-Process LedFx -ErrorAction SilentlyContinue | Stop-Process -Force -PassThru | Wait-Process
  Expect "files of the old one" (Get-ChildItem $old -Recurse -File).Count $files
  Expect "the old one in Windows' list" (Get-Value "HKLM:\$windows\Uninstall\LedFx" DisplayVersion) "2.2.1"
  Expect "the new one" (Test-Path "$new\current") $false
  Expect "the new one in Windows' list" (Test-Path "HKCU:\$windows\Uninstall\LedFx") $false
  Expect "shortcuts to the new one" @(Get-Shortcuts | Where-Object { $_ -like "$new\*" }).Count 0
  Expect "login" (Get-Value "HKLM:\$windows\Run" LedFx) "`"$old\LedFx.exe`""
  Expect "the new one on login" (Get-Value "HKCU:\$windows\Run" LedFx) ""
  & "$old\LedFx.exe" --ci-smoke-test --offline | Out-Null
  Expect "the old one runs" $LASTEXITCODE 0
}
function Test-OnlyTheNew($filesLeft = 0) {
  # First the folder: without it, Get-ChildItem would look for one of this name all over.
  Expect "the old folder" (Test-Path $old) ($filesLeft -gt 0)
  if ($filesLeft) { Expect "files of the old one" (Get-ChildItem $old -Recurse -File).Count $filesLeft }
  Expect "the old one in Windows' list" (Test-Path "HKLM:\$windows\Uninstall\LedFx") $false
  Expect "the old one on login" (Get-Value "HKLM:\$windows\Run" LedFx) ""
  Expect "shortcuts" ((Get-Shortcuts) -join ", ") "$new\current\LedFx.exe, $new\current\LedFx.exe"
  Expect "running" @(Get-Process LedFx -ErrorAction SilentlyContinue).Count 0
  Start-Process "$new\current\LedFx.exe" -ArgumentList "--offline"
  Expect "running" (Wait-LedFx).version $env:VERSION
  $lights = (Invoke-RestMethod http://127.0.0.1:8888/api/devices).devices.PSObject.Properties.Value
  Expect "lights" ($lights.config.name -join ", ") "Kept"
}

$setups = @{}
foreach ($version in "2.2.0", "2.2.1") { $setups[$version] = Get-Setup $version }
Remove-Item $config -Recurse -Force -ErrorAction SilentlyContinue

"=== The new one can't be installed"
Install-Old "2.2.1"
New-Item -ItemType Directory $new | Out-Null
$held = [IO.File]::Open("$new\in use", "Create", "Write", "None")
Expect "setup fails" ((Invoke-Setup $Setup) -ne 0) $true
$held.Close()
Remove-Item $new -Recurse
Test-OnlyTheOld

"=== Another program uses a file of the old one"
$held = [IO.File]::Open("$old\_internal\base_library.zip", "Open", "Read", "Read")
Expect "setup fails" ((Invoke-Setup $Setup) -ne 0) $true
$held.Close()
Test-OnlyTheOld

"=== No to Windows' question: here Windows says it, for a user who is no administrator"
Set-ItemProperty "HKLM:\$windows\Policies\System" ConsentPromptBehaviorUser 0
New-User "second" "Users"
Invoke-SetupAs "second"
Expect "setup fails" ($LASTEXITCODE -ne 0) $true
$log = Get-ChildItem "C:\Users\second\AppData\Local" -Recurse -Filter "velopack*.log" -ErrorAction SilentlyContinue | Get-Content
Expect "the new one was there" (@($log -match "Installation completed successfully").Count -gt 0) $true
Expect "and went" (@($log -match "Command: Uninstall").Count -gt 0) $true
Expect "the new one of the second user" (Test-Path "C:\Users\second\AppData\Local\LedFx\current") $false
Expect "its shortcut" (Test-Path "C:\Users\second\Desktop\LedFx.lnk") $false
Test-OnlyTheOld

"=== From a running 2.2.1, with options in its icons and in copies of them"
$startup = "$env:APPDATA\Microsoft\Windows\Start Menu\Programs\Startup"
$copies = @(
  @{ from = '--port 9000'; in = ""; to = '--port 9000' }
  @{ from = '-c "my lights" --port 9000'; in = "C:\shows"; to = '-c "C:\shows\my lights" --port 9000' }
  @{ from = '--offline --config=..\lights\'; in = "C:\shows"; to = '--offline --config="C:\lights"' }
  @{ from = '--config lights --clear-effects'; in = ""; to = "--config `"$old\lights`" --clear-effects" }
  @{ from = '-c=lights'; in = "C:\shows"; to = '-c="C:\shows\lights"' }
  @{ from = '"--config=my lights"'; in = "C:\shows"; to = '--config="C:\shows\my lights"' }
  @{ from = '"--config" "lights"'; in = "C:\shows"; to = '"--config" "C:\shows\lights"' }
  @{ from = '-c "50% light"'; in = "C:\shows"; to = '-c "C:\shows\50% light"' }
  @{ from = '-c \lights'; in = "C:\shows"; to = '-c "C:\lights"' }
  @{ from = '-c C:lights'; in = "C:\shows"; to = '-c "C:\shows\lights"' }
  @{ from = '--conf lights'; in = "C:\shows"; to = '--conf "C:\shows\lights"' }
  @{ from = '--config .. --offline'; in = "C:\shows"; to = '--config "C:\\" --offline' }
  @{ from = '-cD:\lights'; in = "C:\shows"; to = '-cD:\lights' }
  @{ from = '-c "%APPDATA%\lights"'; in = "C:\shows"; to = '-c "%APPDATA%\lights"' }
)
foreach ($number in 0..($copies.Count - 1)) {
  Set-Options "$startup\LedFx $number.lnk" $copies[$number].from $copies[$number].in
}
$desktop = "$env:USERPROFILE\Desktop"
$menu = "$env:APPDATA\Microsoft\Windows\Start Menu\Programs"
Set-Options "$desktop\The show.lnk" "--port 9001" $old
Set-Options "$env:PUBLIC\Desktop\LedFx.lnk" "-c lights --port 9002" "C:\shows"
Set-Options "$env:ProgramData\Microsoft\Windows\Start Menu\Programs\LedFx\LedFx.lnk" "--port 9003" $old
New-Link "$old\_internal\a link" "C:\behind a link"
# For another user too, and beside them a LedFx that isn't the old one: that one stays open.
Copy-Item $old "C:\another LedFx" -Recurse
Start-Process "$old\LedFx.exe" -ArgumentList "--offline"
Wait-LedFx | Out-Null
$second = New-Object pscredential second, (ConvertTo-SecureString $env:SECOND -AsPlainText -Force)
Start-Process "$old\LedFx.exe" -ArgumentList "--offline --port 8890 -c C:\Users\Public\second" -Credential $second -LoadUserProfile -WorkingDirectory $env:PUBLIC
Start-Process "C:\another LedFx\LedFx.exe" -ArgumentList "--offline --port 8891 -c C:\another"
Wait-LedFx 8890 | Out-Null
Wait-LedFx 8891 | Out-Null
Expect "setup" (Invoke-Setup $Setup) 0
Expect "still open" (Get-Process LedFx).Path "C:\another LedFx\LedFx.exe"
Get-Process LedFx | Stop-Process -Force -PassThru | Wait-Process
net user second /delete | Out-Null
foreach ($number in 0..($copies.Count - 1)) {
  Expect "copy $number" (Get-Options "$startup\LedFx $number.lnk") "$new\current\LedFx.exe $($copies[$number].to)"
  Remove-Item "$startup\LedFx $number.lnk"
}
Expect "copy on the desktop" (Get-Options "$desktop\The show.lnk") "$new\current\LedFx.exe --port 9001"
Remove-Item "$desktop\The show.lnk"
foreach ($time in "after the move", "after the setup ran again") {
  Expect "icon on the desktop $time" (Get-Options "$desktop\LedFx.lnk") "$new\current\LedFx.exe -c `"C:\shows\lights`" --port 9002"
  Expect "icon in the menu $time" (Get-Options "$menu\LedFx.lnk") "$new\current\LedFx.exe --port 9003"
  if ($time -eq "after the move") {
    Test-OnlyTheNew
    Expect "login" (Get-Value "HKCU:\$windows\Run" LedFx) "`"$new\current\LedFx.exe`""
    # Such icons are left for others who used the old LedFx.
    Set-Options "$desktop\The show.lnk" "--port 9004" $old
    Set-Options "$desktop\On a stick.lnk" "" "Q:\LedFx" "Q:\LedFx\LedFx.exe"
    Expect "setup again" (Invoke-Setup $Setup "/S /D=C:\another folder") 0
  }
}
Expect "another folder" (Test-Path "C:\another folder") $false
Expect "an icon without its LedFx" (Get-Options "$desktop\The show.lnk") "$new\current\LedFx.exe --port 9004"
Expect "an icon for a drive that isn't there" (Get-Options "$desktop\On a stick.lnk") "Q:\LedFx\LedFx.exe "
Remove-Item "$desktop\The show.lnk", "$desktop\On a stick.lnk"
Expect "behind the link" (Test-Path "C:\behind a link\kept.txt") $true
Expect "login" (Get-Value "HKCU:\$windows\Run" LedFx) "`"$new\current\LedFx.exe`""
cmd /c (Get-Value "HKCU:\$windows\Uninstall\LedFx" QuietUninstallString)
Expect "login after it is removed" (Get-Value "HKCU:\$windows\Run" LedFx) ""
Expect "settings after it is removed" (Test-Path "$config\config.json") $true

"=== From 2.2.0, whose uninstaller asks, and with its start on login turned off in Windows"
Remove-Item $config -Recurse -Force
Install-Old "2.2.0"
$approved = "HKLM:\$windows\Explorer\StartupApproved\Run"
New-Item $approved -Force -ErrorAction SilentlyContinue | Out-Null
Set-ItemProperty $approved LedFx ([byte[]](3, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0))
Expect "setup" (Invoke-Setup $Setup) 0
Test-OnlyTheNew
Expect "login" (Get-Value "HKCU:\$windows\Run" LedFx) ""
cmd /c (Get-Value "HKCU:\$windows\Uninstall\LedFx" QuietUninstallString)

"=== From a 2.2.1 of which a move that stopped halfway has left a part"
foreach ($left in "files", "nothing but its entries in Windows") {
  "--- $left"
  Remove-Item $config -Recurse -Force
  Install-Old "2.2.1"
  Get-Process LedFx | Stop-Process -Force -PassThru | Wait-Process
  Start-Sleep 5 # Windows holds the files for a moment
  if ($left -eq "files") {
    Rename-Item "$old\_internal" "_internal.old"
    Remove-Item "$old\LedFx.exe", "$old\_internal.old\base_library.zip"
  } else {
    Remove-Item $old -Recurse -Force
  }
  Expect "setup" (Invoke-Setup $Setup) 0
  Test-OnlyTheNew
  Expect "login" (Get-Value "HKCU:\$windows\Run" LedFx) "`"$new\current\LedFx.exe`""
  cmd /c (Get-Value "HKCU:\$windows\Uninstall\LedFx" QuietUninstallString)
  Start-Sleep 5
}

"=== The old one is in the folder where the new one goes, by another name of it"
Remove-Item $config -Recurse -Force
New-Item -ItemType Junction "C:\by another name" -Target $env:LOCALAPPDATA | Out-Null
$old = "C:\by another name\LedFx"
Install-Old "2.2.1"
Expect "setup fails" ((Invoke-Setup $Setup) -ne 0) $true
Test-OnlyTheOld
Start-Process -Wait "$old\uninst.exe" -ArgumentList "/S _?=$old"
Expect "the old one after its own uninstall" (Test-Path "$old\LedFx.exe") $false
Remove-Item $new -Recurse -Force
(Get-Item "C:\by another name").Delete()

"=== From a LedFx in C:\LedFx"
$old = "C:\LedFx"
Remove-Item $config -Recurse -Force
New-Item -ItemType Directory $old | Out-Null
icacls $old /grant "Users:(OI)(CI)M" | Out-Null
Install-Old "2.2.1"
New-Link "$old\_internal\a link" "C:\behind a second link"
New-User "third" "Administrators"
Invoke-SetupAs "third"
Expect "setup" $LASTEXITCODE 0
Expect "the new one" (Test-Path "C:\Users\third\AppData\Local\LedFx\current\LedFx.exe") $true
Expect "the old folder" (Test-Path $old) $false
Expect "the old one in Windows' list" (Test-Path "HKLM:\$windows\Uninstall\LedFx") $false
Expect "behind the link" (Test-Path "C:\behind a second link\kept.txt") $true
function Set-Note { Invoke-As "third" "$env:SystemRoot\System32\reg.exe" "add `"HKCU\Software\LedFx Setup`" /v OldFolder /d $old /f" }
"--- The same, stopped before all of the files were gone"
New-Item -ItemType Directory "$old\_internal.old" | Out-Null
icacls $old /grant "Users:(OI)(CI)M" | Out-Null
Set-Content "$old\_internal.old\left.txt", "$old\uninst.exe" "left"
Set-Note
Expect "what the first run noted" $LASTEXITCODE 0
Invoke-SetupAs "third"
Expect "setup" $LASTEXITCODE 0
Expect "the old folder" (Test-Path $old) $false
"--- The same, but somebody has uninstalled the old one, and put LedFx's zip there"
New-Item -ItemType Directory "$old\_internal" | Out-Null
icacls $old /grant "Users:(OI)(CI)M" | Out-Null
Set-Content "$old\_internal\kept.txt", "$old\LedFx.exe" "of the zip"
Set-Note
Invoke-SetupAs "third"
Expect "setup" $LASTEXITCODE 0
Expect "files of the zip" (Get-ChildItem $old -Recurse -File).Count 2
Remove-Item $old -Recurse
"--- The same, stopped when only the entry in Windows' list was left, and all of the files"
New-Item -ItemType Directory $old | Out-Null
icacls $old /grant "Users:(OI)(CI)M" | Out-Null
Install-Old "2.2.1"
Get-Process LedFx | Stop-Process -Force -PassThru | Wait-Process
Remove-Item "HKLM:\$windows\App Paths\LedFx.exe"
Set-Note
Invoke-SetupAs "third"
Expect "setup" $LASTEXITCODE 0
Expect "the old folder" (Test-Path $old) $false
Expect "the old one in Windows' list" (Test-Path "HKLM:\$windows\Uninstall\LedFx") $false

"=== C:\LedFx, and the setup itself runs as an administrator: the files stay, and the new one works"
Remove-Item $config -Recurse -Force
Install-Old "2.2.1"
Expect "setup" (Invoke-Setup $Setup) 0
Test-OnlyTheNew $files
cmd /c (Get-Value "HKCU:\$windows\Uninstall\LedFx" QuietUninstallString)
Remove-Item $old -Recurse -Force

"=== The folder of LedFx is a link: it is left alone"
Remove-Item $config -Recurse -Force
New-Link $old "C:\LedFx is here"
Install-Old "2.2.1"
Expect "setup" (Invoke-Setup $Setup) 0
Test-OnlyTheNew $files
Expect "behind the link" (Test-Path "C:\LedFx is here\kept.txt") $true
cmd /c (Get-Value "HKCU:\$windows\Uninstall\LedFx" QuietUninstallString)
