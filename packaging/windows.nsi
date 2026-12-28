Unicode true
RequestExecutionLevel user
ManifestDPIAware true
SetCompressor zlib
SetDatablockOptimize off
CRCCheck force
Name "Natsum"
Caption "Natsum ${VERSION}"
OutFile "${OUTPUT}"
InstallDir "$LOCALAPPDATA\Programs\Natsum"
AutoCloseWindow true
ShowInstDetails nevershow
ShowUninstDetails nevershow
VIProductVersion "${VERSION}.${BUILD}"
VIAddVersionKey "CompanyName" "Natsummerance"
VIAddVersionKey "FileDescription" "Natsum Installer"
VIAddVersionKey "ProductName" "Natsum"
VIAddVersionKey "FileVersion" "${VERSION}"
VIAddVersionKey "ProductVersion" "${VERSION}"
VIAddVersionKey "LegalCopyright" "Natsum contributors"

!include "MUI2.nsh"
!include "x64.nsh"
!include "WinVer.nsh"
!include "FileFunc.nsh"
!define APP_KEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\Natsum"
!define MUI_ICON "${ICON}"
!define MUI_UNICON "${ICON}"
!define MUI_PAGE_CUSTOMFUNCTION_PRE DirectoryPage
!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "SimpChinese"
!insertmacro MUI_LANGUAGE "English"

LangString NeedOS ${LANG_SIMPCHINESE} "请选择 Windows 10 或更高版本的 64 位电脑。"
LangString NeedOS ${LANG_ENGLISH} "Natsum runs on Windows 10 or later (x64)."
LangString Preparing ${LANG_SIMPCHINESE} "正在准备 Natsum 和内置工具…"
LangString Preparing ${LANG_ENGLISH} "Preparing Natsum and its built-in tools…"
LangString Busy ${LANG_SIMPCHINESE} "请先退出正在运行的 Natsum 再更新。现有会话和项目已保留。"
LangString Busy ${LANG_ENGLISH} "Quit Natsum before updating. Your sessions and projects have been kept."
LangString Failed ${LANG_SIMPCHINESE} "未能完成安装。请检查可用磁盘空间并重新下载安装包。"
LangString Failed ${LANG_ENGLISH} "Setup could not finish. Check available disk space and download the installer again."
LangString Unexpected ${LANG_SIMPCHINESE} "安装目录里有其他文件，未进行覆盖。请先检查 $INSTDIR。"
LangString Unexpected ${LANG_ENGLISH} "The installation directory belongs to another program. Check $INSTDIR first."

Var Stage
Var Previous
Var ErrorMessage
Var FailureCode
Var Mutex
Var Registered
Var Reopen
Var Parent

Function FindDrive
  StrCpy $0 $WINDIR 3
  StrCmp $9 $0 skip
  System::Call 'kernel32::GetVolumeInformationW(w r9,p 0,i 0,p 0,p 0,p 0,w .r2,i 32)i.r1'
  StrCmp $1 0 skip
  StrCmp $2 "NTFS" 0 skip
  System::Call 'kernel32::GetDiskFreeSpaceExW(w r9,*l .r3,p 0,p 0)i.r1'
  StrCmp $1 0 skip
  System::Int64Op $3 / 1048576
  Pop $4
  IntCmp $4 8192 check skip check
check:
  IfFileExists "$9Natsum\*.*" skip
  ClearErrors
  GetTempFileName $5 "$9"
  IfErrors skip
  Delete "$5"
  StrCpy $INSTDIR "$9Natsum\App"
  Push "StopGetDrives"
  Return
skip:
  Push ""
FunctionEnd

Function DirectoryPage
  StrCmp $Registered "" choose
  Abort
choose:
FunctionEnd

