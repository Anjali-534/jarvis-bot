; Inno Setup script: JarvisSetup-<version>.exe. Built by scripts\build.ps1 (which passes /DAppVersion=...).
; Per-user install (no admin), Start menu shortcut, optional desktop shortcut and "start with Windows",
; and an uninstaller that asks whether to keep the user's data (%APPDATA%\Jarvis) and saved keys.

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#define AppName "Jarvis"
#define AppExe "Jarvis.exe"

[Setup]
AppId={{7B5E2C9A-4F1D-4E8B-9A6C-2D3F8E1B5A70}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher=Jarvis contributors
AppPublisherURL=https://github.com/Anjali-534/jarvis-bot
AppSupportURL=https://github.com/Anjali-534/jarvis-bot/issues
AppUpdatesURL=https://github.com/Anjali-534/jarvis-bot/releases
VersionInfoVersion={#AppVersion}
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=
DefaultDirName={localappdata}\Programs\{#AppName}
DisableDirPage=auto
DisableProgramGroupPage=yes
DefaultGroupName={#AppName}
OutputDir=..\dist
OutputBaseFilename=JarvisSetup-{#AppVersion}
SetupIconFile=jarvis.ico
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#AppName} voice assistant
LicenseFile=..\LICENSE
Compression=lzma2/max
SolidCompression=yes
LZMANumBlockThreads=2
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
WizardStyle=modern
CloseApplications=yes
RestartApplications=no

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Shortcuts:"; Flags: unchecked
Name: "startup"; Description: "Start Jarvis when I log in (in the tray, by the clock)"; GroupDescription: "Startup:"

[Files]
Source: "dist\Jarvis\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\LICENSE"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\PRIVACY.md"; DestDir: "{app}"; Flags: ignoreversion skipifsourcedoesntexist

[Icons]
Name: "{userprograms}\{#AppName}"; Filename: "{app}\{#AppExe}"; Comment: "Jarvis voice assistant"
Name: "{userprograms}\{#AppName} Settings"; Filename: "{app}\{#AppExe}"; Parameters: "--settings"; Comment: "Jarvis settings"
Name: "{userdesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon
Name: "{userstartup}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: startup

[Run]
Filename: "{app}\{#AppExe}"; Description: "Start Jarvis now"; Flags: postinstall nowait skipifsilent

[UninstallRun]
; remove the "Jarvis Alarm <id>" Task Scheduler tasks before the app goes
Filename: "{app}\{#AppExe}"; Parameters: "--remove-alarms"; Flags: runhidden; RunOnceId: "RemoveAlarms"
Filename: "{sys}\taskkill.exe"; Parameters: "/IM {#AppExe} /F"; Flags: runhidden; RunOnceId: "StopJarvis"

[UninstallDelete]
Type: files; Name: "{userstartup}\{#AppName}.lnk"

[Code]
var
  DeleteData: Boolean;

function InitializeUninstall(): Boolean;
begin
  Result := True;
  DeleteData := False;
  if not UninstallSilent then
    DeleteData := MsgBox('Also delete your Jarvis data?' + #13#10 + #13#10 +
      'Yes: delete your settings, memories, notes, routines, contacts, sign-ins and saved API keys.' + #13#10 +
      'No: keep them (they come back if you install Jarvis again).',
      mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  Code: Integer;
begin
  if (CurUninstallStep = usUninstall) and DeleteData then
    { the app removes its saved keys from the Credential Manager and empties its data folder }
    Exec(ExpandConstant('{app}\{#AppExe}'), '--reset-data', '', SW_HIDE, ewWaitUntilTerminated, Code);
  if (CurUninstallStep = usPostUninstall) and DeleteData then
  begin
    DelTree(ExpandConstant('{userappdata}\Jarvis'), True, True, True);
    DelTree(ExpandConstant('{localappdata}\Jarvis'), True, True, True);
  end;
end;
