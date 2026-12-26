; ================================================================
; 범용 PC 작업 스케줄러 v1.1.0 — Windows 설치 프로그램(Setup.exe) 스크립트
; Inno Setup 6 ( https://jrsoftware.org/isinfo.php ) 로 컴파일합니다.
;
;   빌드 전 준비 (저장소 루트에서):
;     pyinstaller --noconfirm --clean --onedir --windowed --name UniversalScheduler --icon installer\app.ico universal_scheduler.py
;       → dist\UniversalScheduler\UniversalScheduler.exe (+ _internal)
;     "C:\Program Files (x86)\Inno Setup 6\ISCC.exe" installer\setup.iss
;       → output\UniversalScheduler-Setup-1.1.0.exe
;   (GitHub Actions `.github/workflows/build-windows.yml` 가 이 순서를 자동으로 돌립니다)
;
;   설치 위치 : %LOCALAPPDATA%\Programs\UniversalScheduler  (사용자 폴더, 관리자 권한 불필요)
;   설치 내용 : UniversalScheduler.exe + _internal\ (파이썬 내장 — 대상 PC 에 파이썬 불필요), README.md
;   projects.json / scheduler_history.json / logs 는 넣지 않습니다 →
;   처음 실행할 때 각자 PC 에서 예시 프로젝트 1개(꺼짐)로 새로 만들어집니다.
;   업그레이드 설치 때도 사용자의 projects.json · scheduler_history.json 은 덮어쓰지 않습니다.
; ================================================================

#define AppName "범용 PC 작업 스케줄러"
#define AppVersion "1.1.0"
#define AppPublisher "Universal Scheduler"
#define AppExeName "UniversalScheduler.exe"
#define BuildDir "..\dist\UniversalScheduler"

[Setup]
AppId={{7C1E5A2B-9D34-4E8F-A6B1-2F0C8D5E4A77}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppPublisher}
DefaultDirName={localappdata}\Programs\UniversalScheduler
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=..\output
OutputBaseFilename=UniversalScheduler-Setup-{#AppVersion}
SetupIconFile=app.ico
UninstallDisplayName={#AppName}
UninstallDisplayIcon={app}\{#AppExeName}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
CloseApplications=yes
RestartApplications=no
; 사용자 설정 파일은 설치 목록에 없으므로 제거할 때도 지워지지 않습니다.

[Languages]
Name: "korean"; MessagesFile: "compiler:Languages\Korean.isl"

[Tasks]
Name: "desktopicon"; Description: "바탕화면에 바로가기 만들기"; GroupDescription: "추가 작업:"

[Files]
; PyInstaller 결과물(dist\UniversalScheduler)을 통째로 복사합니다. (파이썬 내장 — 대상 PC 에 파이썬 불필요)
Source: "{#BuildDir}\{#AppExeName}"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#BuildDir}\_internal\*"; DestDir: "{app}\_internal"; Flags: ignoreversion recursesubdirs createallsubdirs skipifsourcedoesntexist
Source: "{#BuildDir}\*.dll"; DestDir: "{app}"; Flags: ignoreversion skipifsourcedoesntexist
Source: "..\README.md"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExeName}"; WorkingDir: "{app}"; Comment: "범용 PC 작업 스케줄러 열기"
Name: "{autoprograms}\{#AppName} 사용 안내"; Filename: "{app}\README.md"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExeName}"; WorkingDir: "{app}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExeName}"; WorkingDir: "{app}"; Description: "지금 범용 PC 작업 스케줄러 실행"; Flags: nowait postinstall skipifsilent
