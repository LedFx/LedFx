; LedFx's setup. First edited by @PastaLaPate, from a script of the HM NIS Edit Script Wizard.
;
; Velopack's own setup is inside. It puts LedFx into a folder of the user, and brings
; the updater, the shortcuts and the uninstaller. This one asks what has to be asked,
; and takes away a LedFx of before 3.0.0, which is there for all users.
Unicode true
!include FileFunc.nsh
!include LogicLib.nsh
!include nsDialogs.nsh
!include Sections.nsh
!include StrFunc.nsh
!include TextFunc.nsh
!include x64.nsh

!define PRODUCT_NAME "LedFx"
; Version and publisher, written by windows-binary.spec
!include "..\dist\version.nsh"
!define WINDOWS_KEY "Software\Microsoft\Windows\CurrentVersion"
!define RUN_KEY "${WINDOWS_KEY}\Run"
; Where Windows notes what somebody turned off in the Task Manager or its settings
!define APPROVED_KEY "${WINDOWS_KEY}\Explorer\StartupApproved\Run"
; Of the old LedFx, in HKLM
!define OLD_UNINST_KEY "${WINDOWS_KEY}\Uninstall\LedFx"
!define OLD_APP_KEY "${WINDOWS_KEY}\App Paths\LedFx.exe"

; MUI 1.67 compatible ------
!include "MUI.nsh"

; MUI Settings
!define MUI_ABORTWARNING
!define MUI_ICON ".\icons\install_icon.ico"

; Welcome page
!define MUI_WELCOMEPAGE_TEXT "This installs LedFx ${PRODUCT_VERSION} on this computer for you only. Anyone else who uses this computer needs to run this installer themselves.$\r$\n$\r$\nIf LedFx is running, the installer closes it.$\r$\n$\r$\nYour settings are kept.$\r$\n$\r$\n$_CLICK"
!insertmacro MUI_PAGE_WELCOME
; License page
!define MUI_LICENSEPAGE_RADIOBUTTONS
!insertmacro MUI_PAGE_LICENSE "..\LICENSE.txt"
; Privacy page
Page custom ShowPrivacy LeavePrivacy
; A page about the old LedFx, if there is one
Page custom ShowOldLedFx
; Components page
!insertmacro MUI_PAGE_COMPONENTS
; Instfiles page
!insertmacro MUI_PAGE_INSTFILES
; Finish page
!define MUI_FINISHPAGE_RUN
!define MUI_FINISHPAGE_RUN_FUNCTION RunLedFx
!define MUI_FINISHPAGE_SHOWREADME "https://docs.ledfx.app/en/${DOCS}/guide/first_steps.html"
!define MUI_FINISHPAGE_SHOWREADME_TEXT "&Show the first steps in your browser"
!insertmacro MUI_PAGE_FINISH

; Language files
!insertmacro MUI_LANGUAGE "English"

; MUI end ------

; What Windows shows about the setup, the same as about LedFx.exe
VIProductVersion "${VERSION_NUMBER}"
VIFileVersion "${VERSION_NUMBER}"
VIAddVersionKey "ProductName" "${PRODUCT_NAME}"
VIAddVersionKey "ProductVersion" "${VERSION_SHOWN}"
VIAddVersionKey "CompanyName" "${PRODUCT_PUBLISHER}"
VIAddVersionKey "FileDescription" "${PRODUCT_NAME} Setup${VERSION_LABEL}"
VIAddVersionKey "FileVersion" "${VERSION_NUMBER}"
VIAddVersionKey "LegalCopyright" "${PRODUCT_COPYRIGHT}"

Name "${PRODUCT_NAME} ${PRODUCT_VERSION}"
OutFile "ledfx-setup-win-${PRODUCT_VERSION}.exe"
RequestExecutionLevel user
InstallDir "$LOCALAPPDATA\LedFx" ; where Velopack puts it
ShowInstDetails show
; A file that can't be written stops the setup instead of being skipped.
AllowSkipFiles off

