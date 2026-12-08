; 문서 일관성 검사기 — Inno Setup 스크립트 (7단계). installer\build.ps1 이 iscc 가 있을 때 부른다.
; 관리자 권한 없이 사용자 폴더에 설치한다. 자동 업데이트·인터넷 연결 없음.
#ifndef AppVersion
  #define AppVersion "0.2.0"
#endif

[Setup]
AppId={{6C1E5B2A-7D0F-4B8E-9C61-ED0C0D0E2A71}
AppName=문서 일관성 검사기
AppVersion={#AppVersion}
AppPublisher=Edit_document
DefaultDirName={localappdata}\Programs\EditDocument
DefaultGroupName=문서 일관성 검사기
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\dist
OutputBaseFilename=EditDocument-{#AppVersion}-setup
Compression=lzma2
SolidCompression=yes
UninstallDisplayIcon={app}\EditDocument.exe

[Languages]
Name: "korean"; MessagesFile: "compiler:Languages\Korean.isl"

[Tasks]
Name: "desktopicon"; Description: "바탕 화면에 바로 가기 만들기"; Flags: unchecked

[Files]
Source: "..\dist\EditDocument\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\문서 일관성 검사기"; Filename: "{app}\EditDocument.exe"
Name: "{autodesktop}\문서 일관성 검사기"; Filename: "{app}\EditDocument.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\EditDocument.exe"; Description: "문서 일관성 검사기 실행"; Flags: nowait postinstall skipifsilent
