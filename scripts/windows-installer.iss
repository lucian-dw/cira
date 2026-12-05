#ifndef AppVersion
  #define AppVersion "1.0.0"
#endif
#ifndef AppDisplayName
  #define AppDisplayName "CIRA"
#endif
[Setup]
AppId=org.cira.desktop
AppName={#AppDisplayName}
AppVersion={#AppVersion}
AppPublisher=CIRA
DefaultDirName={localappdata}\Programs\CIRA
UsePreviousAppDir=no
DisableDirPage=yes
DefaultGroupName=CIRA
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
CloseApplications=yes
RestartApplications=no
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.17763
OutputDir=..\dist
OutputBaseFilename=CIRA-{#AppVersion}-Windows-x86_64-Setup
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
SetupIconFile=..\src\cira\web\cira-icon.ico
UninstallDisplayIcon={app}\CIRA.exe
[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; Flags: unchecked
[InstallDelete]
Type: filesandordirs; Name: "{app}\_internal"
[Files]
Source: "..\dist\CIRA\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
[Icons]
Name: "{group}\CIRA"; Filename: "{app}\CIRA.exe"
Name: "{userdesktop}\CIRA"; Filename: "{app}\CIRA.exe"; Tasks: desktopicon
[Run]
Filename: "{app}\CIRA.exe"; Description: "Open {#AppDisplayName}"; Flags: nowait postinstall skipifsilent
[Code]
function NeedsWebView2: Boolean;
var Version: String;
begin
  Result := not (
    (RegQueryStringValue(HKLM32, 'SOFTWARE\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}', 'pv', Version) and (Version <> '') and (Version <> '0.0.0.0')) or
    (RegQueryStringValue(HKCU, 'SOFTWARE\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}', 'pv', Version) and (Version <> '') and (Version <> '0.0.0.0')));
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  ResultCode: Integer;
  SetupPath: String;
begin
  if (CurStep = ssPostInstall) and NeedsWebView2 then
  begin
    try
      DownloadTemporaryFile('https://go.microsoft.com/fwlink/p/?LinkId=2124703', 'MicrosoftEdgeWebview2Setup.exe', '', nil);
      SetupPath := ExpandConstant('{tmp}\MicrosoftEdgeWebview2Setup.exe');
      if FileExists(SetupPath) then
        Exec(SetupPath, '/silent /install', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
    except
      { WebView2 is preinstalled on modern Windows 10/11; keep install resilient if offline. }
    end;
  end;
end;
