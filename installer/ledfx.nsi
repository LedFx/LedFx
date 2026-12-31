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
; A larger window, so that people can read without scrolling
!system 'python larger_window.py "${NSISDIR}\Contrib\UIs\modern.exe" ..\dist\window.exe' = 0
!define MUI_UI "..\dist\window.exe"

; Welcome page. Its lines end as in an ini file: NSIS keeps the text in one.
!define MUI_WELCOMEPAGE_TEXT "This installs LedFx ${PRODUCT_VERSION} on this computer for you only. Anyone else who uses this computer needs to run this installer themselves.\r\n\r\nIf LedFx is running, the installer closes it.\r\n\r\nYour settings are kept.\r\n\r\n$_CLICK"
!define MUI_PAGE_CUSTOMFUNCTION_PRE FillWindow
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
!define MUI_FINISHPAGE_SHOWREADME
!define MUI_FINISHPAGE_SHOWREADME_FUNCTION OpenFirstSteps
!define MUI_FINISHPAGE_SHOWREADME_TEXT "&Show the first steps in your browser"
!define MUI_PAGE_CUSTOMFUNCTION_PRE FillWindow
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

; The first and the last page have their own sizes, for NSIS's own window: here for the
; larger one. The picture keeps its proportions. Less than 0 counts from the other edge.
Function FillWindow
  !insertmacro MUI_INSTALLOPTIONS_WRITE "ioSpecial.ini" "Field 1" "Right" "137"
  !insertmacro MUI_INSTALLOPTIONS_WRITE "ioSpecial.ini" "Field 1" "Bottom" "-1"
  !macro BESIDE_THE_PICTURE FIELD
    !insertmacro MUI_INSTALLOPTIONS_WRITE "ioSpecial.ini" "Field ${FIELD}" "Left" "148"
    !insertmacro MUI_INSTALLOPTIONS_WRITE "ioSpecial.ini" "Field ${FIELD}" "Right" "-16"
  !macroend
  !insertmacro BESIDE_THE_PICTURE 2
  !insertmacro BESIDE_THE_PICTURE 3
  !insertmacro BESIDE_THE_PICTURE 4
  !insertmacro BESIDE_THE_PICTURE 5
FunctionEnd

; The page about privacy. It leaves each answer in a file of its own, which LedFx takes
; over when it starts (ledfx/setup_answers.py).
${Using:StrFunc} StrStr
; Each answer is "yes", "no", or empty while nobody has answered. LedFx then asks.
Var CrashReports
Var CrashReportsBefore
Var CrashReportsYes ; the buttons
Var CrashReportsNo
Var LookForUpdates
Var LookForUpdatesBefore
Var LookForUpdatesYes
Var LookForUpdatesNo

; What was answered before. Pushed: the name of the file, and the setting in config.json.
; Returns the answer.
Function ReadAnswer
  Exch $3
  Exch
  Exch $0
  StrCpy $4 ""
  ; An answer that LedFx hasn't taken over yet counts before the config's.
  ClearErrors
  FileOpen $0 "$APPDATA\.ledfx\$0" r
  ${IfNot} ${Errors}
    FileRead $0 $1
    FileClose $0
    ${If} $1 == "yes"
    ${OrIf} $1 == "no"
      StrCpy $4 $1
    ${EndIf}
  ${EndIf}
  ${If} $4 == ""
    ClearErrors
    FileOpen $0 "$APPDATA\.ledfx\config.json" r
    ${IfNot} ${Errors}
      ${Do}
        ClearErrors
        FileRead $0 $1
        ${If} ${Errors}
          ${Break}
        ${EndIf}
        ${StrStr} $2 $1 '"$3": true'
        ${If} $2 != ""
          StrCpy $4 "yes"
          ${Break}
        ${EndIf}
        ${StrStr} $2 $1 '"$3": false'
        ${If} $2 != ""
          StrCpy $4 "no"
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

Function ReadAnswers
  Push "crash-reports-answer.txt"
  Push "crash_reports"
  Call ReadAnswer
  Pop $CrashReportsBefore
  StrCpy $CrashReports $CrashReportsBefore
  Push "check-for-updates-answer.txt"
  Push "check_for_updates"
  Call ReadAnswer
  Pop $LookForUpdatesBefore
  StrCpy $LookForUpdates $LookForUpdatesBefore
FunctionEnd

; A question in a box of its own: what a yes means, in as many LINES as are needed, and
; below them Yes and No. Screen readers read the box's title as the name of the two.
; Neither is chosen without an answer: Tab only goes to them, and Space or an arrow key
; chooses. TOP is in dialog units, as all that is computed from it.
!macro ASK TOP LINES QUESTION EXPLANATION YES NO ANSWER
  !define /math EXPLANATION_TOP ${TOP} + 11
  !define /math EXPLANATION_HEIGHT ${LINES} * 8
  !define /math BUTTONS_TOP ${EXPLANATION_TOP} + ${EXPLANATION_HEIGHT}
  !define /redef /math BUTTONS_TOP ${BUTTONS_TOP} + 3
  !define /math BOX_HEIGHT ${EXPLANATION_HEIGHT} + 29
  ${NSD_CreateGroupBox} 0 ${TOP}u 100% ${BOX_HEIGHT}u "${QUESTION}"
  Pop $0
  ${NSD_AddStyle} $0 ${WS_GROUP}
  ${NSD_CreateLabel} 7u ${EXPLANATION_TOP}u -14u ${EXPLANATION_HEIGHT}u "${EXPLANATION}"
  Pop $0
  ${NSD_CreateFirstRadioButton} 7u ${BUTTONS_TOP}u 50u 11u "Yes"
  Pop ${YES}
  ${NSD_CreateAdditionalRadioButton} 61u ${BUTTONS_TOP}u 50u 11u "No"
  Pop ${NO}
  ${If} ${ANSWER} == "yes"
    ${NSD_Check} ${YES}
  ${ElseIf} ${ANSWER} == "no"
    ${NSD_Check} ${NO}
    ${NSD_Uncheck} ${YES} ; so that Tab goes to No
  ${EndIf}
  !undef EXPLANATION_TOP EXPLANATION_HEIGHT BUTTONS_TOP BOX_HEIGHT
