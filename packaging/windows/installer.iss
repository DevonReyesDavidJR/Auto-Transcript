; Douyin → Thai Studio — Windows installer (Inno Setup 6).
; Build: iscc /DAppVersion=1.3.0 packaging\windows\installer.iss
; Expects (paths relative to the repo root):
;   dist\DouyinThaiSubtitles\         the PyInstaller onedir launcher
;   build\icon.ico                    made from packaging\icon.png
;   build\MicrosoftEdgeWebview2Setup.exe

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#define Root "..\.."
#define Exe "{app}\launcher\DouyinThaiSubtitles.exe"

[Setup]
AppId={{8E3B6C0A-5D2F-4B7E-9C1A-3F6D2E8B4A71}
AppName=Douyin → Thai Studio
AppVersion={#AppVersion}
AppVerName=Douyin → Thai Studio {#AppVersion}
DefaultDirName={localappdata}\Programs\DouyinThaiSubtitles
DisableDirPage=no
UsePreviousAppDir=yes
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
CloseApplications=force
RestartApplications=no
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir={#Root}\dist
OutputBaseFilename=DouyinThaiSubtitles-Setup
SetupIconFile={#Root}\build\icon.ico
UninstallDisplayIcon={#Exe}
UninstallDisplayName=Douyin → Thai Studio
WizardStyle=modern
Compression=lzma2
SolidCompression=yes

[InstallDelete]
; A new version replaces the launcher whole, so no file of the old one lingers.
Type: filesandordirs; Name: "{app}\launcher"

[Files]
Source: "{#Root}\dist\DouyinThaiSubtitles\*"; DestDir: "{app}\launcher"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#Root}\build\MicrosoftEdgeWebview2Setup.exe"; DestDir: "{tmp}"; Flags: deleteafterinstall; Check: NeedsWebView2

[Icons]
Name: "{autoprograms}\Douyin Thai Studio"; Filename: "{#Exe}"
Name: "{autodesktop}\Douyin Thai Studio"; Filename: "{#Exe}"

[Run]
Filename: "{tmp}\MicrosoftEdgeWebview2Setup.exe"; Parameters: "/silent /install"; StatusMsg: "Đang cài Microsoft Edge WebView2…"; Flags: waituntilterminated; Check: NeedsWebView2
Filename: "{#Exe}"; Description: "Mở Douyin → Thai Studio"; Flags: nowait postinstall skipifsilent
; After a silent install (the in-app update) the app reopens by itself.
Filename: "{#Exe}"; Flags: nowait; Check: WizardSilent

[UninstallDelete]
Type: filesandordirs; Name: "{app}\app"
Type: filesandordirs; Name: "{app}\runtime"
Type: filesandordirs; Name: "{app}\cache"
Type: filesandordirs; Name: "{app}\models"
Type: filesandordirs; Name: "{app}\browser"
Type: filesandordirs; Name: "{app}\ffmpeg"
Type: filesandordirs; Name: "{app}\logs"
Type: files; Name: "{app}\launcher.lock"

[Code]
function HasWebView2(RootKey: Integer; SubKey: String): Boolean;
var
  Version: String;
begin
  Result := RegQueryStringValue(RootKey, SubKey, 'pv', Version) and (Version <> '') and (Version <> '0.0.0.0');
end;

function NeedsWebView2: Boolean;
var
  Client: String;
begin
  Client := 'Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}';
  Result := not (HasWebView2(HKLM, 'SOFTWARE\WOW6432Node\' + Client)
    or HasWebView2(HKLM, 'SOFTWARE\' + Client)
    or HasWebView2(HKCU, 'SOFTWARE\' + Client));
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usPostUninstall then
  begin
    { Silent uninstall answers No: videos are only deleted on an explicit Yes. }
    if MsgBox('Xoá luôn video và dữ liệu của app?', mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES then
      DelTree(ExpandConstant('{app}\data'), True, True, True);
    RemoveDir(ExpandConstant('{app}'));
  end;
end;
