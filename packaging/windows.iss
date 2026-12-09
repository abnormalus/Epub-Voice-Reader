#ifndef AppVersion
#define AppVersion "0.1.0"
#endif

[Setup]
AppId=net.epubreader.app
AppName=Epub Reader
AppVersion={#AppVersion}
DefaultDirName={localappdata}\Programs\Epub Reader
DefaultGroupName=Epub Reader
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\release
OutputBaseFilename=Epub-Reader-Windows-x64
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
LicenseFile=..\LICENSE

[Files]
Source: "..\dist\Epub Reader\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Tasks]
Name: "startatlogin"; Description: "Run Epub Reader in the background when I sign in"; Flags: unchecked

[Registry]
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "Epub Reader"; ValueData: """{app}\Epub Reader.exe"" --no-browser"; Tasks: startatlogin; Flags: uninsdeletevalue

[Icons]
Name: "{group}\Epub Reader"; Filename: "{app}\Epub Reader.exe"

[Run]
Filename: "{app}\Epub Reader.exe"; Description: "Open Epub Reader"; Flags: postinstall nowait skipifsilent

[Code]
var
  LibraryPage: TInputDirWizardPage;

procedure InitializeWizard;
begin
  LibraryPage := CreateInputDirPage(wpSelectDir, 'Calibre library',
    'Choose the folder containing metadata.db',
    'Leave the field blank to choose a library in Preferences after installation.',
    False, '');
  LibraryPage.Add('Calibre library folder:');
end;

function NextButtonClick(CurPageID: Integer): Boolean;
var
  LibraryPath: String;
begin
  Result := True;
  if CurPageID = LibraryPage.ID then
  begin
    LibraryPath := Trim(LibraryPage.Values[0]);
    if (LibraryPath <> '') and not FileExists(AddBackslash(LibraryPath) + 'metadata.db') then
    begin
      MsgBox('Choose a Calibre folder containing metadata.db, or leave the field blank.', mbError, MB_OK);
      Result := False;
    end;
  end;
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  LibraryPath: String;
  ResultCode: Integer;
begin
  if CurStep = ssPostInstall then
  begin
    LibraryPath := Trim(LibraryPage.Values[0]);
    if LibraryPath <> '' then
    begin
      if not Exec(ExpandConstant('{app}\Epub Reader.exe'),
        '--configure-library "' + ExcludeTrailingBackslash(LibraryPath) + '"', '',
        SW_HIDE, ewWaitUntilTerminated, ResultCode) or (ResultCode <> 0) then
        MsgBox('The library could not be saved. Choose it in Preferences after opening Epub Reader.', mbInformation, MB_OK);
    end;
  end;
end;