!macroend

!macro KEEP_ANSWER YES NO ANSWER
  ${NSD_GetState} ${YES} $0
  ${If} $0 = ${BST_CHECKED}
    StrCpy ${ANSWER} "yes"
  ${EndIf}
  ${NSD_GetState} ${NO} $0
  ${If} $0 = ${BST_CHECKED}
    StrCpy ${ANSWER} "no"
  ${EndIf}
!macroend

Function ShowPrivacy
  !insertmacro MUI_HEADER_TEXT "Your privacy" "What LedFx sends over the internet, and your choices."
  nsDialogs::Create 1018
  Pop $0
  ; docs/privacy.md has the whole of it: what stands here must be true there too.
  !insertmacro ASK 0 3 "Send crash reports to LedFx's developers?" \
    "When something goes wrong, LedFx sends a report to its developers through Sentry (sentry.io): your version of LedFx, the kind of system and error, where in the code it happened, and the steps before it. Messages are left out, because they can contain names and addresses." \
    $CrashReportsYes $CrashReportsNo $CrashReports
  !insertmacro ASK 59 2 "Look for new versions of LedFx?" \
    "LedFx asks GitHub for the latest release when it starts, and about once a day while it runs. It never installs anything automatically." \
    $LookForUpdatesYes $LookForUpdatesNo $LookForUpdates
  ${NSD_CreateLabel} 0 111u 100% 8u "If you don't choose, LedFx will ask you when you open it. You can change your answers later."
  Pop $0
  ${NSD_AddStyle} $0 ${WS_GROUP}
  ${NSD_CreateLabel} 0 126u 100% 24u "LedFx needs no account and collects no usage statistics. It only goes online for other things that you set up, such as album covers or a picture from the web. The other side always sees your IP address."
  Pop $0
  ; Windows' own link: Enter opens it, where nsDialogs' link would let Enter press Next.
  System::Call 'comctl32::InitCommonControlsEx(*l 0x800000000008)' ; ICC_LINK_CLASS
  nsDialogs::CreateControl SysLink "${DEFAULT_STYLES}|${WS_TABSTOP}|${WS_GROUP}" 0 0 157u 150u 10u "<a>Read exactly what LedFx sends</a>"
  Pop $0
  ${NSD_OnNotify} $0 OpenPrivacy
  ${NSD_OnBack} LeavePrivacy
  nsDialogs::Show
FunctionEnd

; Next and Back
Function LeavePrivacy
  !insertmacro KEEP_ANSWER $CrashReportsYes $CrashReportsNo $CrashReports
  !insertmacro KEEP_ANSWER $LookForUpdatesYes $LookForUpdatesNo $LookForUpdates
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

; The browser too
!define NM_CLICK -2
!define NM_RETURN -4
!macro OPEN_DOCS PAGE
  Exec '"$WINDIR\explorer.exe" "https://docs.ledfx.app/en/${DOCS}/${PAGE}"'
!macroend
Function OpenPrivacy
  Pop $0 ; the link
  Pop $1 ; what happened
  Pop $2
  ${If} $1 = ${NM_CLICK}
  ${OrIf} $1 = ${NM_RETURN}
    !insertmacro OPEN_DOCS "privacy.html"
  ${EndIf}
FunctionEnd
Function OpenFirstSteps
  !insertmacro OPEN_DOCS "guide/first_steps.html"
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

; Only a changed answer: LedFx still asks somebody who didn't choose, and an update
; takes back nothing. A silent install shows no page and writes nothing.
!macro LEAVE_ANSWER NAME ANSWER BEFORE
  ${If} ${ANSWER} != ${BEFORE}
    CreateDirectory "$APPDATA\.ledfx"
    FileOpen $0 "$APPDATA\.ledfx\${NAME}" w
    FileWrite $0 ${ANSWER}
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
  Call ReadAnswers
  Call FindOldLedFx
  !insertmacro KEEP_LOGIN HKLM 0x80000002
  !insertmacro KEEP_LOGIN HKCU 0x80000001
FunctionEnd

; Section descriptions
!insertmacro MUI_FUNCTION_DESCRIPTION_BEGIN
  !insertmacro MUI_DESCRIPTION_TEXT ${SEC01} "Installs LedFx, with icons on the desktop and in the Start menu. This part is always installed."
  !insertmacro MUI_DESCRIPTION_TEXT ${SEC02} "Starts LedFx whenever you sign in to Windows. You can switch this off later in Windows Settings, under Apps, then Startup."
!insertmacro MUI_FUNCTION_DESCRIPTION_END
