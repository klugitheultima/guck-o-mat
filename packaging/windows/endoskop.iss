; Inno Setup 6, Aufruf über packaging/bauen.py windows
; Definiert von außen: AppVersion, Bundle (PyInstaller-Ordner), Ausgabe, Dateiname, Icon

[Setup]
AppId={{6E0B0E0B-6D0C-4B0F-9C57-0E3C3F0D7550}
AppName=Endoskop
AppVersion={#AppVersion}
AppPublisher=freies-endoskop
DefaultDirName={autopf}\Endoskop
DefaultGroupName=Endoskop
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
UninstallDisplayIcon={app}\Endoskop.exe
LicenseFile={#Bundle}\_internal\lizenzen\MIT-Endoskop.txt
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
Name: "{autoprograms}\Endoskop"; Filename: "{app}\Endoskop.exe"
Name: "{autodesktop}\Endoskop"; Filename: "{app}\Endoskop.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\Endoskop.exe"; Description: "{cm:LaunchProgram,Endoskop}"; Flags: nowait postinstall skipifsilent
