# People start LedFx with an option by adding it to one of its icons (docs/launch.md). The
# setup runs this after it has installed LedFx: icons of a LedFx of before 3.0.0 start the
# new one, and its own icons get the options that the old ones had.
param(
  [Parameter(Mandatory)][string]$OldProgram,
  [Parameter(Mandatory)][string]$New,
  [Parameter(Mandatory)][string]$OldIcons # where the setup has kept the old LedFx's own
)

# A folder for the settings that starts at "Start in": that will be the program's own
# folder, and an update replaces it.
function Get-WithFullPath([string]$options, [string]$folder) {
  $done = ""
  $at = 0
  $before = ""
  foreach ($word in [regex]::Matches($options, '(?:"[^"]*"?|[^\s"])+')) {
    $plain = $word.Value.Replace('"', "") # quotes can be around any part of it
    $name = $path = ""
    # LedFx also takes the start of --config, as long as no other option starts like it.
    if ($before -cmatch '^(-c|--co(n(f(ig?)?)?)?)$') { $path = $plain }
    elseif ($plain -cmatch '^(--co(?:n(?:f(?:ig?)?)?)?=|-c=?)(.+)$') { $name, $path = $Matches[1, 2] }
    $before = if ($path) { "" } else { $plain }
    $isFull = $path -match '^([a-z]:[\\/]|[\\/]{2})'
    if (-not $path -or $isFull -or [Environment]::ExpandEnvironmentVariables($path) -ne $path) { continue }
    $from = $folder
    if ($path -match '^[\\/]') { # on the same drive, such as \lights
      $from = [IO.Path]::GetPathRoot($folder)
      $path = $path.Substring(1)
    } elseif ($path -match '^[a-z]:') { # on that drive, such as C:lights
      if ($folder.Substring(0, 2) -ne $path.Substring(0, 2)) { $from = $path.Substring(0, 2) + "\" }
      $path = $path.Substring(2)
    }
    $path = [IO.Path]::GetFullPath([IO.Path]::Combine($from, $path)).TrimEnd("\", "/")
    if ($path.EndsWith(":")) { $path += "\\" } # a single one would escape the quote
    $done += $options.Substring($at, $word.Index - $at) + $name + '"' + $path + '"'
    $at = $word.Index + $word.Length
  }
  $done + $options.Substring($at)
}

# Also when another user has moved to the new LedFx, and the old one is gone.
function Test-Old([string]$program) {
  $program -eq $OldProgram -or ($program -like "?:\*\LedFx\LedFx.exe" -and
    (Test-Path $program.Substring(0, 3)) -and -not (Test-Path -LiteralPath $program))
}

$shell = New-Object -ComObject WScript.Shell
$failed = 0
function Set-Icon($icon, $from) {
  $folder = [Environment]::ExpandEnvironmentVariables($from.WorkingDirectory)
  if (-not $folder) { $folder = Split-Path $from.TargetPath }
  try {
    $icon.Arguments = Get-WithFullPath $from.Arguments $folder
    $icon.TargetPath = "$New\LedFx.exe"
    $icon.WorkingDirectory = $New
    $icon.Save()
  } catch {
    "$($icon.FullName): $_"
    $script:failed++
  }
}

$desktop = [Environment]::GetFolderPath("Desktop")
$menu = [Environment]::GetFolderPath("Programs") # the startup folder is in it
$pinned = "$env:APPDATA\Microsoft\Internet Explorer\Quick Launch\User Pinned"
$files = @(Get-ChildItem -LiteralPath $desktop -Filter *.lnk) + @(Get-ChildItem -LiteralPath $menu, $pinned -Recurse -Filter *.lnk -ErrorAction SilentlyContinue)
foreach ($file in $files) {
  $icon = $shell.CreateShortcut($file.FullName)
  if (Test-Old $icon.TargetPath) { Set-Icon $icon $icon }
}

foreach ($place in @{ name = "desktop"; folder = $desktop }, @{ name = "menu"; folder = $menu }) {
  foreach ($kept in "$OldIcons\$($place.name).lnk", "$OldIcons\$($place.name) of all.lnk") {
    if (-not (Test-Path -LiteralPath $kept)) { continue }
    $from = $shell.CreateShortcut($kept)
    $icon = "$($place.folder)\LedFx.lnk"
    if ($from.Arguments -and (Test-Old $from.TargetPath) -and (Test-Path -LiteralPath $icon)) {
      Set-Icon $shell.CreateShortcut($icon) $from
      break
    }
  }
}
exit $failed