; The page about privacy. It leaves each answer in a file of its own, which LedFx takes
; over when it starts (ledfx/setup_answers.py).
${Using:StrFunc} StrStr
; ${BST_CHECKED} or ${BST_UNCHECKED}; empty when the page was not shown
Var CrashReports
Var CrashReportsBefore
Var CrashReportsBox
Var LookForUpdates
Var LookForUpdatesBefore
Var LookForUpdatesBox

; What was answered before. Pushed: the name of the file, and the text in config.json
; that is a yes. Returns ${BST_CHECKED} or ${BST_UNCHECKED}.
Function ReadAnswer
  Exch $3
  Exch
  Exch $0
  StrCpy $4 ${BST_UNCHECKED}
  ; An answer that LedFx hasn't taken over yet counts before the config's.
  ClearErrors
  FileOpen $0 "$APPDATA\.ledfx\$0" r
  ${IfNot} ${Errors}
    FileRead $0 $1
    FileClose $0
    ${If} $1 == "yes"
      StrCpy $4 ${BST_CHECKED}
    ${EndIf}
  ${Else}
    ClearErrors
    FileOpen $0 "$APPDATA\.ledfx\config.json" r
    ${IfNot} ${Errors}
      ${Do}
        ClearErrors
        FileRead $0 $1
        ${If} ${Errors}
          ${Break}
        ${EndIf}
        ${StrStr} $2 $1 $3
        ${If} $2 != ""
          StrCpy $4 ${BST_CHECKED}
          ${Break}
        ${EndIf}
      ${Loop}
      FileClose $0
    ${EndIf}
  ${EndIf}
  Pop $0
  Pop $3
  Push $4
FunctionEnd

Function ShowPrivacy
  ${If} $CrashReports == ""
    Push "crash-reports-answer.txt"
    Push '"crash_reports": true'
    Call ReadAnswer
    Pop $CrashReportsBefore
    StrCpy $CrashReports $CrashReportsBefore
    Push "check-for-updates-answer.txt"
    Push '"check_for_updates": true'
    Call ReadAnswer
    Pop $LookForUpdatesBefore
    StrCpy $LookForUpdates $LookForUpdatesBefore
  ${EndIf}
  !insertmacro MUI_HEADER_TEXT "Your privacy" "What LedFx sends over the internet, and your choices."
  nsDialogs::Create 1018
  Pop $0
  nsDialogs::CreateControl EDIT "${DEFAULT_STYLES}|${WS_TABSTOP}|${WS_VSCROLL}|${ES_MULTILINE}|${ES_READONLY}" "${WS_EX_CLIENTEDGE}" 0 0 100% 86u ""
  Pop $1
  ; Line by line, as a string in NSIS holds only 1024 characters.
  InitPluginsDir
  File "/oname=$PLUGINSDIR\privacy.txt" "privacy.txt"
  FileOpen $2 "$PLUGINSDIR\privacy.txt" r
  ${Do}
    ClearErrors
    FileRead $2 $3
    ${If} ${Errors}
      ${Break}
    ${EndIf}
    ${TrimNewLines} $3 $3
    SendMessage $1 ${EM_REPLACESEL} 0 "STR:$3$\r$\n"
  ${Loop}
  FileClose $2
  SendMessage $1 ${EM_SETSEL} 0 0
  SendMessage $1 ${EM_SCROLLCARET} 0 0
  ${NSD_CreateCheckbox} 0 92u 100% 12u "&Send crash reports to LedFx's developers"
  Pop $CrashReportsBox
  ${NSD_SetState} $CrashReportsBox $CrashReports
  ${NSD_CreateCheckbox} 0 106u 100% 12u "&Look for new versions of LedFx about once a day"
  Pop $LookForUpdatesBox
  ${NSD_SetState} $LookForUpdatesBox $LookForUpdates
  ${NSD_CreateLabel} 12u 122u 100% 12u "You can change both later: see docs.ledfx.app/en/latest/privacy.html"
  Pop $0
  nsDialogs::Show
FunctionEnd

Function LeavePrivacy
  ${NSD_GetState} $CrashReportsBox $CrashReports
  ${NSD_GetState} $LookForUpdatesBox $LookForUpdates
FunctionEnd

