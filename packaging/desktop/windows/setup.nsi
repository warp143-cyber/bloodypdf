; Unsigned per-user BloodyPDF installer for Windows x64.
; installer.py compiles this beside bloodypdf.ico and a verified payload folder:
;   makensis -DREVISION=<lowercase hex revision> setup.nsi
; Each revision gets its own folder. Nothing is written to PATH, shortcuts or
; the registry. /S runs silently. /D=<absolute path> is for disposable tests only.
; Files are written to a new "<folder>.partial.<process id>.<tick count>" sibling,
; which is renamed once complete. A crash can leave that sibling behind, but never
; an incomplete final folder.
Target amd64-unicode
Unicode true
!ifndef REVISION
  !error "REVISION is required"
!endif
!include LogicLib.nsh
!define PROGRAM_FOLDER "$LOCALAPPDATA\Programs\BloodyPDF"
!define DEFAULT_FOLDER "${PROGRAM_FOLDER}\${REVISION}"
!define ERROR_ACCESS_DENIED 5
!define ERROR_SHARING_VIOLATION 32
!define ERROR_ALREADY_EXISTS 183
; MAX_PATH allows 259 characters. "\THIRD_PARTY_NOTICES.txt" needs 24 of them.
!define STAGE_LIMIT 235
!define EXIT_FAILED 2
!define CHECK_LIMIT 60000 ; Milliseconds.
!define CREATE_NO_WINDOW 0x08000000 ; Hides a console. Ignored for BloodyPDF.exe.

Name "BloodyPDF"
OutFile "bloodypdf-setup.exe"
Icon "bloodypdf.ico"
UninstallIcon "bloodypdf.ico"
InstallDir "${DEFAULT_FOLDER}"
RequestExecutionLevel user
CRCCheck force
SetCompressor /SOLID lzma
SetDateSave off
SetOverwrite off
ShowInstDetails show
ShowUninstDetails show

Page instfiles
UninstPage uninstConfirm
UninstPage instfiles

Var Folder  ; The staging folder when installing, $INSTDIR when uninstalling.
Var Created ; 1 while this run owns an unpublished staging folder.
Var Failed  ; 1 once a package file could not be removed.
Var Message

; Remove one package file by exact path. Does nothing after an earlier failure,
; so a locked program keeps the rest of its files.
!macro REMOVE_FILE NAME
  ${If} $Failed = 0
    ClearErrors
    Delete "$Folder\${NAME}"
    ${If} ${Errors}
    ${OrIf} ${FileExists} "$Folder\${NAME}"
      DetailPrint "Could not remove $Folder\${NAME}"
      StrCpy $Failed 1
    ${EndIf}
  ${EndIf}
!macroend

; NSIS needs separate copies of functions for the installer and uninstaller.
!macro PACKAGE_FUNCTIONS UN
  ; Set $2 to nonzero if $1 is a real folder, or 0 if missing, a file or a junction.
  Function ${UN}CheckFolder
    StrCpy $2 -1
    System::Call 'kernel32::GetFileAttributesW(w r1) i .r2'
    ; FILE_ATTRIBUTE_REPARSE_POINT (0x400) and FILE_ATTRIBUTE_DIRECTORY (0x10).
    IntOp $2 $2 & 0x410
    ${If} $2 <> 16
      StrCpy $2 0
    ${EndIf}
  FunctionEnd

  ; Remove the package files from $Folder, then any package folder left empty. The
  ; uninstaller and provenance go last so that a failed removal can be retried.
  Function ${UN}RemovePackage
    StrCpy $Failed 0
    SetOutPath "$TEMP" ; A working folder cannot be removed.
    StrCpy $1 "$Folder"
    Call ${UN}CheckFolder
    ${If} $2 = 0
      DetailPrint "Not a regular folder: $Folder"
      StrCpy $Failed 1
      Return
    ${EndIf}
    !insertmacro REMOVE_FILE "BloodyPDF.exe"
    ${If} $Failed = 0
    ${AndIf} ${FileExists} "$Folder\bin"
      StrCpy $1 "$Folder\bin"
      Call ${UN}CheckFolder
      ${If} $2 <> 0
        !insertmacro REMOVE_FILE "bin\bloodypdf.exe"
        RMDir "$Folder\bin"
      ${Else}
        DetailPrint "Not a regular folder: $Folder\bin"
        StrCpy $Failed 1
      ${EndIf}
    ${EndIf}
    !insertmacro REMOVE_FILE "pdfium.dll"
    !insertmacro REMOVE_FILE "LICENSE"
    !insertmacro REMOVE_FILE "THIRD_PARTY_NOTICES.txt"
    ${If} $Failed = 0
      ; Uninstall.exe restarts from a temporary copy. Give the original up to
      ; five seconds to exit and release its file.
      ${For} $3 1 20
        ClearErrors
        Delete "$Folder\Uninstall.exe"
        ${IfNot} ${Errors}
          ${ExitFor}
        ${EndIf}
        Sleep 250
      ${Next}
    ${EndIf}
    !insertmacro REMOVE_FILE "Uninstall.exe"
    !insertmacro REMOVE_FILE "provenance.json"
    ${If} $Failed = 1
      Return
    ${EndIf}

    ; Without /r, RMDir only removes an empty folder.
    RMDir "$Folder"
    ${If} ${FileExists} "$Folder"
      DetailPrint "Left the remaining contents of $Folder untouched"
    ${EndIf}
  FunctionEnd
