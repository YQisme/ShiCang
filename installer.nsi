Unicode true
!include "MUI2.nsh"
!include "FileFunc.nsh"
!include "LogicLib.nsh"

!ifndef APP_DIR
  !define APP_DIR "dist\Shicang"
!endif
!ifndef OUTPUT_DIR
  !define OUTPUT_DIR "dist"
!endif

Name "拾藏"
!ifndef SETUP_NAME
  !define SETUP_NAME "Shicang-Setup.exe"
!endif
OutFile "${OUTPUT_DIR}\${SETUP_NAME}"
InstallDir "$LOCALAPPDATA\Programs\Shicang"
InstallDirRegKey HKCU "Software\Shicang" "InstallDir"
RequestExecutionLevel user
SetCompressor /SOLID lzma
ShowInstDetails show

!define MUI_ABORTWARNING
!define MUI_ICON "assets\logo.ico"
!define MUI_UNICON "assets\logo.ico"
!define MUI_FINISHPAGE_RUN "$INSTDIR\Shicang.exe"
!define MUI_FINISHPAGE_RUN_TEXT "启动拾藏"
!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_COMPONENTS
!define MUI_DIRECTORYPAGE_TEXT_TOP "选择拾藏的安装目录。请使用空目录，或当前拾藏的安装目录。收藏数据将单独保存。"
!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "SimpChinese"

Function .onInit
    ${GetParameters} $0
    ${GetOptions} $0 "/UPDATE" $1
    IfErrors normal
    ReadRegStr $1 HKCU "Software\Shicang" "InstallDir"
    StrCmp $1 $INSTDIR 0 failed
    IfFileExists "$INSTDIR\Uninstall.exe" 0 failed
    ${GetOptions} $0 "/PID=" $1
    IfErrors failed
    System::Call 'kernel32::OpenProcess(i 0x100000, i 0, i r1) p.r2'
    StrCmp $2 0 check_file
    System::Call 'kernel32::WaitForSingleObject(p r2, i 30000) i.r3'
    System::Call 'kernel32::CloseHandle(p r2)'
    StrCmp $3 0 check_file failed
    check_file:
    ; An open reader may still be using the same executable.
    System::Call 'kernel32::CreateFileW(w "$INSTDIR\Shicang.exe", i 0x40000000, i 0, p 0, i 3, i 0, p 0) p.r2'
    StrCmp $2 -1 failed
    System::Call 'kernel32::CloseHandle(p r2)'
    normal:
    Return
    failed:
    SetErrorLevel 1
    Abort
FunctionEnd

Function .onVerifyInstDir
    ; Avoid placing the application in a shared or unrelated existing folder.
    StrCmp $INSTDIR "$LOCALAPPDATA\Shicang\data" invalid
    ReadRegStr $0 HKCU "Software\Shicang" "InstallDir"
    StrCmp $0 $INSTDIR existing
    Goto check_empty
    existing:
    IfFileExists "$INSTDIR\Shicang.exe" valid
    check_empty:
    FindFirst $0 $1 "$INSTDIR\*.*"
    IfErrors valid
    loop:
    StrCmp $1 "" close_valid
    StrCmp $1 "." next
    StrCmp $1 ".." next
    FindClose $0
    Goto invalid
    next:
    FindNext $0 $1
    IfErrors close_valid
    Goto loop
    close_valid:
    FindClose $0
    valid:
    Return
    invalid:
    Abort
FunctionEnd