; The 64-bit one: a 32-bit one takes Program Files in a shortcut for Program Files (x86).
!macro POWERSHELL ARGUMENTS
  ${DisableX64FSRedirection}
  nsExec::ExecToLog `"$SYSDIR\WindowsPowerShell\v1.0\powershell.exe" -NoProfile ${ARGUMENTS}`
  Pop $0
  ${EnableX64FSRedirection}
!macroend

; Through Explorer, so that LedFx never gets the rights of an administrator, also if
; somebody ran the setup as one.
Function RunLedFx
  Exec '"$WINDIR\explorer.exe" "$INSTDIR\current\LedFx.exe"'
FunctionEnd

; ------ The LedFx of before 3.0.0, for all users

Var OldVersion ; from Windows' list of programs; empty when none is in it
Var OldFolder

; Its setups wrote these keys from the first one (2.1.0) on. They go last, after the
; files: when a move stops halfway, the next run finds them and finishes it.
Function FindOldLedFx
  SetRegView 64
  ReadRegStr $OldVersion HKLM "${OLD_UNINST_KEY}" "DisplayVersion"
  ReadRegStr $0 HKLM "${OLD_APP_KEY}" ""
  StrCpy $OldFolder ""
  ${If} $OldVersion != ""
  ${AndIf} $0 != ""
    ${GetParent} $0 $OldFolder
  ${EndIf}
FunctionEnd

; Whether the old one can still run: $0 is "yes" or "no"
Function IsOldLedFxWhole
  StrCpy $0 "no"
  ${If} $OldFolder != ""
  ${AndIf} ${FileExists} "$OldFolder\LedFx.exe"
  ${AndIf} ${FileExists} "$OldFolder\_internal\*.*"
    StrCpy $0 "yes"
  ${EndIf}
FunctionEnd

Function ShowOldLedFx
  ${If} $OldVersion == ""
    Abort ; no page
  ${EndIf}
  !insertmacro MUI_HEADER_TEXT "The LedFx that you have" "LedFx ${PRODUCT_VERSION} replaces it."
  nsDialogs::Create 1018
  Pop $0
  ${NSD_CreateLabel} 0 0 100% 120u "LedFx $OldVersion is installed on this computer for all users.$\r$\n$\r$\nThe new LedFx is installed for you only, and updates no longer need an administrator. The installer removes the old one, and Windows asks for your permission to do so.$\r$\n$\r$\nYour settings and lights are kept.$\r$\n$\r$\nIf you say No, the old LedFx stays as it is, and the new one isn't installed."
  Pop $0
  nsDialogs::Show
FunctionEnd

; Sets $0 to "yes" when the old one is in Program Files, and no link leads there. Else "no"
Function IsInProgramFiles
  StrCpy $0 "no"
  System::Call 'kernel32::GetFullPathNameW(w "$OldFolder", i ${NSIS_MAX_STRLEN}, w .r1, p 0)'
  ${Do}
    System::Call 'kernel32::GetFileAttributesW(w r1) i .r2'
    IntOp $2 $2 & 0x400 ; FILE_ATTRIBUTE_REPARSE_POINT
    ${If} $2 <> 0
      StrCpy $0 "no"
      Return
    ${EndIf}
    ${If} $1 == $PROGRAMFILES64
      StrCpy $0 "yes"
    ${EndIf}
    ${GetParent} $1 $1
    StrLen $2 $1
  ${LoopUntil} $2 <= 2 ; C:
FunctionEnd

; Sets $0 to "yes" when the old one is in the folder of the new one, also by another
; name of it.
Function IsInTheNewFolder
  StrCpy $0 "no"
  ${If} $OldFolder == ""
  ${OrIfNot} ${FileExists} "$INSTDIR\*.*"
    Return
  ${EndIf}
  FileOpen $1 "$INSTDIR\ledfx-setup.tmp" w
  FileClose $1
  StrCpy $1 $OldFolder
  ${Do}
    ${If} ${FileExists} "$1\ledfx-setup.tmp"
    ${OrIf} $1 == $INSTDIR
      StrCpy $0 "yes"
    ${EndIf}
    ${GetParent} $1 $1
    StrLen $2 $1
  ${LoopUntil} $2 <= 2 ; C:
  Delete "$INSTDIR\ledfx-setup.tmp"