Function .onInit
  SetShellVarContext current
  ${IfNot} ${RunningX64}
  ${OrIfNot} ${AtLeastWin10}
    MessageBox MB_ICONSTOP|MB_OK "$(NeedOS)" /SD IDOK
    SetErrorLevel 2
    Abort
  ${EndIf}
  SetRegView 64
  ; The updater starts setup just before the desktop exits. Wait only for
  ; that PID and never terminate this or any other running session.
  ${GetParameters} $0
  ClearErrors
  ${GetOptions} $0 "/NATSUM_REOPEN=" $Reopen
  ClearErrors
  ${GetOptions} $0 "/NATSUM_UPDATE_PID=" $1
  IfErrors initReady
  IntCmp $1 0 initReady initReady
  System::Call 'kernel32::OpenProcess(i 0x100000,i 0,i r1)p.r2'
  StrCmp $2 0 initReady
  System::Call 'kernel32::WaitForSingleObject(p r2,i 90000)i.r3'
  System::Call 'kernel32::CloseHandle(p r2)'
  StrCmp $3 0 initReady
  SetErrorLevel 3
  Abort
initReady:
  ClearErrors
  ReadRegStr $0 HKCU "${APP_KEY}" "DisplayName"
  StrCmp $0 "Natsum" 0 fresh
  ReadRegStr $Registered HKCU "${APP_KEY}" "InstallLocation"
  StrCmp $Registered "" 0 checkRegistered
  IfFileExists "$LOCALAPPDATA\Programs\Natsum\Windows.ps1" 0 fresh
  StrCpy $Registered "$LOCALAPPDATA\Programs\Natsum"
checkRegistered:
  IfFileExists "$Registered\.natsum-install" installed
  IfFileExists "$Registered\Windows.ps1" installed
fresh:
  StrCpy $Registered ""
  StrCmp $INSTDIR "$LOCALAPPDATA\Programs\Natsum" 0 ready
  ${GetDrives} "HDD" FindDrive
  Goto ready
installed:
  StrCpy $INSTDIR "$Registered"
ready:
  System::Call 'kernel32::CreateMutexW(p 0,i 0,w "Local\Natsum.Desktop.Install")p.r0 ?e'
  Pop $1
  StrCpy $Mutex $0
  ${If} $1 = 183
    SetErrorLevel 3
    Abort
  ${EndIf}
FunctionEnd

Section "Natsum"
  SetRegView 64
  StrCpy $FailureCode 5
  ${GetParent} "$INSTDIR" $Parent
  StrCmp $Parent "" unexpected
  StrCpy $0 $INSTDIR 2
  StrCpy $1 $INSTDIR 2 1
  StrCmp $1 ":\" 0 unexpected
  CreateDirectory "$Parent"
  ; A previous release is recognized by its own registration and product
  ; markers. The sibling staging tree never contains the user's data.
  IfFileExists "$INSTDIR\*.*" 0 create_stage
  StrCmp $INSTDIR $Registered existing
  ; The user may select an empty folder. Never take over an existing tree.
  ClearErrors
  RMDir "$INSTDIR"
  IfErrors unexpected
  Goto create_stage
existing:
  ReadRegStr $0 HKCU "${APP_KEY}" "DisplayName"
  StrCmp $0 "Natsum" 0 unexpected
  IfFileExists "$INSTDIR\.natsum-install" create_stage
  IfFileExists "$INSTDIR\Windows.ps1" 0 unexpected
  IfFileExists "$INSTDIR\uninstall.ps1" 0 unexpected
  Goto create_stage
unexpected:
  MessageBox MB_ICONSTOP|MB_OK "$(Unexpected)" /SD IDOK
  SetErrorLevel 4
  Quit
create_stage:
  StrCpy $ErrorMessage "$(Failed)"
  ClearErrors
  GetTempFileName $Stage "$Parent"
  IfErrors unexpected
  Delete "$Stage"
  SetOutPath "$Stage"
  ClearErrors
  File /r "${PAYLOAD}/*"
  IfErrors failure
  WriteUninstaller "$Stage\Uninstall.exe"
  IfErrors failure
  nsExec::ExecToStack '"$Stage\resources\python\python.exe" -I -B -X utf8 "$Stage\resources\windows_locations.py" check-install "$INSTDIR"'
  Pop $0
  Pop $1
  StrCmp $0 "0" ready_to_prepare
  StrCpy $FailureCode 6
  StrCpy $ErrorMessage "$(Unexpected)"
  Goto failure
ready_to_prepare:
  DetailPrint "$(Preparing)"
  ; The private interpreter verifies both hashes and atomically extracts the
  ; versioned runtime while the progress window is still visible.
  nsExec::ExecToStack '"$Stage\resources\python\python.exe" -I -B -X utf8 "$Stage\resources\desktop.py" --prepare --install-location "$INSTDIR"'
  Pop $0
  Pop $1
  StrCmp $0 "0" prepared
  DetailPrint "$1"
  StrCpy $FailureCode 7
  Goto failure
