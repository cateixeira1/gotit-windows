; Instalador do Got It! para Windows (Inno Setup 6.3+ ou 7). Gerado pelo build.ps1.

#define AppName "Got It!"
#define AppVersion "0.5.3"
#define AppExe "GotIt.exe"

[Setup]
AppId={{9C2B7E14-5A63-4F0D-8E2B-41C6D7A90F3E}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher=Color Software
AppPublisherURL=https://colorsoftware.com.br
DefaultDirName={autopf}\Got It
DefaultGroupName=Got It!
DisableProgramGroupPage=yes
OutputDir=..\dist
OutputBaseFilename=GotIt_Setup_{#AppVersion}
SetupIconFile=..\assets\GotIt.ico
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#AppName}
Compression=lzma2/max
SolidCompression=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
; Sem pedir senha de administrador: instala para a pessoa (dá para escolher "para todos" no assistente).
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
WizardStyle=modern
CloseApplications=yes
VersionInfoVersion={#AppVersion}
VersionInfoProductName={#AppName}
VersionInfoDescription=Instalador do {#AppName}

[Languages]
Name: "brazilianportuguese"; MessagesFile: "compiler:Languages\BrazilianPortuguese.isl"

[Tasks]
Name: "desktopicon"; Description: "Criar atalho na área de trabalho"; GroupDescription: "Atalhos:"

[Files]
Source: "..\dist\GotIt\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
; O AppUserModelID é o mesmo que o app declara ao abrir (main.py): a janela fica ligada ao atalho
; e a barra de tarefas mostra o ícone do Got It!.
Name: "{autoprograms}\Got It!"; Filename: "{app}\{#AppExe}"; IconFilename: "{app}\{#AppExe}"; AppUserModelID: "ColorSoftware.GotIt"
Name: "{autodesktop}\Got It!"; Filename: "{app}\{#AppExe}"; IconFilename: "{app}\{#AppExe}"; AppUserModelID: "ColorSoftware.GotIt"; Tasks: desktopicon

[Registry]
; 0.5.0: envio cifrado do Prumo PDF (.gotitenv) abre no Got It!, que guarda o PDF no cofre numa nota nova.
Root: HKA; Subkey: "Software\Classes\.gotitenv"; ValueType: string; ValueName: ""; ValueData: "GotIt.Envelope"; Flags: uninsdeletevalue
Root: HKA; Subkey: "Software\Classes\GotIt.Envelope"; ValueType: string; ValueName: ""; ValueData: "Envio cifrado para o Got It!"; Flags: uninsdeletekey
Root: HKA; Subkey: "Software\Classes\GotIt.Envelope\DefaultIcon"; ValueType: string; ValueName: ""; ValueData: "{app}\{#AppExe},0"
Root: HKA; Subkey: "Software\Classes\GotIt.Envelope\shell\open\command"; ValueType: string; ValueName: ""; ValueData: """{app}\{#AppExe}"" ""%1"""
; "Abrir com › Got It!" nos arquivos do Word (não troca o programa padrão do .docx).
Root: HKA; Subkey: "Software\Classes\GotIt.docx"; ValueType: string; ValueName: ""; ValueData: "Documento do Word"; Flags: uninsdeletekey
Root: HKA; Subkey: "Software\Classes\GotIt.docx\DefaultIcon"; ValueType: string; ValueName: ""; ValueData: "{app}\{#AppExe},0"
Root: HKA; Subkey: "Software\Classes\GotIt.docx\shell\open\command"; ValueType: string; ValueName: ""; ValueData: """{app}\{#AppExe}"" ""%1"""
Root: HKA; Subkey: "Software\Classes\.docx\OpenWithProgids"; ValueType: string; ValueName: "GotIt.docx"; ValueData: ""; Flags: uninsdeletevalue
Root: HKA; Subkey: "Software\Classes\Applications\{#AppExe}\SupportedTypes"; ValueType: string; ValueName: ".docx"; ValueData: ""; Flags: uninsdeletekey

[Run]
; Leitor isolado (0.3.0): o AppContainer só lê pastas liberadas para "todos os pacotes de aplicativo" (como
; Arquivos de Programas). Instalado só para a pessoa (%LOCALAPPDATA%\Programs), a pasta do Got It! é
; liberada aqui, só para leitura, igual a Arquivos de Programas. Se faltar, o app libera na primeira vez.
Filename: "{sys}\icacls.exe"; Parameters: """{app}"" /grant *S-1-15-2-1:(OI)(CI)RX /C /Q"; Flags: runhidden waituntilterminated
Filename: "{app}\{#AppExe}"; Description: "Abrir o Got It!"; Flags: nowait postinstall skipifsilent
