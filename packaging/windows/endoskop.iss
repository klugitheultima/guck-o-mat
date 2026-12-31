; Inno Setup 6, Aufruf über packaging/bauen.py windows
; Definiert von außen: Name, AppVersion, Bundle (PyInstaller-Ordner), Ausgabe, Dateiname, Icon

[Setup]
AppId={{6E0B0E0B-6D0C-4B0F-9C57-0E3C3F0D7550}
AppName={#Name}
AppVersion={#AppVersion}
AppPublisher=Schriimo
DefaultDirName={autopf}\{#Name}
DefaultGroupName={#Name}
DisableProgramGroupPage=yes
DisableDirPage=auto
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.17763
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
SetupIconFile={#Icon}
UninstallDisplayIcon={app}\{#Name}.exe
LicenseFile={#Bundle}\_internal\lizenzen\MIT-Guck-O-Mat.txt
CloseApplications=yes
OutputDir={#Ausgabe}
OutputBaseFilename={#Dateiname}

[Languages]
Name: "de"; MessagesFile: "compiler:Languages\German.isl"
Name: "en"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[InstallDelete]
; Reste einer älteren Version, sonst mischen sich Bibliotheken
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "{#Bundle}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#Name}"; Filename: "{app}\{#Name}.exe"
Name: "{autodesktop}\{#Name}"; Filename: "{app}\{#Name}.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\{#Name}.exe"; Description: "{cm:LaunchProgram,{#Name}}"; Flags: nowait postinstall skipifsilent
