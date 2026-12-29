; Callbox-Setup.exe. Built by build.py, which passes VERSION, WORK, OUT and SIZE.
Unicode true
!include MUI2.nsh
!include LogicLib.nsh
!include Sections.nsh
!include FileFunc.nsh
!include x64.nsh
!include WinVer.nsh

Name "Callbox"
OutFile "${OUT}"
RequestExecutionLevel user
InstallDir "$LOCALAPPDATA\Programs\Callbox"
InstallDirRegKey HKCU "Software\Callbox" "Folder"
SetCompressor /SOLID lzma
BrandingText "Callbox ${VERSION}"
VIProductVersion "${VERSION}.0"
VIAddVersionKey ProductName "Callbox"
VIAddVersionKey FileDescription "Callbox setup"
VIAddVersionKey FileVersion "${VERSION}"
VIAddVersionKey ProductVersion "${VERSION}"
VIAddVersionKey LegalCopyright ""

!define UNKEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\Callbox"
!define RUNKEY "Software\Microsoft\Windows\CurrentVersion\Run"
!define MUI_ICON "${WORK}/callbox.ico"
!define MUI_UNICON "${WORK}/callbox.ico"
!define MUI_ABORTWARNING
!define MUI_WELCOMEPAGE_TITLE "Set up Callbox ${VERSION}"
!define MUI_WELCOMEPAGE_TEXT "Callbox puts the people in your Discord call into OBS.$\r$\n$\r$\nPick the parts you want on the next page. You can add or switch off plugins later, inside Callbox."
!define MUI_COMPONENTSPAGE_SMALLDESC
!define MUI_FINISHPAGE_TITLE "Callbox is ready"
!define MUI_FINISHPAGE_TEXT "It walks you through the rest when it opens: your Discord app, then OBS. Have both open."
!define MUI_FINISHPAGE_RUN
!define MUI_FINISHPAGE_RUN_TEXT "Open Callbox"
!define MUI_FINISHPAGE_RUN_FUNCTION OpenCallbox

!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_COMPONENTS
!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "English"

!macro WaitClosed UN
Function ${UN}WaitClosed
  again:
  System::Call 'kernel32::OpenMutex(i 0x100000, i 0, t "CallboxIsRunning") p .r0'
  ${If} $0 P<> 0
    System::Call 'kernel32::CloseHandle(p r0)'
    MessageBox MB_RETRYCANCEL|MB_ICONEXCLAMATION "Callbox is running. Right-click its icon by the clock, pick Quit, then press Retry." /SD IDCANCEL IDRETRY again
    Abort
  ${EndIf}
FunctionEnd
!macroend
!insertmacro WaitClosed ""
!insertmacro WaitClosed "un."

Section "Callbox + call strip" SecCore
  SectionIn RO
  Call WaitClosed
  ; the old program goes, so nothing stale stays. Settings live somewhere else.
  RMDir /r "$INSTDIR\callbox"
  RMDir /r "$INSTDIR\web"
  RMDir /r "$INSTDIR\runtime"
  SetOutPath "$INSTDIR"
  File /r "${WORK}/stage/core/*.*"
  File "${WORK}/callbox.ico"
  SetOutPath "$INSTDIR\runtime"
  File /r "${WORK}/runtime/*.*"
  SetOutPath "$INSTDIR"
  FileOpen $0 "$INSTDIR\install.json" w
  FileWrite $0 '{"installed": "${VERSION}"}'
  FileClose $0
  WriteUninstaller "$INSTDIR\Uninstall.exe"
  WriteRegStr HKCU "Software\Callbox" "Folder" "$INSTDIR"
  WriteRegStr HKCU "${UNKEY}" "DisplayName" "Callbox"
  WriteRegStr HKCU "${UNKEY}" "DisplayVersion" "${VERSION}"
  WriteRegStr HKCU "${UNKEY}" "DisplayIcon" "$INSTDIR\callbox.ico"
  WriteRegStr HKCU "${UNKEY}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKCU "${UNKEY}" "UninstallString" '"$INSTDIR\Uninstall.exe"'
  WriteRegStr HKCU "${UNKEY}" "QuietUninstallString" '"$INSTDIR\Uninstall.exe" /S'
  WriteRegDWORD HKCU "${UNKEY}" "NoModify" 1
  WriteRegDWORD HKCU "${UNKEY}" "NoRepair" 1
  WriteRegDWORD HKCU "${UNKEY}" "EstimatedSize" ${SIZE}
  CreateShortcut "$SMPROGRAMS\Callbox.lnk" "$INSTDIR\runtime\pythonw.exe" '"$INSTDIR\Callbox.pyw"' "$INSTDIR\callbox.ico"
