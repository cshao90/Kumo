Unicode true
RequestExecutionLevel user
ManifestDPIAware true
!include "MUI2.nsh"
!include "x64.nsh"
!include "LogicLib.nsh"
!define KUMO_VERSION "2.3.8"
!define UI_FILE "$LOCALAPPDATA\KumoData\ui-language.txt"
Name "$(KumoName)"
OutFile "Kumo-${KUMO_VERSION}-Setup-x64.exe"
InstallDir "$LOCALAPPDATA\Programs\Kumo"
SetCompressor /FINAL zlib
SetDatablockOptimize off
BrandingText "Kumo ${KUMO_VERSION}   |   Windows x64"
!define MUI_ICON "Kumo.ico"
!define MUI_UNICON "Kumo.ico"
!define MUI_ABORTWARNING
!define MUI_LANGDLL_ALLLANGUAGES
!define MUI_LANGDLL_WINDOWTITLE "Kumo · Language / 语言"
!define MUI_LANGDLL_INFO "Choose a language. / 请选择语言。"
!insertmacro MUI_RESERVEFILE_LANGDLL
!define MUI_WELCOMEPAGE_TITLE "$(WelcomeTitle)"
!define MUI_WELCOMEPAGE_TEXT "$(WelcomeBody)"
!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_INSTFILES
!define MUI_FINISHPAGE_RUN "$INSTDIR\Kumo.exe"
!define MUI_FINISHPAGE_RUN_TEXT "$(LaunchPlayer)"
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "English"
!insertmacro MUI_LANGUAGE "SimpChinese"

LangString KumoName ${LANG_ENGLISH} "Kumo ${KUMO_VERSION} (MPC-HC + AI subtitles)"
LangString KumoName ${LANG_SIMPCHINESE} "Kumo ${KUMO_VERSION} (MPC-HC + AI 字幕)"
LangString WelcomeTitle ${LANG_ENGLISH} "Install Kumo ${KUMO_VERSION}"
LangString WelcomeTitle ${LANG_SIMPCHINESE} "安装 Kumo ${KUMO_VERSION}"
LangString WelcomeBody ${LANG_ENGLISH} "Setup will install MPC-HC 2.8.6 and Kumo’s local subtitle assistant.$\r$\n$\r$\nYou can play videos right away. To generate AI subtitles, download or import models in the subtitle panel.$\r$\n$\r$\nClose all Kumo windows before continuing."
LangString WelcomeBody ${LANG_SIMPCHINESE} "安装原版 MPC-HC 2.8.6 和独立的本地多语字幕助手。$\r$\n$\r$\n首次使用 AI 时可下载或导入模型。普通播放无需下载模型。$\r$\n$\r$\n安装前请关闭所有 Kumo 播放器和字幕助手窗口。"
LangString LaunchPlayer ${LANG_ENGLISH} "Open Kumo Player"
LangString LaunchPlayer ${LANG_SIMPCHINESE} "启动 Kumo 播放器"
LangString Need64 ${LANG_ENGLISH} "Kumo requires 64-bit Windows."
LangString Need64 ${LANG_SIMPCHINESE} "需要 64 位 Windows。"
LangString RuntimeQuestion ${LANG_ENGLISH} "AI subtitles require the Microsoft Visual C++ x64 runtime. Run the included Microsoft installer now?"
LangString RuntimeQuestion ${LANG_SIMPCHINESE} "AI 字幕需要 Microsoft Visual C++ x64 运行库。现在运行随附的微软安装程序吗？"
LangString RuntimeError ${LANG_ENGLISH} "The Microsoft installer could not start. If AI subtitles fail to start, install the latest Microsoft Visual C++ x64 runtime."
LangString RuntimeError ${LANG_SIMPCHINESE} "未能启动微软运行库安装程序。若 AI 启动失败，请安装最新版 Microsoft Visual C++ x64 运行库。"
LangString PlayerLink ${LANG_ENGLISH} "Kumo Player"
LangString PlayerLink ${LANG_SIMPCHINESE} "Kumo 播放器"
LangString MpcLink ${LANG_ENGLISH} "MPC-HC only"
LangString MpcLink ${LANG_SIMPCHINESE} "MPC-HC 仅播放"
LangString HelpLink ${LANG_ENGLISH} "Kumo Guide"
LangString HelpLink ${LANG_SIMPCHINESE} "使用说明"
LangString un.KeptFiles ${LANG_ENGLISH} "Your subtitles, models, glossary and settings are still in $LOCALAPPDATA\KumoData."
LangString un.KeptFiles ${LANG_SIMPCHINESE} "字幕、模型、术语表和设置已保留在 $LOCALAPPDATA\KumoData。"

; Read the current app preference, including changes made after installation.
!macro ReadUiLanguage
  ClearErrors
  FileOpen $0 "${UI_FILE}" r
  ${IfNot} ${Errors}
    FileRead $0 $1 2
    FileClose $0
    ${If} $1 == "en"
      StrCpy $LANGUAGE ${LANG_ENGLISH}
    ${ElseIf} $1 == "zh"
      StrCpy $LANGUAGE ${LANG_SIMPCHINESE}
    ${EndIf}
  ${EndIf}
  ClearErrors
