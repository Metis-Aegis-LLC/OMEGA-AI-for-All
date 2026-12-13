; Inno Setup script for the Windows installer. Built by .github/workflows/package.yml.
; No autostart: the installer adds a Start menu entry (and a desktop icon if asked), nothing else.
#define AppVersion GetEnv("OMEGA_VERSION")
[Setup]
AppId={{6C3B6E7A-0D7E-4C1E-9D1B-3B5F1E0A9A11}
AppName=Omega Lab
AppVersion={#AppVersion}
AppPublisher=Metis Aegis
DefaultDirName={localappdata}\Programs\Omega Lab
DefaultGroupName=Omega Lab
PrivilegesRequired=lowest
OutputDir=..\..\dist
OutputBaseFilename=Omega-Lab-Setup
LicenseFile=..\..\LICENSE
SetupIconFile=omega-lab.ico
UninstallDisplayIcon={app}\Omega Lab.exe
Compression=lzma2
SolidCompression=yes
WizardStyle=modern

[Tasks]
Name: "desktopicon"; Description: "Put an Omega Lab icon on the desktop"; Flags: unchecked

[Files]
Source: "..\..\dist\Omega Lab\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{group}\Omega Lab"; Filename: "{app}\Omega Lab.exe"
Name: "{group}\Uninstall Omega Lab"; Filename: "{uninstallexe}"
Name: "{autodesktop}\Omega Lab"; Filename: "{app}\Omega Lab.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\Omega Lab.exe"; Description: "Open Omega Lab now"; Flags: nowait postinstall skipifsilent
