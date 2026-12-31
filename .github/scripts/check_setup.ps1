# Click through LedFx's setup as a person would, and check that the answers about
# crash reports and new versions are the ones that LedFx then uses. It deletes LedFx's config folder.
# With the setup of an old LedFx, that one is there at first. A picture of each page goes
# into the folder setup-pages.
param([Parameter(Mandatory)][string]$Setup, [string]$Old)
$ErrorActionPreference = "Stop"
if (-not $env:CI) { throw "Only for CI: this deletes LedFx's config folder" }
$Setup = Resolve-Path $Setup

Add-Type @"
using System; using System.Collections.Generic; using System.Linq; using System.Runtime.InteropServices; using System.Text;
public class Ui {
  delegate bool Each(IntPtr h, IntPtr l);
  [DllImport("user32.dll")] static extern bool EnumWindows(Each e, IntPtr l);
  [DllImport("user32.dll")] static extern bool EnumChildWindows(IntPtr h, Each e, IntPtr l);
  [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr h, out int pid);
  [DllImport("user32.dll")] static extern IntPtr FindWindowEx(IntPtr h, IntPtr after, string cls, string text);
  [DllImport("user32.dll")] public static extern IntPtr GetLastActivePopup(IntPtr h);
  [DllImport("user32.dll", CharSet=CharSet.Unicode)] static extern int GetWindowText(IntPtr h, StringBuilder s, int n);
  [DllImport("user32.dll")] static extern bool IsWindowVisible(IntPtr h);
  [DllImport("user32.dll")] public static extern bool IsWindowEnabled(IntPtr h);
  [DllImport("user32.dll")] public static extern IntPtr GetDlgItem(IntPtr h, int id);
  [DllImport("user32.dll")] public static extern bool PostMessage(IntPtr h, uint m, IntPtr w, IntPtr l);
  [DllImport("user32.dll")] public static extern IntPtr SendMessage(IntPtr h, uint m, IntPtr w, IntPtr l);
  public static string Text(IntPtr h) { var s = new StringBuilder(4096); GetWindowText(h, s, 4096); return s.ToString(); }
  public static IntPtr Find(IntPtr h, string text) { // what is visible in the window
    IntPtr found = IntPtr.Zero;
    EnumChildWindows(h, (c, l) => { if (IsWindowVisible(c) && Text(c).Contains(text)) { found = c; return false; } return true; }, IntPtr.Zero);
    return found;
  }
  public static IntPtr Page(IntPtr h) { // the page that the setup shows, a dialog in its window
    IntPtr page = IntPtr.Zero;
    while ((page = FindWindowEx(h, page, "#32770", null)) != IntPtr.Zero) if (IsWindowVisible(page)) return page;
    return IntPtr.Zero;
  }
  public static bool Installs(IntPtr page) { return FindWindowEx(page, IntPtr.Zero, "msctls_progress32", null) != IntPtr.Zero; }
  [StructLayout(LayoutKind.Sequential)] public struct Rect { public int Left, Top, Right, Bottom; }
  [StructLayout(LayoutKind.Sequential)] struct Input { public int size, flags; public IntPtr active, focus, capture, menuOwner, moveSize, caret; public Rect caretAt; }
  [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out Rect r);
  [DllImport("user32.dll")] static extern bool GetGUIThreadInfo(uint thread, ref Input i);
  [DllImport("user32.dll")] static extern int GetWindowLong(IntPtr h, int what);
  [DllImport("user32.dll")] static extern int GetClassName(IntPtr h, StringBuilder s, int n);
  [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
  [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr h);
  [DllImport("user32.dll")] static extern void keybd_event(byte key, byte scan, uint flags, IntPtr extra);
  public static void Press(byte key) { // as a keyboard does
    uint extended = key >= 0x25 && key <= 0x28 ? 1u : 0u; // an arrow
    keybd_event(key, 0, extended, IntPtr.Zero); keybd_event(key, 0, extended | 2, IntPtr.Zero);
  }
  public static IntPtr Focus(IntPtr h) { // which control of the window has the keyboard
    int pid; var i = new Input(); i.size = Marshal.SizeOf(i);
    return GetGUIThreadInfo(GetWindowThreadProcessId(h, out pid), ref i) ? i.focus : IntPtr.Zero;
  }
  public static string Class(IntPtr h) { var s = new StringBuilder(256); GetClassName(h, s, 256); return s.ToString(); }
  public static IntPtr Link(IntPtr page) { return FindWindowEx(page, IntPtr.Zero, "SysLink", null); }
  public static IntPtr[] Radios(IntPtr page) { // from top to bottom, and in a row from the left
    var found = new List<IntPtr>();
    EnumChildWindows(page, (c, l) => { if (IsWindowVisible(c) && Class(c) == "Button" && (GetWindowLong(c, -16) & 15) == 9) found.Add(c); return true; }, IntPtr.Zero);
    return found.OrderBy(c => { Rect r; GetWindowRect(c, out r); return r.Top * 10000 + r.Left; }).ToArray();
  }
  public static string Describe(int pid) { // the program's visible windows, and what is in them
    var s = new StringBuilder();
    EnumWindows((h, l) => {
      int owner; GetWindowThreadProcessId(h, out owner);
      if (owner != pid || !IsWindowVisible(h)) return true;
      s.AppendLine("window: " + Text(h));
      EnumChildWindows(h, (c, m) => { if (IsWindowVisible(c) && Text(c) != "") s.AppendLine("  " + (IsWindowEnabled(c) ? "" : "(disabled) ") + Text(c)); return true; }, IntPtr.Zero);
      return true;
    }, IntPtr.Zero);
    return s.ToString();
  }
}
"@
Add-Type @"
using System; using System.ComponentModel; using System.Runtime.InteropServices; using System.Text;
public class NormalUser { // starts a program with the rights that Windows gives an administrator's everyday programs
  [StructLayout(LayoutKind.Sequential, CharSet=CharSet.Unicode)] struct SI { public int cb; public string r, desktop, title; public int x,y,xs,ys,xc,yc,fill,flags; public short show, r2; public IntPtr r3,i,o,e; }
  [StructLayout(LayoutKind.Sequential)] struct PI { public IntPtr process, thread; public int pid, tid; }
  [StructLayout(LayoutKind.Sequential)] struct Label { public IntPtr sid; public int attributes; }
  [DllImport("kernel32.dll")] static extern IntPtr GetCurrentProcess();
  [DllImport("kernel32.dll")] static extern uint WaitForSingleObject(IntPtr h, uint ms);
  [DllImport("kernel32.dll")] static extern bool TerminateProcess(IntPtr h, uint code);
  [DllImport("kernel32.dll")] static extern bool GetExitCodeProcess(IntPtr h, out int code);
  [DllImport("advapi32.dll", SetLastError=true)] static extern bool OpenProcessToken(IntPtr p, uint access, out IntPtr token);
  [DllImport("advapi32.dll", SetLastError=true)] static extern bool CreateRestrictedToken(IntPtr t, uint flags, int a, IntPtr b, int c, IntPtr d, int e, IntPtr f, out IntPtr token);
  [DllImport("advapi32.dll", CharSet=CharSet.Unicode, SetLastError=true)] static extern bool ConvertStringSidToSid(string s, out IntPtr sid);
  [DllImport("advapi32.dll", SetLastError=true)] static extern bool SetTokenInformation(IntPtr t, int what, ref Label info, int size);
  [DllImport("advapi32.dll", CharSet=CharSet.Unicode, SetLastError=true)] static extern bool CreateProcessAsUser(IntPtr t, string app, StringBuilder cmd, IntPtr a, IntPtr b, bool inherit, uint flags, IntPtr env, string dir, ref SI si, out PI pi);
  [StructLayout(LayoutKind.Sequential)] struct One { public IntPtr p; }
  [DllImport("advapi32.dll", SetLastError=true, EntryPoint="SetTokenInformation")] static extern bool SetOne(IntPtr t, int what, ref One info, int size);
  [DllImport("advapi32.dll", CharSet=CharSet.Unicode, SetLastError=true)] static extern bool ConvertStringSecurityDescriptorToSecurityDescriptor(string s, int rev, out IntPtr sd, IntPtr size);
  [DllImport("advapi32.dll", SetLastError=true)] static extern bool GetSecurityDescriptorDacl(IntPtr sd, out bool present, out IntPtr dacl, out bool byDefault);
  static void Check(bool ok) { if (!ok) throw new Win32Exception(Marshal.GetLastWin32Error()); }
  public static int Run(string command, uint ms) {
    IntPtr own, token, sid; IntPtr z = IntPtr.Zero; PI pi; int code;
    Check(OpenProcessToken(GetCurrentProcess(), 0xF01FF, out own));
    Check(CreateRestrictedToken(own, 4, 0, z, 0, z, 0, z, out token)); // LUA_TOKEN
    Check(ConvertStringSidToSid("S-1-16-8192", out sid)); // medium integrity
    var label = new Label { sid = sid, attributes = 0x20 };
    Check(SetTokenInformation(token, 25, ref label, Marshal.SizeOf(label) + 12));
    // What it makes belongs to the user, not to the administrators.
    string user = System.Security.Principal.WindowsIdentity.GetCurrent().User.Value;
    IntPtr userSid, sd, dacl; bool there, byDefault;
    Check(ConvertStringSidToSid(user, out userSid));
    var one = new One { p = userSid }; Check(SetOne(token, 4, ref one, IntPtr.Size));
    Check(ConvertStringSecurityDescriptorToSecurityDescriptor("D:(A;;GA;;;SY)(A;;GA;;;" + user + ")", 1, out sd, z));
    Check(GetSecurityDescriptorDacl(sd, out there, out dacl, out byDefault));
    one.p = dacl; Check(SetOne(token, 6, ref one, IntPtr.Size));
    var si = new SI(); si.cb = Marshal.SizeOf(si);
    Check(CreateProcessAsUser(token, null, new StringBuilder(command), z, z, false, 0x08000000, z, null, ref si, out pi));
    if (WaitForSingleObject(pi.process, ms) != 0) { TerminateProcess(pi.process, 1); throw new TimeoutException(command); }
    GetExitCodeProcess(pi.process, out code); return code;
  }
}
"@

$none = [IntPtr]::Zero
$config = "$env:APPDATA\.ledfx"
$answers = "$config\crash-reports-answer.txt", "$config\check-for-updates-answer.txt"

function Click($control) {
  [Ui]::PostMessage($control, 0xF5, $none, $none) | Out-Null # BM_CLICK
  Start-Sleep -Milliseconds 300
}
function IsTicked($box) { [Ui]::SendMessage($box, 0xF0, $none, $none) -eq 1 } # BM_GETCHECK


Add-Type -AssemblyName System.Drawing
$folder = New-Item -ItemType Directory -Force "setup-pages"
function Save-Picture($window, $name) {
  $at = New-Object Ui+Rect
  if (-not [Ui]::GetWindowRect($window, [ref]$at)) { return }
  $picture = New-Object Drawing.Bitmap ($at.Right - $at.Left), ($at.Bottom - $at.Top)
  $from = [Drawing.Graphics]::FromImage($picture)
  $from.CopyFromScreen($at.Left, $at.Top, 0, 0, $picture.Size)
  $picture.Save("$folder\$name.png")
  $from.Dispose(); $picture.Dispose()
}

function Stop-Setup($process, $why) {
  $seen = [Ui]::Describe($process.Id)
  $running = (Get-Process LedFx -ErrorAction SilentlyContinue).Count
  if ($process.MainWindowHandle -ne $none) { Save-Picture $process.MainWindowHandle "stopped" }
  $process.Kill()
  throw "$why. LedFx runs $running times. The setup showed:`n$seen"
}

# The page about privacy has two questions, each with Yes and No in this order.
function Get-Chosen($radios) {
  $ticked = @($radios | ForEach-Object { IsTicked $_ })
  $said = foreach ($first in 0, 2) {
    if ($ticked[$first] -and $ticked[$first + 1]) { "both" }
    elseif ($ticked[$first]) { "yes" }
    elseif ($ticked[$first + 1]) { "no" }
    else { "none" }
  }
  $said -join ", "
}

$tab, $enter, $space, $down = 9, 13, 32, 0x28
function Press-Key($window, $key) {
  foreach ($try in 1..20) {
    if ([Ui]::GetForegroundWindow() -eq $window) { break }
    [Ui]::SetForegroundWindow($window) | Out-Null
    Start-Sleep -Milliseconds 200
  }
  if ([Ui]::GetForegroundWindow() -ne $window) { throw "The setup doesn't have the keyboard" }
  [Ui]::Press($key)
  Start-Sleep -Milliseconds 200
}
# Tab through the whole page, twice. Returns what had the keyboard, one after another.
function Read-WithTab($window) {
  foreach ($press in 1..16) {
    Press-Key $window $tab
    [Ui]::Focus($window)
  }
}
function Move-To($window, $control) {
  foreach ($press in 1..16) {
    if ([Ui]::Focus($window) -eq $control) { return }
    Press-Key $window $tab
  }
  throw "Tab doesn't reach '$([Ui]::Text($control))'"
}

# Enter goes on: the keyboard starts on Next, not on a box or a link.
function Test-Start($window) {
  $at = [Ui]::Focus($window)
  if ($at -ne [Ui]::GetDlgItem($window, 1)) { throw "The page starts on '$([Ui]::Text($at))'" }
}

# Closes the program that shows this address or file, or throws when none does
function Stop-Viewer($address) {
  foreach ($try in 1..60) {
    $viewer = @(Get-CimInstance Win32_Process |
      Where-Object { $_.Name -ne "explorer.exe" -and $_.CommandLine -like "*$address*" })
    if ($viewer) {
      "$($viewer[0].Name) shows $address" | Out-Host
      Stop-Process -Id $viewer.ProcessId -Force -ErrorAction SilentlyContinue
      return
    }
    Start-Sleep -Milliseconds 500
  }
  throw "Nothing shows $address"
}
function Open-Link($window, $address) { # with the keyboard
  $link = [Ui]::Link([Ui]::Page($window))
  if ($link -eq $none) { throw "The page has no link" }
  Move-To $window $link
  Press-Key $window $enter
  Stop-Viewer $address
}

# Go through the setup, and return the answers that the page about privacy showed: "yes",
# "no" or "none" about crash reports, and then about new versions.
#
# $crashReports and $newVersions, "yes" or "no", are clicked; $null leaves a question
# alone. With $keys, a block that gets the window and the four buttons does all that is to
# be done on the page, and leaves it with the keyboard. $AndBack goes back from the page once:
# then the answers have to be the same again. On the first page, "Start on login" has to be
# $login, and is clicked with $ClickLogin. With $Pictures, Enter leaves the first and the last page.
#
# Next is clicked once on each page, and never on the one that installs. The setup
# leaves that one by itself, but shows it, with Next enabled, until the last page
# is ready: a click then counts for the last page, whose boxes are still ticked,
# and starts LedFx.
function Install($crashReports, $newVersions, $keys, $login, [switch]$ClickLogin, [switch]$AndBack, [switch]$Pictures) {
  $process = Start-Process $Setup -PassThru
  $end = (Get-Date).AddSeconds(120)
  $done = $none # the page that Next was clicked on
  $shown = $null
  $chosen = $null
  $visits = 0
  $number = 0
  while (-not $process.HasExited) {
    if ((Get-Date) -gt $end) { Stop-Setup $process "The setup is stuck" }
    Start-Sleep -Milliseconds 200
    $process.Refresh()
    if ($process.HasExited -or $process.MainWindowHandle -eq $none) { continue }
    $window = $process.MainWindowHandle
    if ([Ui]::GetLastActivePopup($window) -ne $window) { Stop-Setup $process "The setup asks something" }
    $page = [Ui]::Page($window)
    if ($page -eq $none -or $page -eq $done) { continue }
    if ([Ui]::Installs($page)) {
      if ($Pictures) { Save-Picture $window "installing" }
      continue
    }

    $button = 1 # Next
    $box = [Ui]::Find($page, "&Start on login")
    if ($box -ne $none -and $visits -eq 0) {
      if ($null -ne $login -and (IsTicked $box) -ne $login) { Stop-Setup $process "Start on login isn't $login" }
      if ($ClickLogin) { Click $box }
      if ($Pictures) {
        Start-Sleep -Milliseconds 500; $number++; Save-Picture $window "$number"
        try {
          Test-Start $window
          Move-To $window $box
          Open-Link $window "LICENSE.txt" | Out-Null
          Move-To $window ([Ui]::GetDlgItem($window, 1))
          Press-Key $window $enter
        } catch { Stop-Setup $process $_ }
        $done = $page
        continue
      }
    }
    $radios = [Ui]::Radios($page)
    if ($radios.Count -eq 4) {
      $visits++
      $now = Get-Chosen $radios
      if ($visits -eq 1) {
        $shown = $now
        if ($Pictures) { Start-Sleep -Milliseconds 500; $number++; Save-Picture $window "$number" }
        if ($keys) {
          try { & $keys $window $radios | Out-Null } catch { Stop-Setup $process $_ }
          $done = $page
          continue
        }
        foreach ($answer in @{ said = $crashReports; first = 0 }, @{ said = $newVersions; first = 2 }) {
          if ($answer.said) { Click $radios[$answer.first + [int]($answer.said -eq "no")] }
        }
        $chosen = Get-Chosen $radios
        $wanted = $shown -split ", "
        if ($crashReports) { $wanted[0] = $crashReports }
        if ($newVersions) { $wanted[1] = $newVersions }
        if ($chosen -ne ($wanted -join ", ")) { Stop-Setup $process "Clicked, but it has $chosen" }
      } elseif ($now -ne $chosen) { Stop-Setup $process "Back again, it has $now instead of $chosen" }
      if ($AndBack -and $visits -eq 1) { $button = 3 }
    }
    $next = [Ui]::GetDlgItem($window, $button)
    if (-not [Ui]::IsWindowEnabled($next)) { continue }
    if ([Ui]::Page($window) -ne $page) { continue } # it went meanwhile
    if ($Pictures) { Start-Sleep -Milliseconds 500; $number++; Save-Picture $window "$number" }
    if ([Ui]::Text([Ui]::GetDlgItem($window, 1)) -like "*Finish*") {
      foreach ($text in "&Run LedFx", "&Show the first steps") {
        $start = [Ui]::Find($page, $text)
        if ($start -eq $none) { Stop-Setup $process "The last page has no box '$text'" }
        [Ui]::SendMessage($start, 0xF1, $none, $none) | Out-Null # BM_SETCHECK: off
      }
      if ($Pictures) {
        try { Test-Start $window; Press-Key $window $enter } catch { Stop-Setup $process $_ }
        $done = $page
        continue
      }
    }
    # WM_COMMAND, what a click on Next sends
    [Ui]::PostMessage($window, 0x111, [IntPtr]$button, $next) | Out-Null
    $done = $page
  }
  if ($null -eq $shown) { throw "The setup didn't show the questions" }
  if ($AndBack -and $visits -ne 2) { throw "The setup didn't go back: $visits" }
  $shown
}

function Start-LedFx {
  $code = [NormalUser]::Run("`"$env:LOCALAPPDATA\LedFx\current\LedFx.exe`" -vv --ci-smoke-test --offline", 60000)
  if ($code -ne 0) { throw "LedFx ended with $code" }
}
function Get-Answers {
  $said = foreach ($file in $answers) { if (Test-Path $file) { (Get-Content $file -Raw).Trim() } else { "none" } }
  $said -join ", "
}
function Get-Stored {
  $stored = Get-Content "$config\config.json" -Raw | ConvertFrom-Json
  "$($stored.crash_reports), $($stored.check_for_updates)"
}
function Get-Login { (Get-ItemProperty "HKCU:\Software\Microsoft\Windows\CurrentVersion\Run").LedFx }
function Expect($what, $is, $wanted) {
  if ($is -ne $wanted) { throw "$($what): $is instead of $wanted" }
  "ok: $($what): $is"
}

Remove-Item $config -Recurse -Force -ErrorAction SilentlyContinue
if ($Old) {
  Start-Process -Wait $Old -ArgumentList "/S"
  Expect "the old LedFx" (Test-Path "C:\Program Files\LedFx\LedFx.exe") $true
}
# The answers are about crash reports, and then about new versions.

# Whoever only looks has said nothing: neither Tab nor Enter on a button is an answer.
$looks = {
  param($window, $radios)
  Open-Link $window "https://docs.ledfx.app/*/privacy.html"
  $seen = Read-WithTab $window
  "Tab went to: " + (($seen | Select-Object -Unique | ForEach-Object { "$([Ui]::Class($_)) '$([Ui]::Text($_))'" }) -join ", ") | Out-Host
  foreach ($first in 0, 2) {
    if ($seen -notcontains $radios[$first]) { throw "Tab doesn't reach question $first" }
  }
  if ((Get-Chosen $radios) -ne "none, none") { throw "Tab chose $(Get-Chosen $radios)" }
  Move-To $window $radios[0]
  Press-Key $window $enter
}
Expect "first setup, shown" (Install -keys $looks -Pictures) "none, none"
Expect "the old LedFx" (Test-Path "C:\Program Files\LedFx") $false
Expect "the license is installed" (Test-Path "$env:LOCALAPPDATA\LedFx\current\LICENSE.txt") $true
Expect "answers waiting, nothing chosen" (Get-Answers) "none, none"

Expect "setup again before LedFx starts, shown" (Install "yes" $null -AndBack -login $false -ClickLogin) "none, none"
Expect "Start on login, turned on" (Get-Login) "`"$env:LOCALAPPDATA\LedFx\current\LedFx.exe`""
Expect "answers waiting, one question left alone" (Get-Answers) "yes, none"
Start-LedFx
Expect "answers waiting, LedFx took them" (Get-Answers) "none, none"
Expect "stored" (Get-Stored) "True, "

$choosesNo = {
  param($window, $radios)
  Move-To $window $radios[2]
  Press-Key $window $space
  if ((Get-Chosen $radios) -ne "yes, yes") { throw "Space chose $(Get-Chosen $radios)" }
  Press-Key $window $down
  if ((Get-Chosen $radios) -ne "yes, no") { throw "The arrow chose $(Get-Chosen $radios)" }
  Save-Picture $window "with answers"
  Press-Key $window $enter
}
Expect "setup after one stored yes, shown" (Install -keys $choosesNo) "yes, none"
Expect "answers waiting, chosen with the keyboard" (Get-Answers) "none, no"
Start-LedFx
Expect "stored" (Get-Stored) "True, False"

Expect "setup after a yes and a no, shown" (Install $null $null -login $true) "yes, no"
Expect "Start on login, left on" ([bool](Get-Login)) $true
Expect "answers waiting, both left alone" (Get-Answers) "none, none"

[IO.File]::WriteAllText($answers[1], "yes")
Expect "setup with a yes waiting, shown" (Install "no" $null -login $true -ClickLogin) "yes, yes"
Expect "Start on login, turned off" ([bool](Get-Login)) $false
Expect "answers waiting, a yes turned to a no" (Get-Answers) "no, yes"
Start-LedFx
Expect "answers waiting, LedFx took them" (Get-Answers) "none, none"
Expect "stored" (Get-Stored) "False, True"

Start-Process -Wait $Setup -ArgumentList "/S"
Expect "answers waiting after a silent setup" (Get-Answers) "none, none"
Expect "stored" (Get-Stored) "False, True"