!macroend

Function .onInit
  SetRegView 64
  !insertmacro ReadUiLanguage
  !insertmacro MUI_LANGDLL_DISPLAY
  ${IfNot} ${RunningX64}
    MessageBox MB_ICONSTOP "$(Need64)" /SD IDOK
    Abort
  ${EndIf}
FunctionEnd

Function un.onInit
  !insertmacro ReadUiLanguage
FunctionEnd

Section "Kumo"
  SetShellVarContext current
  SetOutPath "$INSTDIR"
  File /r /x "__pycache__" /x "*.pyc" /x "*.whl" "pkg\*.*"
  ; Only seed new profiles. Reinstalling must not replace a choice made in Kumo.
  ${IfNot} ${FileExists} "${UI_FILE}"
    CreateDirectory "$LOCALAPPDATA\KumoData"
    ClearErrors
    FileOpen $0 "${UI_FILE}" w
    ${IfNot} ${Errors}
      ${If} $LANGUAGE == ${LANG_SIMPCHINESE}
        FileWrite $0 "zh"
      ${Else}
        FileWrite $0 "en"
      ${EndIf}
      FileClose $0
    ${EndIf}
    ClearErrors
  ${EndIf}
  ${IfNot} ${FileExists} "$INSTDIR\engine\mpc-hc64.ini"
    File /oname=engine\mpc-hc64.ini "mpc-hc64.ini"
    ${If} $LANGUAGE == ${LANG_ENGLISH}
      WriteINIStr "$INSTDIR\engine\mpc-hc64.ini" "Settings" "InterfaceLanguage" "0"
    ${EndIf}
  ${EndIf}
  SetRegView 64
  ReadRegDWORD $0 HKLM "SOFTWARE\Microsoft\VisualStudio\14.0\VC\Runtimes\x64" "Installed"
  ReadRegDWORD $1 HKLM "SOFTWARE\Microsoft\VisualStudio\14.0\VC\Runtimes\x64" "Minor"
  IntCmp $0 1 checkver installvc installvc
  checkver:
    IntCmp $1 40 donevc installvc donevc
  installvc:
    MessageBox MB_YESNO|MB_ICONQUESTION "$(RuntimeQuestion)" /SD IDNO IDNO donevc
    InitPluginsDir
    File /oname=$PLUGINSDIR\vc_redist.x64.exe "build\vc_redist.x64.exe"
    ExecShellWait "open" "$PLUGINSDIR\vc_redist.x64.exe" "/install /passive /norestart"
    IfErrors 0 donevc
    MessageBox MB_ICONEXCLAMATION "$(RuntimeError)" /SD IDOK
  donevc:
  CreateDirectory "$SMPROGRAMS\Kumo"
  CreateShortcut "$DESKTOP\$(PlayerLink).lnk" "$INSTDIR\Kumo.exe"
  CreateShortcut "$SMPROGRAMS\Kumo\$(PlayerLink).lnk" "$INSTDIR\Kumo.exe"
  CreateShortcut "$SMPROGRAMS\Kumo\$(MpcLink).lnk" "$INSTDIR\engine\mpc-hc64.exe"
  CreateShortcut "$SMPROGRAMS\Kumo\$(HelpLink).lnk" "$INSTDIR\使用说明.txt"
  WriteUninstaller "$INSTDIR\Uninstall.exe"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\KumoDesktop" "DisplayName" "$(KumoName)"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\KumoDesktop" "DisplayVersion" "${KUMO_VERSION}"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\KumoDesktop" "DisplayIcon" "$INSTDIR\Kumo.exe"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\KumoDesktop" "UninstallString" '"$INSTDIR\Uninstall.exe"'
SectionEnd

Section "Uninstall"
  SetShellVarContext current
  SetRegView 64
  DeleteRegKey HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\KumoDesktop"
  Delete "$DESKTOP\Kumo 播放器.lnk"
  Delete "$DESKTOP\Kumo Player.lnk"
  Delete "$SMPROGRAMS\Kumo\Kumo 播放器.lnk"
  Delete "$SMPROGRAMS\Kumo\Kumo Player.lnk"
  Delete "$SMPROGRAMS\Kumo\MPC-HC 仅播放.lnk"
  Delete "$SMPROGRAMS\Kumo\MPC-HC only.lnk"
  Delete "$SMPROGRAMS\Kumo\使用说明.lnk"
  Delete "$SMPROGRAMS\Kumo\Kumo Guide.lnk"
  RMDir "$SMPROGRAMS\Kumo"
  !include "remove-files.nsh"
  Delete "$INSTDIR\engine\mpc-hc64.ini"
  Delete "$INSTDIR\engine\mpc-hc64.history.ini"
  RMDir "$INSTDIR\engine"
  Delete "$INSTDIR\Uninstall.exe"
  RMDir "$INSTDIR"
  MessageBox MB_OK "$(un.KeptFiles)" /SD IDOK
SectionEnd
