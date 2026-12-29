; AitherOS Desktop Shell (awdesk-shell) — Zero-Electron Native Rust Installer
; Mozilla Public License 2.0 (MPL-2.0)
;
; Build with NSIS 3.x:
;   makensis /DVERSION=0.8.0 /DSTAGE_DIR=..\dist\nsis-stage /DOUTFILE=..\dist\AitherOS-Setup-x64.exe awdesk-shell.nsi
;
; Expected STAGE_DIR layout:
;   ${STAGE_DIR}\AitherOS.exe        (required)
;   ${STAGE_DIR}\ui\*.*              (required — Encasing Shell HTML/CSS/JS surfaces)
;   ${STAGE_DIR}\chuzz\*.*           (optional — Chuzz Rust/Blitz browser binaries)
;   ${STAGE_DIR}\obscura\*.*         (optional — Obscura agent browser binaries)
;   ${STAGE_DIR}\FAIRIES.exe         (optional — 3D Fairies desktop companion)

Unicode true
SetCompressor /SOLID lzma
SetCompressorDictSize 32

!include "MUI2.nsh"
!include "LogicLib.nsh"
!include "FileFunc.nsh"

!ifndef VERSION
  !define VERSION "0.8.0"
!endif
!ifndef STAGE_DIR
  !define STAGE_DIR "..\dist\nsis-stage"
!endif
!ifndef OUTFILE
  !define OUTFILE "..\dist\AitherOS-Setup-x64.exe"
!endif

!define APP_NAME "AitherOS"
!define APP_PUBLISHER "Aitherium"
!define APP_URL "https://aitherium.com"
!define APP_EXE "AitherOS.exe"
!define UNINST_REG_KEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\${APP_NAME}"

Name "${APP_NAME} ${VERSION}"
OutFile "${OUTFILE}"
InstallDir "$LOCALAPPDATA\${APP_NAME}"
InstallDirRegKey HKCU "${UNINST_REG_KEY}" "InstallLocation"
RequestExecutionLevel user
BrandingText "${APP_NAME} ${VERSION} — Zero-Electron Native Rust Shell"

; Modern UI 2 settings
!define MUI_ABORTWARNING
!define MUI_FINISHPAGE_RUN "$INSTDIR\${APP_EXE}"
!define MUI_FINISHPAGE_RUN_TEXT "Launch ${APP_NAME} now"

; Installer pages
!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_COMPONENTS
!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH

; Uninstaller pages
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES

!insertmacro MUI_LANGUAGE "English"

; Version metadata on installer executable
VIProductVersion "${VERSION}.0"
VIAddVersionKey /LANG=${LANG_ENGLISH} "ProductName" "${APP_NAME} Desktop Shell"
VIAddVersionKey /LANG=${LANG_ENGLISH} "CompanyName" "${APP_PUBLISHER}"
VIAddVersionKey /LANG=${LANG_ENGLISH} "FileDescription" "${APP_NAME} Zero-Electron Native Rust Installer"
VIAddVersionKey /LANG=${LANG_ENGLISH} "FileVersion" "${VERSION}"
VIAddVersionKey /LANG=${LANG_ENGLISH} "ProductVersion" "${VERSION}"
VIAddVersionKey /LANG=${LANG_ENGLISH} "LegalCopyright" "MPL-2.0 — ${APP_PUBLISHER}"

; ---------------------------------------------------------------------------
; Sections
; ---------------------------------------------------------------------------

