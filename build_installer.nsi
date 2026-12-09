!define APPNAME "Anemone"
!define VERSION "1.0"
!define COMPANY "HydrogeophysicsGroup"

OutFile "${APPNAME}Installer.exe"
InstallDir "$PROGRAMFILES64\${APPNAME}"
RequestExecutionLevel admin

Page directory
Page instfiles
UninstPage uninstConfirm
UninstPage instfiles

Section "Install"
    SetOutPath "$INSTDIR"

    ; Include the EXE, DLLs, and all other Nuitka standalone files.
    File /r "dist-mingw\app.dist\*.*"

    CreateDirectory "$SMPROGRAMS\${APPNAME}"
    CreateShortCut "$SMPROGRAMS\${APPNAME}\${APPNAME}.lnk" "$INSTDIR\SeaAnemone.exe"
    CreateShortCut "$DESKTOP\${APPNAME}.lnk" "$INSTDIR\SeaAnemone.exe"

    WriteUninstaller "$INSTDIR\Uninstall.exe"
SectionEnd

Section "Uninstall"
    Delete "$SMPROGRAMS\${APPNAME}\${APPNAME}.lnk"
    RMDir "$SMPROGRAMS\${APPNAME}"
    Delete "$DESKTOP\${APPNAME}.lnk"
    RMDir /r "$INSTDIR"
SectionEnd