!macroend

!insertmacro PACKAGE_FUNCTIONS ""
!insertmacro PACKAGE_FUNCTIONS "un."

; Remove only the staging folder this run created.
Function Rollback
  ${If} $Created = 1
    StrCpy $Created 0
    Call RemovePackage
  ${EndIf}
FunctionEnd

; Stop with $Message and a nonzero exit code.
Function Fail
  SetErrorLevel ${EXIT_FAILED}
  Call Rollback
  Abort "$Message"
FunctionEnd

; Also covers failures raised by NSIS itself, such as a full disk.
Function .onInstFailed
  SetErrorLevel ${EXIT_FAILED}
  Call Rollback
FunctionEnd

; Create folder $1. Set $2 to nonzero only if this call created it, and $3 to the
; Windows error code. Fails on any existing file, folder or link.
Function CreateFolder
  StrCpy $2 0
  System::Call 'kernel32::CreateDirectoryW(w r1, p 0) i .r2 ?e'
  Pop $3
FunctionEnd

; Create a new, private $Folder beside $INSTDIR.
Function CreateStage
  System::Call 'kernel32::GetCurrentProcessId() i .r3'
  System::Call 'kernel32::GetTickCount() i .r4'
  IntFmt $3 "%u" $3
  IntFmt $4 "%u" $4
  StrCpy $Folder "$INSTDIR.partial.$3.$4"
  ; NSIS cuts long strings far above this limit, so this also catches a cut name.
  StrLen $5 "$Folder"
  ${If} $5 > ${STAGE_LIMIT}
    StrCpy $Message "The installation path is too long: $INSTDIR"
    Call Fail
  ${EndIf}
  StrCpy $1 "$Folder"
  Call CreateFolder
  ${If} $2 = 0
    StrCpy $Message "Could not create $Folder (Windows error $3)"
    Call Fail
  ${EndIf}
  StrCpy $Created 1
FunctionEnd

; Rename the complete $Folder to $INSTDIR. MoveFileW never replaces an existing
; file or folder. A virus scanner can briefly hold new files, so retry for up to
; five seconds.
Function Publish
  SetOutPath "$TEMP" ; A working folder cannot be renamed.
  StrCpy $1 "$INSTDIR"
  StrCpy $4 "$Folder"
  ${For} $5 1 20
    System::Call 'kernel32::MoveFileW(w r4, w r1) i .r2 ?e'
    Pop $3
    ${If} $2 <> 0
      StrCpy $Created 0
      Return
    ${ElseIf} $3 <> ${ERROR_ACCESS_DENIED}
    ${AndIf} $3 <> ${ERROR_SHARING_VIOLATION}
      ${ExitFor}
    ${EndIf}
    Sleep 250
  ${Next}
  StrCpy $Message "Could not create $INSTDIR (Windows error $3)"
  ${If} $3 = ${ERROR_ALREADY_EXISTS}
    StrCpy $Message "Already exists, nothing was changed: $INSTDIR"
  ${EndIf}
  Call Fail
FunctionEnd

