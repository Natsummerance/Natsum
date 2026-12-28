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
!define APP_KEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\Natsum"
!define MUI_ICON "${ICON}"
!define MUI_UNICON "${ICON}"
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
Var Mutex

Function .onInit
  SetShellVarContext current
  ${IfNot} ${RunningX64}
  ${OrIfNot} ${AtLeastWin10}
    MessageBox MB_ICONSTOP|MB_OK "$(NeedOS)" /SD IDOK
    SetErrorLevel 2
    Abort
  ${EndIf}
  ; Use the per-user path even when invoked with an untrusted /D argument.
  StrCpy $INSTDIR "$LOCALAPPDATA\Programs\Natsum"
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
  CreateDirectory "$LOCALAPPDATA\Programs"
  ; A previous release is recognized by its own registration and product
  ; markers. The sibling staging tree never contains the user's data.
  IfFileExists "$INSTDIR\*.*" 0 create_stage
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
  GetTempFileName $Stage "$LOCALAPPDATA\Programs"
  Delete "$Stage"
  SetOutPath "$Stage"
  ClearErrors
  File /r "${PAYLOAD}/*"
  IfErrors failure
  WriteUninstaller "$Stage\Uninstall.exe"
  IfErrors failure
  DetailPrint "$(Preparing)"
  ; The private interpreter verifies both hashes and atomically extracts the
  ; versioned runtime while the progress window is still visible.
  nsExec::ExecToStack '"$Stage\resources\python\python.exe" -I -B -X utf8 "$Stage\resources\desktop.py" --prepare'
  Pop $0
  Pop $1
  StrCmp $0 "0" prepared
  DetailPrint "$1"
  Goto failure
prepared:
  SetOutPath "$LOCALAPPDATA\Programs"
  IfFileExists "$INSTDIR\*.*" 0 promote
  GetTempFileName $Previous "$LOCALAPPDATA\Programs"
  Delete "$Previous"
  ClearErrors
  Rename "$INSTDIR" "$Previous"
  IfErrors busy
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
  IfSilent done
  Exec '"$INSTDIR\Natsum.exe"'
  Goto done
restore:
  StrCmp $Previous "" failure
  Rename "$Previous" "$INSTDIR"
  Goto failure
busy:
  StrCpy $ErrorMessage "$(Busy)"
failure:
  SetOutPath "$LOCALAPPDATA\Programs"
  StrCmp $Stage "" +2
  RMDir /r "$Stage"
  MessageBox MB_ICONSTOP|MB_OK "$ErrorMessage" /SD IDOK
  SetErrorLevel 5
  Quit
done:
SectionEnd

Section "Uninstall"
  SetShellVarContext current
  SetRegView 64
  StrCmp $INSTDIR "$LOCALAPPDATA\Programs\Natsum" 0 refuse
  IfFileExists "$INSTDIR\.natsum-install" 0 refuse
  ClearErrors
  Delete "$INSTDIR\Natsum.exe"
  IfErrors occupied
  Delete "$SMPROGRAMS\Natsum.lnk"
  DeleteRegKey HKCU "${APP_KEY}"
  ; AppData\Local\Natsum, projects, sessions and accounts remain untouched.
  RMDir /r "$INSTDIR"
  Goto complete
occupied:
  MessageBox MB_ICONEXCLAMATION|MB_OK "$(Busy)" /SD IDOK
refuse:
  SetErrorLevel 6
  Quit
complete:
SectionEnd