Section "!AitherOS Core Shell (Required)" SecCore
  SectionIn RO

  ; Gracefully stop any running AitherOS instance before replacing files
  nsExec::ExecToLog 'taskkill.exe /IM "${APP_EXE}" /F'
  Sleep 400

  SetOutPath "$INSTDIR"
  File "${STAGE_DIR}\${APP_EXE}"

  ; Required Encasing Shell UI bundle
  SetOutPath "$INSTDIR\ui"
  File /r "${STAGE_DIR}\ui\*.*"

  ; Optional bundled browser engines & 3D companion (included when staged)
  !if /FileExists "${STAGE_DIR}\chuzz\*.*"
    SetOutPath "$INSTDIR\chuzz"
    File /r "${STAGE_DIR}\chuzz\*.*"
  !endif

  !if /FileExists "${STAGE_DIR}\obscura\*.*"
    SetOutPath "$INSTDIR\obscura"
    File /r "${STAGE_DIR}\obscura\*.*"
  !endif

  !if /FileExists "${STAGE_DIR}\FAIRIES.exe"
    SetOutPath "$INSTDIR"
    File "${STAGE_DIR}\FAIRIES.exe"
  !endif

  SetOutPath "$INSTDIR"
  WriteUninstaller "$INSTDIR\Uninstall.exe"

  ; Start Menu shortcuts
  CreateDirectory "$SMPROGRAMS\${APP_NAME}"
  CreateShortCut "$SMPROGRAMS\${APP_NAME}\${APP_NAME}.lnk" "$INSTDIR\${APP_EXE}" "" "$INSTDIR\${APP_EXE}" 0
  CreateShortCut "$SMPROGRAMS\${APP_NAME}\Uninstall ${APP_NAME}.lnk" "$INSTDIR\Uninstall.exe"

  ; Add/Remove Programs (HKCU per-user registration)
  ${GetSize} "$INSTDIR" "/S=0K" $0 $1 $2
  IntFmt $0 "0x%08X" $0

  WriteRegStr HKCU "${UNINST_REG_KEY}" "DisplayName" "${APP_NAME} Desktop Shell"
  WriteRegStr HKCU "${UNINST_REG_KEY}" "DisplayVersion" "${VERSION}"
  WriteRegStr HKCU "${UNINST_REG_KEY}" "Publisher" "${APP_PUBLISHER}"
  WriteRegStr HKCU "${UNINST_REG_KEY}" "URLInfoAbout" "${APP_URL}"
  WriteRegStr HKCU "${UNINST_REG_KEY}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKCU "${UNINST_REG_KEY}" "DisplayIcon" "$INSTDIR\${APP_EXE},0"
  WriteRegStr HKCU "${UNINST_REG_KEY}" "UninstallString" '"$INSTDIR\Uninstall.exe"'
  WriteRegStr HKCU "${UNINST_REG_KEY}" "QuietUninstallString" '"$INSTDIR\Uninstall.exe" /S'
  WriteRegDWORD HKCU "${UNINST_REG_KEY}" "EstimatedSize" "$0"
  WriteRegDWORD HKCU "${UNINST_REG_KEY}" "NoModify" 1
  WriteRegDWORD HKCU "${UNINST_REG_KEY}" "NoRepair" 1
SectionEnd

Section "Start AitherOS with Windows" SecStartup
  SetOutPath "$INSTDIR"
  CreateShortCut "$SMSTARTUP\${APP_NAME}.lnk" "$INSTDIR\${APP_EXE}" "" "$INSTDIR\${APP_EXE}" 0
SectionEnd

Section "Desktop Shortcut" SecDesktop
  SetOutPath "$INSTDIR"
  CreateShortCut "$DESKTOP\${APP_NAME}.lnk" "$INSTDIR\${APP_EXE}" "" "$INSTDIR\${APP_EXE}" 0
SectionEnd

; Component descriptions
!insertmacro MUI_FUNCTION_DESCRIPTION_BEGIN
  !insertmacro MUI_DESCRIPTION_TEXT ${SecCore} "Installs AitherOS.exe, Encasing Shell UI surfaces, and any bundled engines (Chuzz, Obscura, FAIRIES)."
  !insertmacro MUI_DESCRIPTION_TEXT ${SecStartup} "Creates a Windows Startup shortcut so AitherOS launches automatically on sign-in."
  !insertmacro MUI_DESCRIPTION_TEXT ${SecDesktop} "Creates a shortcut on the Windows Desktop."
!insertmacro MUI_FUNCTION_DESCRIPTION_END

; ---------------------------------------------------------------------------
; Uninstaller
; ---------------------------------------------------------------------------

Section "Uninstall"
  nsExec::ExecToLog 'taskkill.exe /IM "${APP_EXE}" /F'
  nsExec::ExecToLog 'taskkill.exe /IM "FAIRIES.exe" /F'
  Sleep 400

  ; Remove shortcuts
  Delete "$SMSTARTUP\${APP_NAME}.lnk"
  Delete "$DESKTOP\${APP_NAME}.lnk"
  Delete "$SMPROGRAMS\${APP_NAME}\${APP_NAME}.lnk"
  Delete "$SMPROGRAMS\${APP_NAME}\Uninstall ${APP_NAME}.lnk"
  RMDir "$SMPROGRAMS\${APP_NAME}"

  ; Remove installed binaries and bundled assets (preserves %USERPROFILE%\.aither user data)
  Delete "$INSTDIR\${APP_EXE}"
  Delete "$INSTDIR\FAIRIES.exe"
  Delete "$INSTDIR\Uninstall.exe"
  RMDir /r "$INSTDIR\ui"
  RMDir /r "$INSTDIR\chuzz"
  RMDir /r "$INSTDIR\obscura"
  RMDir "$INSTDIR"

  ; Remove Add/Remove Programs registration
  DeleteRegKey HKCU "${UNINST_REG_KEY}"
SectionEnd