FunctionEnd

; The name that a file has without links and short names: from $R0, to $R0
Function GetRealName
  System::Call 'kernel32::CreateFileW(w R0, i 0, i 7, p 0, i 3, i 0, p 0) p .R1'
  StrCpy $R0 ""
  ${If} $R1 <> -1
    System::Call 'kernel32::GetFinalPathNameByHandleW(p R1, w .R0, i ${NSIS_MAX_STRLEN}, i 0)'
    System::Call 'kernel32::CloseHandle(p R1)'
  ${EndIf}
FunctionEnd

; Closes the old LedFx, for whoever it runs, and no other LedFx.
Function CloseOldLedFx
  StrCpy $R0 "$OldFolder\LedFx.exe"
  Call GetRealName
  StrCpy $R2 $R0
  ${If} $R2 == ""
    Return
  ${EndIf}
  System::Call 'ntdll::RtlAdjustPrivilege(i 20, i 1, i 0, *i .R3)' ; for programs of other users
  System::Call 'kernel32::CreateToolhelp32Snapshot(i 2, i 0) p .R4' ; TH32CS_SNAPPROCESS
  System::Call '*(&i556) p .R5' ; a PROCESSENTRY32W, which starts with its size
  System::Call '*$R5(i 556)'
  System::Call 'kernel32::Process32FirstW(p R4, p R5) i .R6'
  ${DoWhile} $R6 <> 0
    System::Call '*$R5(i, i, i .R7, p, i, i, i, i, i, &w260 .R8)'
    ${If} $R8 == "LedFx.exe"
      ; To ask for its path, to close it and to wait for that
      System::Call 'kernel32::OpenProcess(i 0x101001, i 0, i R7) p .R9'
      ${If} $R9 <> 0
        StrCpy $R0 ""
        System::Call 'kernel32::QueryFullProcessImageNameW(p R9, i 0, w .R0, *i ${NSIS_MAX_STRLEN})'
        Call GetRealName
        ${If} $R0 == $R2
          System::Call 'kernel32::TerminateProcess(p R9, i 1)'
          System::Call 'kernel32::WaitForSingleObject(p R9, i 10000)'
        ${EndIf}
        System::Call 'kernel32::CloseHandle(p R9)'
      ${EndIf}
    ${EndIf}
    System::Call 'kernel32::Process32NextW(p R4, p R5) i .R6'
  ${Loop}
  System::Free $R5
  System::Call 'kernel32::CloseHandle(p R4)'
FunctionEnd

; Removes the folder that was pushed, and links in it as links.
Function RemoveFolder
  Exch $0
  Push $1
  Push $2
  Push $3
  System::Call 'kernel32::GetFileAttributesW(w r0) i .r3'
  IntOp $3 $3 & 0x400 ; FILE_ATTRIBUTE_REPARSE_POINT
  ${If} $3 = 0
    FindFirst $1 $2 "$0\*.*"
    ${DoWhile} $2 != ""
      ${If} $2 != "."
      ${AndIf} $2 != ".."
        System::Call 'kernel32::GetFileAttributesW(w "$0\$2") i .r3'
        IntOp $3 $3 & 0x10 ; FILE_ATTRIBUTE_DIRECTORY
        ${If} $3 = 0
          Delete "$0\$2"
        ${Else}
          Push "$0\$2"
          Call RemoveFolder
        ${EndIf}
      ${EndIf}
      FindNext $1 $2
    ${Loop}
    FindClose $1
  ${EndIf}
  RMDir "$0"
  Pop $3
  Pop $2
  Pop $1
  Pop $0
FunctionEnd

