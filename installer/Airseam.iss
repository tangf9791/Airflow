; Inno Setup 6 安装包脚本（Airseam Windows 客户端）
#ifndef MyAppVersion
  #define MyAppVersion "3.2.0"
#endif

[Setup]
AppId={{8F6C3E1A-9F52-4A8C-B4E9-2B1C7E8D3000}
AppName=Airseam
AppVersion={#MyAppVersion}
AppPublisher=tangf9791
AppPublisherURL=https://github.com/tangf9791/Airseam
AppSupportURL=https://github.com/tangf9791/Airseam/issues
DefaultDirName={localappdata}\Programs\Airseam
DefaultGroupName=Airseam
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\dist
OutputBaseFilename=Airseam-v{#MyAppVersion}-win64-setup
SetupIconFile=..\app_icon.ico
LicenseFile=..\LICENSE
UninstallDisplayIcon={app}\Airseam.exe
Compression=lzma2/normal
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
Source: "..\dist\Airseam\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\Airseam"; Filename: "{app}\Airseam.exe"
Name: "{autodesktop}\Airseam"; Filename: "{app}\Airseam.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\Airseam.exe"; Description: "Launch Airseam"; Flags: nowait postinstall skipifsilent
