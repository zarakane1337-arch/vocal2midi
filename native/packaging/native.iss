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
function InitializeSetup(): Boolean;
var
  Installed: Cardinal;
begin
  { The CPU ONNX Runtime DLL imports MSVC v14 libraries, which Windows does
    not guarantee. Never bundle an arbitrary copy from System32 or install
    the redistributable silently. A missing prerequisite blocks setup. }
  Result := RegQueryDWordValue(HKLM64, 'SOFTWARE\Microsoft\VisualStudio\14.0\VC\Runtimes\x64',
    'Installed', Installed) and (Installed = 1)
    and FileExists(ExpandConstant('{sys}\msvcp140.dll'))
    and FileExists(ExpandConstant('{sys}\msvcp140_1.dll'))
    and FileExists(ExpandConstant('{sys}\vcruntime140.dll'))
    and FileExists(ExpandConstant('{sys}\vcruntime140_1.dll'));
  if not Result then
    MsgBox('Microsoft Visual C++ v14 x64 Redistributable is required. Install the current x64 redistributable from Microsoft before running setup again:' + #13#10 +
      'https://learn.microsoft.com/en-us/cpp/windows/latest-supported-vc-redist', mbError, MB_OK);
end;