; From Program Files: LedFx's own files, and nothing else that is in the folder. Windows
; renames _internal only when no program uses a file in it. So LedFx goes, or stays as it
; was.
Function RemoveOldFiles
  Push "$OldFolder\_internal.old"
  Call RemoveFolder
  StrCpy $1 0
  ${DoWhile} ${FileExists} "$OldFolder\_internal\*.*"
    ${If} $1 = 20
      Return
    ${EndIf}
    IntOp $1 $1 + 1
    Rename "$OldFolder\_internal" "$OldFolder\_internal.old"
    Sleep 500
  ${Loop}
  ${For} $1 1 20 ; Windows can hold it for a moment after LedFx is closed
    Delete "$OldFolder\LedFx.exe"
    ${IfNot} ${FileExists} "$OldFolder\LedFx.exe"
      ${Break}
    ${EndIf}
    Sleep 200
  ${Next}
  ${If} ${FileExists} "$OldFolder\LedFx.exe"
    Rename "$OldFolder\_internal.old" "$OldFolder\_internal"
    Return
  ${EndIf}
  Push "$OldFolder\_internal.old"
  Call RemoveFolder
  Delete "$OldFolder\LedFx.url"
  Delete "$OldFolder\uninst.exe"
  RMDir "$OldFolder"
FunctionEnd

; From any other folder: the file that was pushed, if it is itself at that path, and no
; link leads there.
Function RemoveOldFile
  Exch $0
  System::Call 'kernel32::GetFullPathNameW(w "$OldFolder\$0", i ${NSIS_MAX_STRLEN}, w .r1, p 0)'
  ${For} $2 1 20 ; Windows can hold it for a moment after LedFx is closed
    ; To delete it; a link itself instead of what it leads to
    System::Call 'kernel32::CreateFileW(w r1, i 0x10000, i 7, p 0, i 3, i 0x200000, p 0) p .r3'
    ${If} $3 <> -1
    ${OrIfNot} ${FileExists} $1
      ${Break}
    ${EndIf}
    Sleep 200
  ${Next}
  ${If} $3 <> -1
    StrCpy $0 ""
    System::Call 'kernel32::GetFinalPathNameByHandleW(p r3, w .r0, i ${NSIS_MAX_STRLEN}, i 0)'
    StrCpy $0 $0 "" 4 ; without the prefix for long paths
    ${If} $0 == $1
      System::Call 'kernel32::SetFileInformationByHandle(p r3, i 4, *i 1, i 1)' ; delete it
    ${EndIf}
    System::Call 'kernel32::CloseHandle(p r3)'
  ${EndIf}
  Pop $0
FunctionEnd

; Runs in a second copy of this setup, as an administrator. It doesn't use the old
; uninstaller: up to 2.2.0 that one asks two questions, also when it should be silent.
; When LedFx isn't in Program Files, most of its files stay.
Function RemoveOldLedFx
  Call FindOldLedFx
  ${If} $OldVersion == ""
    Return
  ${EndIf}
  ${If} $OldFolder != ""
    Call CloseOldLedFx
    Call IsInProgramFiles
    ${If} $0 == "yes"
      Call RemoveOldFiles
      ${If} ${FileExists} "$OldFolder\LedFx.exe"
        Return
      ${EndIf}
    ${Else}
      Push "LedFx.exe"
      Call RemoveOldFile
      Push "uninst.exe"
      Call RemoveOldFile
    ${EndIf}
  ${EndIf}
  SetShellVarContext all
  Call RemoveOldMenu
  Delete "$DESKTOP\LedFx.lnk"
  SetShellVarContext current
  DeleteRegValue HKLM "${RUN_KEY}" "LedFx"
  DeleteRegValue HKLM "${APPROVED_KEY}" "LedFx"
  DeleteRegKey HKLM "${OLD_APP_KEY}"
  DeleteRegKey HKLM "${OLD_UNINST_KEY}"
FunctionEnd

Function RemoveOldMenu
  Delete "$SMPROGRAMS\LedFx\Uninstall.lnk"
  Delete "$SMPROGRAMS\LedFx\Website.lnk"
  Delete "$SMPROGRAMS\LedFx\LedFx.lnk"
  RMDir "$SMPROGRAMS\LedFx"
FunctionEnd

; ------ What the setup installs

Var WasThere ; "yes" when the setup runs over a LedFx that it installed before

!macro STOP TEXT
  CopyFiles /SILENT "$PLUGINSDIR\desktop.lnk" "$DESKTOP\LedFx.lnk"
  MessageBox MB_ICONSTOP "${TEXT}" /SD IDOK
  Abort "${TEXT}"
!macroend