Section "拾藏（必选）" SEC_MAIN
    SectionIn RO
    SetShellVarContext current
    SetOutPath "$INSTDIR"
    ; Remove only the obsolete bundled libraries from an existing installation.
    ; The user's favorites database lives outside this program directory.
    IfFileExists "$INSTDIR\Shicang.exe" 0 install_files
    RMDir /r "$INSTDIR\_internal\PySide6"
    RMDir /r "$INSTDIR\_internal\shiboken6"
    RMDir /r "$INSTDIR\_internal\numpy"
    RMDir /r "$INSTDIR\_internal\numpy.libs"
    install_files:
    SetOverwrite on
    File /r "${APP_DIR}\*"
    WriteUninstaller "$INSTDIR\Uninstall.exe"
    WriteRegStr HKCU "Software\Shicang" "InstallDir" "$INSTDIR"
    WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\Shicang" "DisplayName" "拾藏"
    WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\Shicang" "DisplayIcon" "$INSTDIR\Shicang.exe"
    WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\Shicang" "InstallLocation" "$INSTDIR"
    WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\Shicang" "UninstallString" '"$INSTDIR\Uninstall.exe"'
    WriteRegDWORD HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\Shicang" "NoModify" 1
    WriteRegDWORD HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\Shicang" "NoRepair" 1
    CreateDirectory "$SMPROGRAMS\拾藏"
    CreateShortCut "$SMPROGRAMS\拾藏\拾藏.lnk" "$INSTDIR\Shicang.exe" "" "$INSTDIR\Shicang.exe" 0
    CreateShortCut "$SMPROGRAMS\拾藏\卸载拾藏.lnk" "$INSTDIR\Uninstall.exe" "" "$INSTDIR\Uninstall.exe" 0
    System::Call 'shell32::SHChangeNotify(i 0x08000000, i 0, i 0, i 0)'
    SetRegView 32
    ReadRegStr $0 HKLM "SOFTWARE\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}" "pv"
    StrCmp $0 "" check_user_runtime
    StrCmp $0 "0.0.0.0" check_user_runtime runtime_done
    check_user_runtime:
    ReadRegStr $0 HKCU "Software\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}" "pv"
    StrCmp $0 "" runtime_missing
    StrCmp $0 "0.0.0.0" runtime_missing runtime_done
    runtime_missing:
    IfSilent runtime_done
    MessageBox MB_YESNO|MB_ICONINFORMATION "拾藏新版界面和内置阅读器需要 Microsoft Edge WebView2 Runtime。是否打开微软官方下载页？" IDNO runtime_done
    ExecShell "open" "https://developer.microsoft.com/microsoft-edge/webview2/#download-section"
    runtime_done:
SectionEnd

Section "创建桌面快捷方式"
    SetShellVarContext current
    CreateShortCut "$DESKTOP\拾藏.lnk" "$INSTDIR\Shicang.exe" "" "$INSTDIR\Shicang.exe" 0
SectionEnd

!ifdef DB_BROWSER_MSI
Section "DB Browser for SQLite / SQLCipher（数据库同步依赖）"
    IfSilent done
    IfFileExists "$PROGRAMFILES64\DB Browser for SQLite\sqlcipher.dll" done
    IfFileExists "$PROGRAMFILES32\DB Browser for SQLite\sqlcipher.dll" done
    InitPluginsDir
    File /oname=$PLUGINSDIR\DBBrowser.msi "${DB_BROWSER_MSI}"
    ClearErrors
    ExecWait '"$SYSDIR\msiexec.exe" /i "$PLUGINSDIR\DBBrowser.msi" /passive /norestart' $0
    IfErrors failed
    StrCmp $0 0 done
    StrCmp $0 3010 reboot
    failed:
    MessageBox MB_OK|MB_ICONEXCLAMATION "DB Browser 安装未完成。请在使用数据库同步前手动安装。"
    Goto done
    reboot:
    SetRebootFlag true
    done:
SectionEnd
!endif

Section "Uninstall"
    SetShellVarContext current
    Delete "$DESKTOP\拾藏.lnk"
    Delete "$SMPROGRAMS\拾藏\拾藏.lnk"
    Delete "$SMPROGRAMS\拾藏\卸载拾藏.lnk"
    RMDir "$SMPROGRAMS\拾藏"
    Delete "$INSTDIR\Shicang.exe"
    Delete "$INSTDIR\README.md"
    Delete "$INSTDIR\assets\logo.png"
    RMDir "$INSTDIR\assets"
    RMDir /r "$INSTDIR\_internal"
    Delete "$INSTDIR\Uninstall.exe"
    RMDir "$INSTDIR"
    DeleteRegKey HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\Shicang"
    DeleteRegKey HKCU "Software\Shicang"
    ; 收藏数据库位于独立的 Shicang\data 目录，卸载时保留。
SectionEnd
