# Click through LedFx's setup as a person would, and check that the answer about
# crash reports is the one that LedFx then uses. It deletes LedFx's config folder.
# With the setup of an old LedFx, that one is there at first.
param([Parameter(Mandatory)][string]$Setup, [string]$Old)
$ErrorActionPreference = "Stop"
if (-not $env:CI) { throw "Only for CI: this deletes LedFx's config folder" }
$Setup = Resolve-Path $Setup

Add-Type @"
using System; using System.Runtime.InteropServices; using System.Text;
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
$answer = "$config\crash-reports-answer.txt"

function Click($control) {
  [Ui]::PostMessage($control, 0xF5, $none, $none) | Out-Null # BM_CLICK
  Start-Sleep -Milliseconds 300
}
function IsTicked($box) { [Ui]::SendMessage($box, 0xF0, $none, $none) -eq 1 } # BM_GETCHECK

function Stop-Setup($process, $why) {
  $seen = [Ui]::Describe($process.Id)
  $running = (Get-Process LedFx -ErrorAction SilentlyContinue).Count
  $process.Kill()
  throw "$why. LedFx runs $running times. The setup showed:`n$seen"
}

# Go through the setup. $tick: $true or $false sets the box for crash reports,
# $null leaves it alone. Returns whether the box was ticked when it was shown.
#
# Next is clicked once on each page, and never on the one that installs. The setup
# leaves that one by itself, but shows it, with Next enabled, until the last page
# is ready: a click then counts for the last page, whose boxes are still ticked,
# and starts LedFx.
function Install($tick) {
  $process = Start-Process $Setup -PassThru
  $end = (Get-Date).AddSeconds(90)
  $shown = $null
  $done = $none # the page that Next was clicked on
  while (-not $process.HasExited) {
    if ((Get-Date) -gt $end) { Stop-Setup $process "The setup is stuck" }
    Start-Sleep -Milliseconds 200
    $process.Refresh()
    if ($process.HasExited -or $process.MainWindowHandle -eq $none) { continue }
    $window = $process.MainWindowHandle
    if ([Ui]::GetLastActivePopup($window) -ne $window) { Stop-Setup $process "The setup asks something" }
    $page = [Ui]::Page($window)
    if ($page -eq $none -or $page -eq $done -or [Ui]::Installs($page)) { continue }

    $accept = [Ui]::Find($page, "I &accept")
    if ($accept -ne $none -and -not (IsTicked $accept)) { Click $accept }
    $box = [Ui]::Find($page, "&Send crash reports")
    if ($box -ne $none) {
      if ($null -eq $shown) { $shown = IsTicked $box }
      if ($null -ne $tick -and $tick -ne (IsTicked $box)) { Click $box; continue }
    }
    $next = [Ui]::GetDlgItem($window, 1)
    if (-not [Ui]::IsWindowEnabled($next)) { continue }
    if ([Ui]::Page($window) -ne $page) { continue } # it went meanwhile
    if ([Ui]::Text($next) -like "*Finish*") {
      foreach ($text in "&Run LedFx", "Readme") {
        $start = [Ui]::Find($page, $text)
        if ($start -eq $none) { Stop-Setup $process "The last page has no box '$text'" }
        [Ui]::SendMessage($start, 0xF1, $none, $none) | Out-Null # BM_SETCHECK: off
      }
    }
    # WM_COMMAND, what a click on Next sends. A posted BM_CLICK does nothing on a
    # custom page right after NSIS's licence page.
    [Ui]::PostMessage($window, 0x111, [IntPtr]1, $next) | Out-Null
    $done = $page
  }
  if ($null -eq $shown) { throw "The setup didn't show the box for crash reports" }
  $shown
}

function Start-LedFx {
  $code = [NormalUser]::Run("`"$env:LOCALAPPDATA\LedFx\current\LedFx.exe`" -vv --ci-smoke-test --offline", 60000)
  if ($code -ne 0) { throw "LedFx ended with $code" }
}
function Get-Answer { if (Test-Path $answer) { (Get-Content $answer -Raw).Trim() } else { "none" } }
function Get-Stored { (Get-Content "$config\config.json" -Raw | ConvertFrom-Json).crash_reports }
function Expect($what, $is, $wanted) {
  if ($is -ne $wanted) { throw "$($what): $is instead of $wanted" }
  "ok: $($what): $is"
}

Remove-Item $config -Recurse -Force -ErrorAction SilentlyContinue
if ($Old) {
  Start-Process -Wait $Old -ArgumentList "/S"
  Expect "the old LedFx" (Test-Path "C:\Program Files\LedFx\LedFx.exe") $true
}
Expect "first setup, ticked" (Install $true) $false
Expect "the old LedFx" (Test-Path "C:\Program Files\LedFx") $false
Expect "answer waiting" (Get-Answer) "yes"
Expect "setup again before LedFx starts, ticked" (Install $null) $true
Expect "answer waiting, box left alone" (Get-Answer) "yes"
Start-LedFx
Expect "answer waiting, LedFx took it" (Get-Answer) "none"
Expect "stored" (Get-Stored) $true

Expect "setup after a stored yes, ticked" (Install $null) $true
Expect "answer waiting, box left alone" (Get-Answer) "none"

[IO.File]::WriteAllText($answer, "yes")
Expect "setup with a yes waiting, ticked" (Install $false) $true
Expect "answer waiting, box unticked" (Get-Answer) "no"
Start-LedFx
Expect "answer waiting, LedFx took it" (Get-Answer) "none"
Expect "stored" (Get-Stored) $false

Start-Process -Wait $Setup -ArgumentList "/S"
Expect "answer waiting after a silent setup" (Get-Answer) "none"
Expect "stored" (Get-Stored) $false
