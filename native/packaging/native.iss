#ifndef SourceDir
#error Define SourceDir to the assembled portable directory.
#endif
#ifndef OutDir
#error Define OutDir to a new output directory.
#endif

[Setup]
AppId={{DB69A331-1CF8-42BC-B5B3-848E92054320}
AppName=VOCAL2MIDI Native
AppVersion=3.2.1
AppPublisher=VOCAL2MIDI
DefaultDirName={localappdata}\Programs\VOCAL2MIDI Native
DefaultGroupName=VOCAL2MIDI Native
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
OutputDir={#OutDir}
OutputBaseFilename=VOCAL2MIDI-v3.2.1-UMXL-Windows-x64-setup
Compression=lzma2/fast
SolidCompression=no
WizardStyle=modern
UninstallDisplayIcon={app}\VOCAL2MIDI.exe

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式"; GroupDescription: "附加任务:"; Flags: unchecked

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\VOCAL2MIDI"; Filename: "{app}\VOCAL2MIDI.exe"
Name: "{autodesktop}\VOCAL2MIDI"; Filename: "{app}\VOCAL2MIDI.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\VOCAL2MIDI.exe"; Description: "立即启动 VOCAL2MIDI"; Flags: nowait postinstall skipifsilent

[Code]
const
  VCRedistUrl = 'https://aka.ms/vs/17/release/vc_redist.x64.exe';

var
  DownloadPage: TDownloadWizardPage;
  VCRedistRebootNeeded: Boolean;

function HasVCRedist: Boolean;
var
  Installed, Major, Minor: Cardinal;
begin
  Result := RegQueryDWordValue(HKLM64,
    'SOFTWARE\Microsoft\VisualStudio\14.0\VC\Runtimes\x64',
    'Installed', Installed) and (Installed = 1)
    and RegQueryDWordValue(HKLM64,
      'SOFTWARE\Microsoft\VisualStudio\14.0\VC\Runtimes\x64',
      'Major', Major)
    and RegQueryDWordValue(HKLM64,
      'SOFTWARE\Microsoft\VisualStudio\14.0\VC\Runtimes\x64',
      'Minor', Minor)
    and ((Major > 14) or ((Major = 14) and (Minor >= 30)))
    and FileExists(ExpandConstant('{sys}\msvcp140.dll'))
    and FileExists(ExpandConstant('{sys}\msvcp140_1.dll'))
    and FileExists(ExpandConstant('{sys}\vcruntime140.dll'))
    and FileExists(ExpandConstant('{sys}\vcruntime140_1.dll'));
end;

function OnDownloadProgress(const Url, FileName: String; const Progress, ProgressMax: Int64): Boolean;
begin
  if Progress = ProgressMax then
    Log(Format('Successfully downloaded %s', [FileName]));
  Result := True;
end;

procedure InitializeWizard;
begin
  VCRedistRebootNeeded := False;
  DownloadPage := CreateDownloadPage(
    '正在准备运行环境',
    '正在从微软官方地址下载 Microsoft Visual C++ v14 x64 运行库…',
    @OnDownloadProgress);
end;

function EnsureVCRedist: Boolean;
var
  TempFile, ErrorText: String;
  ResultCode: Integer;
begin
  if HasVCRedist then
  begin
    Result := True;
    Exit;
  end;

  Result := False;
  ErrorText := '';
  if MsgBox('检测到本机缺少或版本过旧：Microsoft Visual C++ v14 x64 运行库（ONNX Runtime 必需）。' + #13#10#13#10 +
    '安装程序将从微软官方地址自动下载并安装该运行库（安装时系统会弹出管理员权限确认），随后继续安装 VOCAL2MIDI。' + #13#10 +
    '是否现在自动下载并安装？', mbConfirmation, MB_YESNO) <> IDYES then
  begin
    MsgBox('未安装 Microsoft Visual C++ v14 x64 运行库，安装已取消。' + #13#10#13#10 +
      '你也可以先从微软官方页面手动安装后再运行本安装程序：' + #13#10 +
      'https://learn.microsoft.com/en-us/cpp/windows/latest-supported-vc-redist',
      mbError, MB_OK);
    Exit;
  end;

  DownloadPage.Clear;
  DownloadPage.Add(VCRedistUrl, 'vc_redist.x64.exe', '');
  DownloadPage.Show;
  try
    try
      DownloadPage.Download;
    except
      if DownloadPage.AbortedByUser then
        ErrorText := '已取消下载 Microsoft Visual C++ Redistributable。'
      else
        ErrorText := '下载 Microsoft Visual C++ Redistributable 失败：' + GetExceptionMessage;
    end;
  finally
    DownloadPage.Hide;
  end;

  if ErrorText = '' then
  begin
    TempFile := ExpandConstant('{tmp}\vc_redist.x64.exe');
    if not FileExists(TempFile) then
      ErrorText := '未找到已下载的 Microsoft Visual C++ Redistributable 安装文件。'
    else if not ShellExec('runas', TempFile, '/install /passive /norestart', '', SW_SHOW,
      ewWaitUntilTerminated, ResultCode) then
      ErrorText := '无法启动 Microsoft Visual C++ Redistributable（可能未授予管理员权限）。'
    else if (ResultCode <> 0) and (ResultCode <> 3010) and (ResultCode <> 1638) then
      ErrorText := 'Microsoft Visual C++ Redistributable 返回错误码 ' + IntToStr(ResultCode) + '。'
    else
    begin
      if ResultCode = 3010 then
        VCRedistRebootNeeded := True;
      if HasVCRedist then
        Result := True
      else
        ErrorText := '安装完成后仍未检测到满足要求的 VC++ v14 x64 运行库。';
    end;
  end;

  if (not Result) and (ErrorText <> '') then
    MsgBox(ErrorText + #13#10#13#10 +
      '你也可以从微软官方页面手动下载并安装：' + #13#10 +
      'https://learn.microsoft.com/en-us/cpp/windows/latest-supported-vc-redist',
      mbError, MB_OK);
end;

function NextButtonClick(CurPageID: Integer): Boolean;
begin
  if CurPageID = wpReady then
    Result := EnsureVCRedist
  else
    Result := True;
end;

function NeedRestart: Boolean;
begin
  Result := VCRedistRebootNeeded;
end;