SectionEnd

Section "Plugin: Venues" SecVenues
  RMDir /r "$INSTDIR\plugins\venues"
  SetOutPath "$INSTDIR"
  File /r "${WORK}/stage/venues/*.*"
SectionEnd
Section "Plugin: Fun" SecFun
  RMDir /r "$INSTDIR\plugins\fun"
  SetOutPath "$INSTDIR"
  File /r "${WORK}/stage/fun/*.*"
SectionEnd
Section "Plugin: Remote" SecRemote
  ; bin\ stays: it holds the tunnel program Callbox downloaded
  RMDir /r "$INSTDIR\plugins\remote\cr"
  RMDir /r "$INSTDIR\plugins\remote\web"
  SetOutPath "$INSTDIR"
  File /r "${WORK}/stage/remote/*.*"
SectionEnd
Section /o "Plugin: Springy layout" SecLayout
  RMDir /r "$INSTDIR\plugins\layout"
  SetOutPath "$INSTDIR"
  File /r "${WORK}/stage/layout/*.*"
SectionEnd

Section "Desktop shortcut" SecDesk
  SetOutPath "$INSTDIR"
  CreateShortcut "$DESKTOP\Callbox.lnk" "$INSTDIR\runtime\pythonw.exe" '"$INSTDIR\Callbox.pyw"' "$INSTDIR\callbox.ico"
SectionEnd
Section /o "Start with Windows (in the tray)" SecStart
  WriteRegStr HKCU "${RUNKEY}" "Callbox" '"$INSTDIR\runtime\pythonw.exe" "$INSTDIR\Callbox.pyw" --tray'
SectionEnd

LangString DCore ${LANG_ENGLISH} "The app, and everyone in the call along the bottom of your scene."
LangString DVenues ${LANG_ENGLISH} "Scenes where everyone's a popsicle-stick puppet in a seat."
LangString DFun ${LANG_ENGLISH} "Reactions, pokes, high-fives and throwing things. Needs Venues."
LangString DRemote ${LANG_ENGLISH} "A QR people scan to change their picture, steer their puppet and press buttons."
LangString DLayout ${LANG_ENGLISH} "Optional. An OBS script that arranges your scene and slides things around when you show or hide them."
!insertmacro MUI_FUNCTION_DESCRIPTION_BEGIN
  !insertmacro MUI_DESCRIPTION_TEXT ${SecCore} $(DCore)
  !insertmacro MUI_DESCRIPTION_TEXT ${SecVenues} $(DVenues)
  !insertmacro MUI_DESCRIPTION_TEXT ${SecFun} $(DFun)
  !insertmacro MUI_DESCRIPTION_TEXT ${SecRemote} $(DRemote)
  !insertmacro MUI_DESCRIPTION_TEXT ${SecLayout} $(DLayout)
!insertmacro MUI_FUNCTION_DESCRIPTION_END

Function OpenCallbox
  SetOutPath "$INSTDIR"
  Exec '"$INSTDIR\runtime\pythonw.exe" "$INSTDIR\Callbox.pyw"'
FunctionEnd

Var HadVenues

; reinstalling: a plugin that's already there starts ticked
!macro Keep ID SEC
  ${If} ${FileExists} "$INSTDIR\plugins\${ID}\__init__.py"
    !insertmacro SelectSection ${SEC}
  ${ElseIf} ${FileExists} "$INSTDIR\install.json"
    !insertmacro UnselectSection ${SEC}
  ${EndIf}
!macroend