; Start command line $1 without a window. Set $6 to its process handle, or 0 if it
; did not start.
Function StartCheck
  StrCpy $6 0
  ; ExecWait has no time limit, and nsExec would end only its own helper program.
  System::Alloc 104 ; STARTUPINFOW, zeroed. Its first field is its own size.
  Pop $3
  System::Call '*$3(i 104)'
  System::Alloc 24 ; PROCESS_INFORMATION: process handle, thread handle, two ids.
  Pop $4
  System::Call 'kernel32::CreateProcessW(p 0, w r1, p 0, p 0, i 0, i ${CREATE_NO_WINDOW}, p 0, p 0, p r3, p r4) i .r5'
  ${If} $5 <> 0
    System::Call '*$4(p .r6, p .r7)'
    System::Call 'kernel32::CloseHandle(p r7)'
  ${EndIf}
  System::Free $4
  System::Free $3
FunctionEnd

; Wait for the check with process handle $6, but not past tick count $8. Then end it.
; Print $1 if the check failed.
Function FinishCheck
  StrCpy $2 1 ; The exit code. Anything but 0 is a failed check.
  ${If} $6 <> 0
    System::Call 'kernel32::GetTickCount() i .r5'
    IntOp $5 $8 - $5
    ${If} $5 < 0
      StrCpy $5 0
    ${EndIf}
    System::Call 'kernel32::WaitForSingleObject(p r6, i r5) i .r5'
    ${If} $5 <> 0 ; Still running. End it, and wait until it has released its files.
      System::Call 'kernel32::TerminateProcess(p r6, i 1)'
      System::Call 'kernel32::WaitForSingleObject(p r6, i 5000)'
    ${EndIf}
    System::Call 'kernel32::GetExitCodeProcess(p r6, *i .r2)'
    System::Call 'kernel32::CloseHandle(p r6)'
  ${EndIf}
  ${If} $2 <> 0
    DetailPrint "$1"
  ${EndIf}
FunctionEnd

; Run both installed programs once, without a window, to check that they work. Windows
; and its virus scanner check new program files at their first use, so the user waits
; for that here and not when first using BloodyPDF. A failed check is only reported.
; The files are complete, so the installation and its exit code stay.
Function CheckPrograms
  DetailPrint "Checking that BloodyPDF works. This can take several seconds."
  ; Both run at the same time and share one time limit.
  StrCpy $1 '"$INSTDIR\BloodyPDF.exe" --check-install'
  Call StartCheck
  StrCpy $9 $6
  StrCpy $1 '"$INSTDIR\bin\bloodypdf.exe" --version'
  Call StartCheck
  System::Call 'kernel32::GetTickCount() i .r8'
  IntOp $8 $8 + ${CHECK_LIMIT}
  StrCpy $1 "BloodyPDF is installed, but the check of bin\bloodypdf.exe failed. It may not work."
  Call FinishCheck
  StrCpy $6 $9
  StrCpy $1 "BloodyPDF is installed, but the check failed. It may not open PDF files."
  Call FinishCheck
FunctionEnd

; "SetOverwrite off" skips a file it cannot create without setting the error
; flag, so check that the file is there too.
!macro CHECK_WRITTEN NAME
  ${If} ${Errors}
  ${OrIfNot} ${FileExists} "$Folder\${NAME}"
    StrCpy $Message "Could not write $Folder\${NAME}"
    Call Fail
  ${EndIf}
!macroend

!macro INSTALL_FILE NAME
  ClearErrors
  File "/oname=$Folder\${NAME}" "payload\${NAME}"
  !insertmacro CHECK_WRITTEN "${NAME}"
!macroend

