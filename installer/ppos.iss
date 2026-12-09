; ProcessPlanningOS の Windows インストーラー(Inno Setup 6)。build.py が /D で値を渡してコンパイルする。
; 配布物とデータの並びは ppos_setup/layout.py、手順は README.md を見る。

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#ifndef StageDir
  #define StageDir "build\stage"
#endif
#ifndef RedistDir
  #define RedistDir "build\redist"
#endif
#ifndef PgVersion
  #define PgVersion "?"
#endif
#define AppName "ProcessPlanningOS"
#define DataDir "{commonappdata}\ProcessPlanningOS"

[Setup]
; AppId はアップデート(v2.0)でも同じ値を使う。変えない
AppId={{9C1FA907-D327-4426-A2BB-ADD801176831}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppName}
VersionInfoVersion={#AppVersion}
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=admin
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
OutputBaseFilename={#AppName}-Setup-{#AppVersion}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
SetupLogging=yes
UninstallDisplayName={#AppName}
UninstallDisplayIcon={app}\python\python.exe
CloseApplications=no
RestartApplications=no

[Languages]
Name: "ja"; MessagesFile: "compiler:Languages\Japanese.isl"

[Tasks]
Name: "desktopicon"; Description: "デスクトップにショートカットを作る"; GroupDescription: "ショートカット:"

[Files]
Source: "{#StageDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#RedistDir}\vc_redist.x64.exe"; DestDir: "{tmp}"; Flags: deleteafterinstall

[Dirs]
; 記録(PostgreSQL のデータ)と設定。アンインストールしても消さない
Name: "{#DataDir}"; Flags: uninsneveruninstall

[Icons]
Name: "{group}\ProcessPlanningOS を開く"; Filename: "{app}\python\pythonw.exe"; Parameters: "-m ppos_setup open"; WorkingDir: "{app}"; Comment: "計画の画面をブラウザで開く"
Name: "{group}\データのフォルダ"; Filename: "{#DataDir}"
Name: "{group}\ProcessPlanningOS のアンインストール"; Filename: "{uninstallexe}"
Name: "{autodesktop}\ProcessPlanningOS"; Filename: "{app}\python\pythonw.exe"; Parameters: "-m ppos_setup open"; WorkingDir: "{app}"; Comment: "計画の画面をブラウザで開く"; Tasks: desktopicon
; ログオンしたらローカルサーバーを起動しておく(動いていれば何もしない)
Name: "{commonstartup}\ProcessPlanningOS サーバー"; Filename: "{app}\python\pythonw.exe"; Parameters: "-m ppos_setup serve"; WorkingDir: "{app}"

[Run]
Filename: "{app}\python\pythonw.exe"; Parameters: "-m ppos_setup open"; WorkingDir: "{app}"; Description: "ProcessPlanningOS を開く"; Flags: postinstall nowait skipifsilent

[UninstallRun]
; ローカルサーバーと DB のサービスを止め、サービスの登録を消す。データは残す
Filename: "{app}\python\python.exe"; Parameters: "-m ppos_setup uninstall"; WorkingDir: "{app}"; Flags: runhidden waituntilterminated; RunOnceId: "PposStopServices"

[UninstallDelete]
; 実行中にできた __pycache__ などを消す({app} の中だけ。データは {commonappdata})
Type: filesandordirs; Name: "{app}"

[Code]
const
  SetupLog = '{commonappdata}\ProcessPlanningOS\logs\install.log';

function VCRedistNeeded(): Boolean;
var
  Installed: Cardinal;
begin
  Result := not (RegQueryDWordValue(HKLM64, 'SOFTWARE\Microsoft\VisualStudio\14.0\VC\Runtimes\x64', 'Installed', Installed) and (Installed = 1));
end;

function RunSetupCommand(const Command: String): Integer;
var
  ResultCode: Integer;
begin
  if not Exec(ExpandConstant('{app}\python\python.exe'), '-m ppos_setup ' + Command, ExpandConstant('{app}'),
              SW_HIDE, ewWaitUntilTerminated, ResultCode) then
    ResultCode := -1;
  Result := ResultCode;
end;

// 上書きインストール: ファイルを置き換える前に、動いているサーバーと DB を止める
function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  ResultCode: Integer;
  OldPython: String;
begin
  Result := '';
  OldPython := AddBackslash(WizardDirValue) + 'python\python.exe';
  if FileExists(OldPython) then
    Exec(OldPython, '-m ppos_setup uninstall', WizardDirValue, SW_HIDE, ewWaitUntilTerminated, ResultCode);
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  ResultCode: Integer;
begin
  if CurStep = ssPostInstall then
  begin
    if VCRedistNeeded() then
    begin
      WizardForm.StatusLabel.Caption := 'Visual C++ ランタイムを入れています...';
      Exec(ExpandConstant('{tmp}\vc_redist.x64.exe'), '/install /quiet /norestart', '', SW_HIDE,
           ewWaitUntilTerminated, ResultCode);
      Log('vc_redist exit code: ' + IntToStr(ResultCode));
    end;
    WizardForm.StatusLabel.Caption := 'データベース(PostgreSQL {#PgVersion})を準備しています...';
    ResultCode := RunSetupCommand('install');
    Log('ppos_setup install exit code: ' + IntToStr(ResultCode));
    if ResultCode <> 0 then
      SuppressibleMsgBox('データベースの準備に失敗しました(終了コード ' + IntToStr(ResultCode) + ')。' + #13#10 +
        '記録は消えていません。次のファイルを担当者に送ってください:' + #13#10 + ExpandConstant(SetupLog),
        mbCriticalError, MB_OK, IDOK);
  end;
end;