Function .onInit
  ${IfNot} ${RunningX64}
  ${OrIfNot} ${AtLeastWin10}
    MessageBox MB_ICONSTOP "Callbox needs 64-bit Windows 10 or 11." /SD IDOK
    Abort
  ${EndIf}
  !insertmacro Keep "venues" ${SecVenues}
  !insertmacro Keep "fun" ${SecFun}
  !insertmacro Keep "remote" ${SecRemote}
  !insertmacro Keep "layout" ${SecLayout}
  ${If} ${SectionIsSelected} ${SecVenues}
    StrCpy $HadVenues 1
  ${Else}
    StrCpy $HadVenues 0
  ${EndIf}
  ; /PLUGINS=venues,remote picks plugins for a silent install
  ${GetParameters} $0
  ClearErrors
  ${GetOptions} $0 "/PLUGINS=" $1
  ${IfNot} ${Errors}
    !macro Pick NAME SEC
      Push $1
      Push "${NAME}"
      Call Has
      Pop $2
      ${If} $2 == 0
        !insertmacro UnselectSection ${SEC}
      ${Else}
        !insertmacro SelectSection ${SEC}
      ${EndIf}
    !macroend
    !insertmacro Pick "venues" ${SecVenues}
    !insertmacro Pick "fun" ${SecFun}
    !insertmacro Pick "remote" ${SecRemote}
    !insertmacro Pick "layout" ${SecLayout}
  ${EndIf}
FunctionEnd

; Push text, Push word, Call Has, Pop 1/0
Function Has
  Exch $R1
  Exch
  Exch $R0
  Push $R2
  Push $R3
  Push $R4
  StrLen $R2 $R1
  StrCpy $R3 0
  loop:
    StrCpy $R4 $R0 $R2 $R3
    ${If} $R4 == ""
      StrCpy $R0 0
      Goto done
    ${EndIf}
    ${If} $R4 == $R1
      StrCpy $R0 1
      Goto done
    ${EndIf}
    IntOp $R3 $R3 + 1
    Goto loop
  done:
  Pop $R4
  Pop $R3
  Pop $R2
  Pop $R1
  Exch $R0
FunctionEnd

; Fun needs Venues: ticking Fun ticks Venues, unticking Venues unticks Fun
Function .onSelChange
  ${If} ${SectionIsSelected} ${SecFun}
  ${AndIfNot} ${SectionIsSelected} ${SecVenues}
    ${If} $HadVenues == 1
      !insertmacro UnselectSection ${SecFun}
    ${Else}
      !insertmacro SelectSection ${SecVenues}
    ${EndIf}
  ${EndIf}
  ${If} ${SectionIsSelected} ${SecVenues}
    StrCpy $HadVenues 1
  ${Else}
    StrCpy $HadVenues 0
  ${EndIf}
FunctionEnd

Section "Uninstall"
  Call un.WaitClosed
  RMDir /r "$INSTDIR\callbox"
  RMDir /r "$INSTDIR\web"
  RMDir /r "$INSTDIR\plugins"
  RMDir /r "$INSTDIR\runtime"
  Delete "$INSTDIR\Callbox.pyw"
  Delete "$INSTDIR\VERSION"
  Delete "$INSTDIR\README.md"
  Delete "$INSTDIR\THIRD-PARTY.txt"
  Delete "$INSTDIR\callbox.ico"
  Delete "$INSTDIR\install.json"
  Delete "$INSTDIR\Uninstall.exe"
  RMDir "$INSTDIR"
  Delete "$SMPROGRAMS\Callbox.lnk"
  Delete "$DESKTOP\Callbox.lnk"
  DeleteRegValue HKCU "${RUNKEY}" "Callbox"
  DeleteRegKey HKCU "${UNKEY}"
  DeleteRegKey HKCU "Software\Callbox"
  MessageBox MB_YESNO|MB_ICONQUESTION|MB_DEFBUTTON2 "Delete your Callbox settings, pictures and themes too?$\r$\n$\r$\nPick No if you might come back." /SD IDNO IDNO keep
    RMDir /r "$APPDATA\Callbox"
  keep:
SectionEnd
