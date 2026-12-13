; Inno Setup 6 安装包脚本（Airflow Windows 客户端）
#ifndef MyAppVersion
  #define MyAppVersion "3.0.1"
#endif

[Setup]
AppId={{8F6C3E1A-9F52-4A8C-B4E9-2B1C7E8D3000}
AppName=Airflow
AppVersion={#MyAppVersion}
AppPublisher=tangf9791
AppPublisherURL=https://github.com/tangf9791/Airflow
AppSupportURL=https://github.com/tangf9791/Airflow/issues
DefaultDirName={localappdata}\Programs\Airflow
DefaultGroupName=Airflow
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\dist
OutputBaseFilename=Airflow-v{#MyAppVersion}-win64-setup
SetupIconFile=..\app_icon.ico
UninstallDisplayIcon={app}\Airflow.exe
Compression=lzma2/normal
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
Source: "..\dist\Airflow\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\Airflow"; Filename: "{app}\Airflow.exe"
Name: "{autodesktop}\Airflow"; Filename: "{app}\Airflow.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\Airflow.exe"; Description: "Launch Airflow"; Flags: nowait postinstall skipifsilent