; First the new LedFx, and then the old one goes: whatever fails, there is one.
Section "LedFx" SEC01
  SectionIn RO
  AddSize 370000 ; what Velopack's setup unpacks, beside its own size
  InitPluginsDir
  SetOutPath "$PLUGINSDIR"
  File "/oname=velopack-setup.exe" "..\dist\velopack\LedFx-win-Setup.exe"
  File "move_shortcuts.ps1"
  Call IsInTheNewFolder
  ${If} $0 == "yes"
    !insertmacro STOP "LedFx $OldVersion is in $OldFolder, where the new one needs to go. First uninstall it in Windows Settings, under Apps. Then run this installer again. Your settings are kept."
  ${EndIf}
  ${If} ${FileExists} "$INSTDIR\current\LedFx.exe"
    StrCpy $WasThere "yes"
  ${EndIf}
  ; The new icons get the options of the old ones: move_shortcuts.ps1
  SetShellVarContext all
  CopyFiles /SILENT "$DESKTOP\LedFx.lnk" "$PLUGINSDIR\desktop of all.lnk"
  CopyFiles /SILENT "$SMPROGRAMS\LedFx\LedFx.lnk" "$PLUGINSDIR\menu of all.lnk"
  SetShellVarContext current
  CopyFiles /SILENT "$DESKTOP\LedFx.lnk" "$PLUGINSDIR\desktop.lnk"
  CopyFiles /SILENT "$SMPROGRAMS\LedFx\LedFx.lnk" "$PLUGINSDIR\menu.lnk"
  ${If} $OldVersion != ""
    ; Setups up to 2.2.0 made it in the user's own profile, where the new one goes.
    Delete "$DESKTOP\LedFx.lnk"
  ${EndIf}

  DetailPrint "Installing LedFx ${PRODUCT_VERSION}"
  StrCpy $0 "not started"
  ExecWait '"$PLUGINSDIR\velopack-setup.exe" --silent' $0
  ${If} $0 != 0
  ${OrIfNot} ${FileExists} "$INSTDIR\current\LedFx.exe"
    DetailPrint "Velopack's installer returned $0. Its log is in $LOCALAPPDATA\velopack."
    !insertmacro STOP "LedFx ${PRODUCT_VERSION} couldn't be installed. It needs 450 MB of free disk space. Any LedFx that you had before is still installed."
  ${EndIf}

  ${If} $OldVersion != ""
    DetailPrint "Removing LedFx $OldVersion. Windows will ask for your permission."
    ExecShellWait "runas" "$EXEPATH" "/REMOVEOLD"
    ReadRegStr $1 HKLM "${OLD_UNINST_KEY}" "DisplayVersion"
    Call IsOldLedFxWhole
    ${If} $1 != ""
    ${AndIf} $0 == "yes"
      ${If} $WasThere == ""
        DetailPrint "LedFx $OldVersion is still installed, so the new one is being removed"
        ExecWait '"$INSTDIR\Update.exe" --uninstall --silent'
        Sleep 5000 ; after 3 seconds it deletes the folder once more: not that of a second try
      ${EndIf}
      !insertmacro STOP "LedFx $OldVersion is still installed, unchanged. Either Windows didn't get your permission to remove it, or another program is using its files.$\r$\n$\r$\nTo install LedFx ${PRODUCT_VERSION}, run this installer again, and say Yes when Windows asks."
    ${EndIf}
    ${If} $1 != ""
      MessageBox MB_ICONINFORMATION "LedFx ${PRODUCT_VERSION} is installed. LedFx $OldVersion can't run anymore, but Windows still lists it. Run this installer again to remove the rest, and say Yes when Windows asks." /SD IDOK
    ${EndIf}
    Call RemoveOldMenu
  ${EndIf}

  !insertmacro POWERSHELL '-ExecutionPolicy RemoteSigned -File "$PLUGINSDIR\move_shortcuts.ps1" "$OldFolder\LedFx.exe" "$INSTDIR\current" "$PLUGINSDIR"'
  ${If} $0 != 0
    MessageBox MB_ICONINFORMATION "LedFx ${PRODUCT_VERSION} is installed, but not all of your old icons could be updated. If one of them doesn't start LedFx, create it again from LedFx's icon on the desktop." /SD IDOK
  ${EndIf}

  ${If} $OldFolder != ""
    ${If} ${FileExists} "$OldFolder\LedFx.exe"
    ${OrIf} ${FileExists} "$OldFolder\_internal\*.*"
    ${OrIf} ${FileExists} "$OldFolder\_internal.old\*.*"
      DetailPrint "Some files of the old LedFx are still in $OldFolder"
      MessageBox MB_ICONINFORMATION "LedFx ${PRODUCT_VERSION} is installed. Some files of the old LedFx are still in $OldFolder.$\r$\n$\r$\nYou can delete the folders _internal and _internal.old and the files LedFx.exe, LedFx.url and uninst.exe, if they are there. Leave everything else: it doesn't belong to LedFx." /SD IDOK
    ${EndIf}
  ${EndIf}
  ; Written below if "Start on login" is ticked
  DeleteRegValue HKCU "${RUN_KEY}" "LedFx"
  DeleteRegValue HKCU "${APPROVED_KEY}" "LedFx"