prepared:
  SetOutPath "$Parent"
  IfFileExists "$INSTDIR\*.*" 0 promote
  ClearErrors
  GetTempFileName $Previous "$Parent"
  IfErrors failure
  Delete "$Previous"
  IfErrors failure
  ; Electron's helpers may hold mapped files briefly after the main PID
  ; exits. Never terminate anything or remove a still-running installation.
  StrCpy $4 48
wait_for_release:
  ClearErrors
  Rename "$INSTDIR" "$Previous"
  IfErrors 0 promote
  Sleep 250
  IntOp $4 $4 - 1
  IntCmp $4 0 busy busy wait_for_release
promote:
  ClearErrors
  Rename "$Stage" "$INSTDIR"
  IfErrors restore
  SetOutPath "$INSTDIR"
  ClearErrors
  CreateShortCut "$SMPROGRAMS\Natsum.lnk" "$INSTDIR\Natsum.exe" "" "$INSTDIR\Natsum.exe" 0
  WriteRegStr HKCU "${APP_KEY}" "DisplayName" "Natsum"
  WriteRegStr HKCU "${APP_KEY}" "DisplayVersion" "${VERSION}"
  WriteRegStr HKCU "${APP_KEY}" "DisplayIcon" "$INSTDIR\Natsum.exe,0"
  WriteRegStr HKCU "${APP_KEY}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKCU "${APP_KEY}" "Publisher" "Natsummerance"
  WriteRegStr HKCU "${APP_KEY}" "UninstallString" '"$INSTDIR\Uninstall.exe"'
  WriteRegStr HKCU "${APP_KEY}" "QuietUninstallString" '"$INSTDIR\Uninstall.exe" /S'
  WriteRegDWORD HKCU "${APP_KEY}" "NoModify" 1
  WriteRegDWORD HKCU "${APP_KEY}" "NoRepair" 1
  WriteRegDWORD HKCU "${APP_KEY}" "EstimatedSize" ${SIZEKB}
  StrCmp $Previous "" launch
  RMDir /r "$Previous"
launch:
  StrCmp $Reopen "1" startNatsum
  IfSilent done
startNatsum:
  Exec '"$INSTDIR\Natsum.exe"'
  Goto done
restore:
  StrCpy $FailureCode 8
  StrCmp $Previous "" failure
  Rename "$Previous" "$INSTDIR"
  Goto failure
busy:
  StrCpy $FailureCode 3
  StrCpy $ErrorMessage "$(Busy)"
failure:
  SetOutPath "$Parent"
  StrCmp $Stage "" +2
  RMDir /r "$Stage"
  MessageBox MB_ICONSTOP|MB_OK "$ErrorMessage" /SD IDOK
  SetErrorLevel $FailureCode
  Quit
done:
SectionEnd

Section "Uninstall"
  SetShellVarContext current
  SetRegView 64
  ReadRegStr $0 HKCU "${APP_KEY}" "InstallLocation"
  StrCmp $INSTDIR "$0" 0 refuse
  IfFileExists "$INSTDIR\.natsum-install" 0 refuse
  nsExec::ExecToStack '"$INSTDIR\resources\python\python.exe" -I -B -X utf8 "$INSTDIR\resources\windows_locations.py" check-install'
  Pop $0
  Pop $1
  StrCmp $0 "0" uninstall_program
  MessageBox MB_ICONEXCLAMATION|MB_OK "$(Unexpected)" /SD IDOK
  Goto refuse
uninstall_program:
  ClearErrors
  Delete "$INSTDIR\Natsum.exe"
  IfErrors occupied
  Delete "$SMPROGRAMS\Natsum.lnk"
  DeleteRegKey HKCU "${APP_KEY}"
  ; Runtime, data, plugins and user projects are independent of the binary.
  RMDir /r "$INSTDIR"
  Goto complete
occupied:
  MessageBox MB_ICONEXCLAMATION|MB_OK "$(Busy)" /SD IDOK
refuse:
  SetErrorLevel 6
  Quit
complete:
SectionEnd