Section "BloodyPDF"
  ${If} $INSTDIR == "${DEFAULT_FOLDER}"
    ; These parents may already exist. A test folder's parent must exist.
    StrCpy $1 "$LOCALAPPDATA\Programs"
    Call CreateFolder
    StrCpy $1 "${PROGRAM_FOLDER}"
    Call CreateFolder
    Call CheckFolder
    ${If} $2 = 0
      StrCpy $Message "Not a regular folder: ${PROGRAM_FOLDER}"
      Call Fail
    ${EndIf}
  ${EndIf}
  ; Refuse an occupied path before writing anything. Publish checks again.
  StrCpy $1 "$INSTDIR"
  System::Call 'kernel32::GetFileAttributesW(w r1) i .r2'
  ${If} $2 <> -1
    StrCpy $Message "Already exists, nothing was changed: $INSTDIR"
    Call Fail
  ${EndIf}
  Call CreateStage

  ; Provenance and uninstaller first, so an interrupted installation can be removed.
  !insertmacro INSTALL_FILE "provenance.json"
  ClearErrors
  WriteUninstaller "$Folder\Uninstall.exe"
  !insertmacro CHECK_WRITTEN "Uninstall.exe"
  StrCpy $1 "$Folder\bin"
  Call CreateFolder
  ${If} $2 = 0
    StrCpy $Message "Could not create $Folder\bin (Windows error $3)"
    Call Fail
  ${EndIf}
  !insertmacro INSTALL_FILE "LICENSE"
  !insertmacro INSTALL_FILE "THIRD_PARTY_NOTICES.txt"
  !insertmacro INSTALL_FILE "pdfium.dll"
  !insertmacro INSTALL_FILE "bin\bloodypdf.exe"
  !insertmacro INSTALL_FILE "BloodyPDF.exe"
  Call Publish
  Call CheckPrograms
  DetailPrint "To start BloodyPDF, open $INSTDIR\BloodyPDF.exe"
SectionEnd

; Set $2 to 1 only if the installed provenance matches this package byte for byte.
Function un.CheckIdentity
  StrCpy $2 0
  InitPluginsDir
  ClearErrors
  File "/oname=$PLUGINSDIR\expected.json" "payload\provenance.json"
  FileOpen $3 "$PLUGINSDIR\expected.json" r
  FileOpen $4 "$INSTDIR\provenance.json" r
  ${IfNot} ${Errors}
    ${Do}
      FileReadByte $3 $5
      FileReadByte $4 $6
      ${If} $5 != $6
        ${ExitDo}
      ${ElseIf} $5 == "" ; Both files ended together.
        StrCpy $2 1
        ${ExitDo}
      ${EndIf}
    ${Loop}
  ${EndIf}
  FileClose $3
  FileClose $4
FunctionEnd

; Set $2 to 1 only if provenance.json can be deleted now, and $3 to the Windows
; error code. Opens and closes the file without changing it.
Function un.CheckDeletable
  StrCpy $1 "$INSTDIR\provenance.json"
  ; DELETE (0x10000), share read, write and delete (7), OPEN_EXISTING (3) and
  ; FILE_FLAG_OPEN_REPARSE_POINT (0x200000), so a link is never followed.
  System::Call 'kernel32::CreateFileW(w r1, i 0x10000, i 7, p 0, i 3, i 0x200000, p 0) p .r2 ?e'
  Pop $3
  ${If} $2 = -1 ; INVALID_HANDLE_VALUE
    StrCpy $2 0
  ${Else}
    System::Call 'kernel32::CloseHandle(p r2)'
    StrCpy $2 1
  ${EndIf}
FunctionEnd

Section "Uninstall"
  Call un.CheckIdentity
  ${If} $2 = 0
    SetErrorLevel ${EXIT_FAILED}
    Abort "Not this BloodyPDF package, nothing was removed: $INSTDIR"
  ${EndIf}
  ; A retry needs both Uninstall.exe and provenance.json, so a locked provenance
  ; must stop the removal before it starts.
  Call un.CheckDeletable
  ${If} $2 = 0
    SetErrorLevel ${EXIT_FAILED}
    Abort "In use, nothing was removed: $INSTDIR\provenance.json (Windows error $3)"
  ${EndIf}
  StrCpy $Folder "$INSTDIR"
  Call un.RemovePackage
  ${If} $Failed = 1
    SetErrorLevel ${EXIT_FAILED}
    Abort "Removal is incomplete. Close BloodyPDF, then run Uninstall.exe again."
  ${EndIf}
  ; Remove the shared parent only if no other revision or file is left in it.
  ${If} $INSTDIR == "${DEFAULT_FOLDER}"
    StrCpy $1 "${PROGRAM_FOLDER}"
    Call un.CheckFolder
    ${If} $2 <> 0
      RMDir "${PROGRAM_FOLDER}"
    ${EndIf}
  ${EndIf}
SectionEnd