SectionEnd

Section /o "Start on login" SEC02
  ; ledfx/windows_app.py reads and writes the same
  WriteRegStr HKCU "${RUN_KEY}" "LedFx" '"$INSTDIR\current\LedFx.exe"'
SectionEnd

; Only a changed answer: LedFx still asks somebody who left a box alone, and an
; update takes back nothing. A silent install shows no page and writes nothing.
!macro LEAVE_ANSWER NAME ANSWER BEFORE
  ${If} ${ANSWER} != ${BEFORE}
    CreateDirectory "$APPDATA\.ledfx"
    FileOpen $0 "$APPDATA\.ledfx\${NAME}" w
    ${If} ${ANSWER} == ${BST_CHECKED}
      FileWrite $0 "yes"
    ${Else}
      FileWrite $0 "no"
    ${EndIf}
    FileClose $0
  ${EndIf}
!macroend
Section -Answers
  !insertmacro LEAVE_ANSWER "crash-reports-answer.txt" $CrashReports $CrashReportsBefore
  !insertmacro LEAVE_ANSWER "check-for-updates-answer.txt" $LookForUpdates $LookForUpdatesBefore
SectionEnd

; Ticks "Start on login" if it is on, unless somebody turned it off in Windows: then the
; first byte there is odd.
!macro KEEP_LOGIN ROOT HANDLE
  ReadRegStr $0 ${ROOT} "${RUN_KEY}" "LedFx"
  ${If} $0 != ""
    System::Call '*(&i12 0) p .r1'
    ; 0x10008: a REG_BINARY, in the 64-bit registry
    System::Call 'advapi32::RegGetValueW(p ${HANDLE}, w "${APPROVED_KEY}", w "LedFx", i 0x10008, p 0, p r1, *i 12) i .r2'
    System::Call '*$1(&i1 .r2)'
    System::Free $1
    IntOp $2 $2 & 1
    ${If} $2 = 0
      !insertmacro SelectSection ${SEC02}
    ${EndIf}
  ${EndIf}
!macroend

Function .onInit
  ${GetParameters} $0
  ClearErrors
  ${GetOptions} $0 "/REMOVEOLD" $1
  ${IfNot} ${Errors}
    SetSilent silent
    Call RemoveOldLedFx
    Quit
  ${EndIf}
  StrCpy $INSTDIR "$LOCALAPPDATA\LedFx" ; also with /D=: Velopack has no other
  Call FindOldLedFx
  !insertmacro KEEP_LOGIN HKLM 0x80000002
  !insertmacro KEEP_LOGIN HKCU 0x80000001
FunctionEnd

; Section descriptions
!insertmacro MUI_FUNCTION_DESCRIPTION_BEGIN
  !insertmacro MUI_DESCRIPTION_TEXT ${SEC01} "Installs LedFx, with icons on the desktop and in the Start menu. This part is always installed."
  !insertmacro MUI_DESCRIPTION_TEXT ${SEC02} "Starts LedFx whenever you sign in to Windows. You can switch this off later in Windows Settings, under Apps, then Startup."
!insertmacro MUI_FUNCTION_DESCRIPTION_END
