#ifndef SourceDir
#error Define SourceDir to the assembled portable directory.
#endif
#ifndef OutDir
#error Define OutDir to a new output directory.
#endif
[Setup]
AppId={{DB69A331-1CF8-42BC-B5B3-848E92054320}
AppName=VOCAL2MIDI Native
AppVersion=3.2.0
AppPublisher=VOCAL2MIDI
DefaultDirName={localappdata}\Programs\VOCAL2MIDI Native
DefaultGroupName=VOCAL2MIDI Native
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
OutputDir={#OutDir}
OutputBaseFilename=VOCAL2MIDI-v3.2.0-UMXL-Windows-x64-setup
Compression=lzma2/fast
SolidCompression=no
WizardStyle=modern
UninstallDisplayIcon={app}\VOCAL2MIDI.exe
[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
[Icons]
Name: "{group}\VOCAL2MIDI"; Filename: "{app}\VOCAL2MIDI.exe"
[Code]
const
  VCRedistUrl = 'https://aka.ms/vs/17/release/vc_redist.x64.exe';

function HasVCRedist: Boolean;
var
  Installed: Cardinal;
begin
  Result := RegQueryDWordValue(HKLM64,
    'SOFTWARE\Microsoft\VisualStudio\14.0\VC\Runtimes\x64',
    'Installed', Installed) and (Installed = 1)
    and FileExists(ExpandConstant('{sys}\msvcp140.dll'))
    and FileExists(ExpandConstant('{sys}\msvcp140_1.dll'))
    and FileExists(ExpandConstant('{sys}\vcruntime140.dll'))
    and FileExists(ExpandConstant('{sys}\vcruntime140_1.dll'));
end;

function InstallVCRedist: Boolean;
var
  TempFile, ErrorText: String;
  ResultCode: Integer;
begin
  Result := False;
  TempFile := '';
  ErrorText := '';
  try
    DownloadTemporaryFile(VCRedistUrl, 'vc_redist.x64.exe', '', nil);
    TempFile := ExpandConstant('{tmp}\vc_redist.x64.exe');
    if not FileExists(TempFile) then
      ErrorText := '下载 Microsoft Visual C++ Redistributable 失败。'
    else if not Exec(TempFile, '/install /quiet /norestart', '', SW_HIDE,
      ewWaitUntilTerminated, ResultCode) then
      ErrorText := '无法启动 Microsoft Visual C++ Redistributable。'
    else if ResultCode <> 0 then
      ErrorText := 'Microsoft Visual C++ Redistributable 返回错误码 ' +
        IntToStr(ResultCode) + '。'
    else if not HasVCRedist then
      ErrorText := '安装完成后仍未检测到 VC++ v14 x64 运行库。'
    else
      Result := True;
  except
    ErrorText := '下载或安装 Microsoft Visual C++ Redistributable 时发生异常。';
  end;
  if (not Result) and (ErrorText <> '') then
    MsgBox(ErrorText + #13#10#13#10 +
      '也可以从微软官方下载页面手动安装：' + #13#10 +
      'https://learn.microsoft.com/en-us/cpp/windows/latest-supported-vc-redist',
      mbError, MB_OK);
end;

function InitializeSetup(): Boolean;
begin
  Result := HasVCRedist;
  if not Result then
  begin
    if MsgBox('检测到缺少 Microsoft Visual C++ v14 x64 运行库。' + #13#10#13#10 +
      '安装程序将从微软官方地址下载并静默安装该运行库，然后继续安装 VOCAL2MIDI。' + #13#10 +
      '是否现在自动下载？', mbConfirmation, MB_YESNO) = IDYES then
      Result := InstallVCRedist;
  end;
  if not Result then
    MsgBox('未检测到 Microsoft Visual C++ v14 x64 运行库，安装已停止。',
      mbError, MB_OK);
end;
