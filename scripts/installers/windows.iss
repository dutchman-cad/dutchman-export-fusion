; Inno Setup uses the exporter's existing atomic install-addin operation.
#ifndef Version
  #error Version is required
#endif
[Setup]
AppId=DutchmanExportFusion
AppName=Dutchman Export
AppVersion={#Version}
VersionInfoVersion={#NumericVersion}
AppVerName=Dutchman Export {#Version}
AppPublisher=Dutchman contributors
DefaultDirName={code:SupportDir}
DisableDirPage=yes
DisableProgramGroupPage=yes
UsePreviousAppDir=no
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
WizardStyle=modern
DisableWelcomePage=no
LicenseFile=..\..\LICENSE
SetupIconFile={#Artwork}\installer.ico
UninstallDisplayName=Dutchman Export
UninstallDisplayIcon={app}\installer.ico
WizardImageFile={#Artwork}\wizard.bmp,{#Artwork}\wizard@2x.bmp
WizardSmallImageFile={#Artwork}\wizard-small.bmp,{#Artwork}\wizard-small@2x.bmp
OutputDir={#Output}
OutputBaseFilename=dutchman-export-fusion-{#Version}-windows-setup
Compression=lzma2
SolidCompression=yes
CloseApplications=no
RestartApplications=no
Uninstallable=yes
ExtraDiskSpaceRequired={#PayloadSize}

[Messages]
WelcomeLabel2=This installs Dutchman Export into Fusion for your account. An earlier add-in is replaced. Start Fusion once before installing.%n%nAfter installing, start Fusion again, then choose Utilities > Add-Ins > Export to SolidCraft...
FinishedLabel=The add-in is installed. Start Fusion again, then choose Utilities > Add-Ins > Export to SolidCraft...%n%nNot there? Open Scripts and Add-Ins in the same menu, select DutchmanExport, and turn on Run.
FinishedLabelNoIcons=The add-in is installed. Start Fusion again, then choose Utilities > Add-Ins > Export to SolidCraft...%n%nNot there? Open Scripts and Add-Ins in the same menu, select DutchmanExport, and turn on Run.

[Files]
Source: "{#Binary}"; Flags: dontcopy
Source: "{#Artwork}\installer.ico"; DestDir: "{app}"; Flags: ignoreversion

[INI]
Filename: "{app}\install.ini"; Section: "Payload"; Key: "AddIns"; String: "{code:AddinsDir}"

[UninstallDelete]
Type: files; Name: "{app}\install.ini"
Type: filesandordirs; Name: "{code:AddinsDir}\DutchmanExport"
Type: files; Name: "{code:SettingsDir}\new-version.json"
Type: files; Name: "{code:SettingsDir}\new-version.tmp"
Type: dirifempty; Name: "{code:SettingsDir}"

[Code]
var SavedAddins: String;
function Profile: String;
begin
  Result := ExpandConstant('{param:PROFILE|}');
end;

function SupportDir(Param: String): String;
begin
  if Profile <> '' then
    Result := Profile + '\Local\DutchmanExportInstaller'
  else
    Result := ExpandConstant('{localappdata}\DutchmanExportInstaller');
end;

function AddinsDir(Param: String): String;
begin
  if IsUninstaller then begin
    Result := SavedAddins;
    Exit;
  end;
  if Profile <> '' then
    Result := Profile + '\Roaming'
  else
    Result := ExpandConstant('{userappdata}');
  Result := Result + '\Autodesk\Autodesk Fusion 360\API\AddIns';
end;

function SettingsDir(Param: String): String;
begin
  if Profile <> '' then
    Result := Profile + '\Roaming'
  else
    Result := ExpandConstant('{userappdata}');
  Result := Result + '\dutchman-export-fusion';
end;

function FusionRunning: Boolean;
var Locator, Services, Processes: Variant;
begin
  Result := False;
  try
    Locator := CreateOleObject('WbemScripting.SWbemLocator');
    Services := Locator.ConnectServer('', 'root\CIMV2');
    Processes := Services.ExecQuery('SELECT Name FROM Win32_Process WHERE Name = ''Fusion360.exe''');
    Result := Processes.Count > 0;
  except
    Log('Could not check whether Fusion is running.');
  end;
end;

function InitializeSetup: Boolean;
begin
  Result := False;
  if not DirExists(ExtractFileDir(AddinsDir(''))) then begin
    SuppressibleMsgBox('Fusion''s add-in folder was not found. Start Fusion once, then run this installer again.', mbError, MB_OK, IDOK);
    Exit;
  end;
  Result := True;
  // Return means No. A silent setup, which shows no question, goes on.
  if FusionRunning then
    Result := SuppressibleMsgBox('Fusion is running. You can continue, but replacing an add-in in use may fail. Continue without closing Fusion?', mbConfirmation, MB_YESNO or MB_DEFBUTTON2, IDYES) = IDYES;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var ExitCode: Integer;
begin
  Result := '';
  ExtractTemporaryFile('dutchman-export-fusion.exe');
  if not Exec(ExpandConstant('{tmp}\dutchman-export-fusion.exe'),
      'install-addin --app-dir "' + AddinsDir('') + '"', '', SW_HIDE,
      ewWaitUntilTerminated, ExitCode) then
    Result := 'The add-in installer could not start. No new add-in was installed.'
  else if ExitCode <> 0 then
    Result := 'The add-in could not be installed. Close Fusion if it is using the add-in, check folder permissions, and try again.';
end;

function InitializeUninstall: Boolean;
begin
  SavedAddins := GetIniString('Payload', 'AddIns', '', ExpandConstant('{app}\install.ini'));
  Result := (SavedAddins <> '') and (ExtractFileName(SavedAddins) = 'AddIns');
  if not Result then
    MsgBox('The installation record is missing. Remove only the DutchmanExport folder from Fusion''s AddIns folder.', mbError, MB_OK)
  else if FusionRunning then
    Result := SuppressibleMsgBox('Fusion is running and keeps the add-in loaded until it closes. Uninstall it now?', mbConfirmation, MB_YESNO, IDYES) = IDYES;
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssDone then
    RegWriteDWordValue(HKCU, 'Software\Microsoft\Windows\CurrentVersion\Uninstall\DutchmanExportFusion_is1',
      'EstimatedSize', {#InstalledKiB});
end;
