Unicode true
RequestExecutionLevel user
ManifestDPIAware true
!include "MUI2.nsh"
!include "x64.nsh"
!include "LogicLib.nsh"
Name "Kumo 2.3.4 · MPC-HC 与 AI 字幕"
OutFile "Kumo-2.3.4-Setup-x64.exe"
InstallDir "$LOCALAPPDATA\Programs\Kumo"
SetCompressor /FINAL zlib
SetDatablockOptimize off
BrandingText "Kumo 2.3.4   |   Windows x64"
!define MUI_ICON "Kumo.ico"
!define MUI_UNICON "Kumo.ico"
!define MUI_ABORTWARNING
!define MUI_WELCOMEPAGE_TITLE "安装 Kumo 2.3.4"
!define MUI_WELCOMEPAGE_TEXT "安装原版 MPC-HC 2.8.6 和独立的本地多语字幕助手。$\r$\n$\r$\n首次使用 AI 时可下载或导入模型。普通播放无需下载模型。$\r$\n$\r$\n安装前请关闭所有 Kumo 播放器和字幕助手窗口。"
!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_INSTFILES
!define MUI_FINISHPAGE_RUN "$INSTDIR\Kumo.exe"
!define MUI_FINISHPAGE_RUN_TEXT "启动 Kumo 播放器"
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "SimpChinese"
Function .onInit
  SetRegView 64
  ${IfNot} ${RunningX64}
    MessageBox MB_ICONSTOP "需要 64 位 Windows。"
    Abort
  ${EndIf}
FunctionEnd
Section "Kumo"
  SetShellVarContext current
  SetOutPath "$INSTDIR"
  File /r /x "__pycache__" /x "*.pyc" /x "*.whl" "pkg\*.*"
  SetOverwrite off
  File /oname=engine\mpc-hc64.ini "mpc-hc64.ini"
  SetOverwrite on
  SetRegView 64
  ReadRegDWORD $0 HKLM "SOFTWARE\Microsoft\VisualStudio\14.0\VC\Runtimes\x64" "Installed"
  ReadRegDWORD $1 HKLM "SOFTWARE\Microsoft\VisualStudio\14.0\VC\Runtimes\x64" "Minor"
  IntCmp $0 1 checkver installvc installvc
  checkver:
    IntCmp $1 40 donevc installvc donevc
  installvc:
    MessageBox MB_YESNO|MB_ICONQUESTION "AI 需要 Microsoft Visual C++ x64 运行库。现在运行随附的微软安装程序吗？" IDNO donevc
    InitPluginsDir
    File /oname=$PLUGINSDIR\vc_redist.x64.exe "build\vc_redist.x64.exe"
    ExecShellWait "open" "$PLUGINSDIR\vc_redist.x64.exe" "/install /passive /norestart"
    IfErrors 0 donevc
    MessageBox MB_ICONEXCLAMATION "未能启动微软运行库安装程序。若 AI 启动失败，请安装最新版 Microsoft Visual C++ x64 运行库。"
  donevc:
  CreateDirectory "$SMPROGRAMS\Kumo"
  CreateShortcut "$DESKTOP\Kumo 播放器.lnk" "$INSTDIR\Kumo.exe"
  CreateShortcut "$SMPROGRAMS\Kumo\Kumo 播放器.lnk" "$INSTDIR\Kumo.exe"
  CreateShortcut "$SMPROGRAMS\Kumo\MPC-HC 仅播放.lnk" "$INSTDIR\engine\mpc-hc64.exe"
  CreateShortcut "$SMPROGRAMS\Kumo\使用说明.lnk" "$INSTDIR\使用说明.txt"
  WriteUninstaller "$INSTDIR\Uninstall.exe"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\KumoDesktop" "DisplayName" "Kumo 2.3.4 (MPC-HC + AI 字幕)"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\KumoDesktop" "DisplayVersion" "2.3.4"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\KumoDesktop" "DisplayIcon" "$INSTDIR\Kumo.exe"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\KumoDesktop" "UninstallString" '"$INSTDIR\Uninstall.exe"'
SectionEnd
Section "Uninstall"
  SetShellVarContext current
  SetRegView 64
  DeleteRegKey HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\KumoDesktop"
  Delete "$DESKTOP\Kumo 播放器.lnk"
  Delete "$SMPROGRAMS\Kumo\Kumo 播放器.lnk"
  Delete "$SMPROGRAMS\Kumo\MPC-HC 仅播放.lnk"
  Delete "$SMPROGRAMS\Kumo\使用说明.lnk"
  RMDir "$SMPROGRAMS\Kumo"
  !include "remove-files.nsh"
  Delete "$INSTDIR\engine\mpc-hc64.ini"
  Delete "$INSTDIR\engine\mpc-hc64.history.ini"
  RMDir "$INSTDIR\engine"
  Delete "$INSTDIR\Uninstall.exe"
  RMDir "$INSTDIR"
  MessageBox MB_OK "字幕、模型和术语表已保留在 $LOCALAPPDATA\KumoData。"
SectionEnd
