; Inno Setup script: per-user install (no admin prompt), Start menu entry, normal uninstaller.
; Built by the release workflow: ISCC /DAppVersion=1.1.0 packaging\windows-installer.iss
#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif

[Setup]
AppId={{7B1E4C2A-5D3F-4F8E-9A61-3C2B8D0E5F14}
AppName=Steam Art Customiser
AppVersion={#AppVersion}
AppPublisher=Oliver Vernoum
AppPublisherURL=https://github.com/OliverVernoum/steam-art-customiser
DefaultDirName={localappdata}\Programs\Steam Art Customiser
DefaultGroupName=Steam Art Customiser
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=..\dist
OutputBaseFilename=SteamArtCustomiser-{#AppVersion}-Windows-Setup
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
SetupIconFile=icon.ico
UninstallDisplayIcon={app}\SteamArtCustomiser.exe
LicenseFile=..\LICENSE
UninstallDisplayName=Steam Art Customiser

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; Flags: unchecked

[Files]
Source: "..\dist\SteamArtCustomiser\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{group}\Steam Art Customiser"; Filename: "{app}\SteamArtCustomiser.exe"
Name: "{userdesktop}\Steam Art Customiser"; Filename: "{app}\SteamArtCustomiser.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\SteamArtCustomiser.exe"; Description: "Open Steam Art Customiser"; Flags: nowait postinstall skipifsilent
