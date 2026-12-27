# Run in a separate pwsh step before preparing or resuming a Windows build.
param([string]$Work = 'D:\c')

$ErrorActionPreference = 'Stop'
$root = [IO.Path]::TrimEndingDirectorySeparator([IO.Path]::GetFullPath($Work)) + '-sdk'
$sdk = "$root\Windows Kits\10"
$vs = "$root\VS"
$version = '10.0.28000.0'
$packageVersion = '10.0.28000.2270'
$programFiles = [Environment]::GetFolderPath('ProgramFilesX86')
$debuggers = "$programFiles\Windows Kits\10\Debuggers"
$installed = & "$programFiles\Microsoft Visual Studio\Installer\vswhere.exe" -latest -products '*' -version '[18.0,19.0)' -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 Microsoft.VisualStudio.Component.VC.ATL -property installationPath
if (!$installed) { throw 'Visual Studio 2026 with C++ and ATL is required' }
$toolset = (Get-Content "$installed\VC\Auxiliary\Build\Microsoft.VCToolsVersion.default.txt" -Raw).Trim()
Write-Host "Using $installed, MSVC $toolset, Windows SDK $packageVersion at $sdk"

# Keep both the SDK and links to host tools outside the checkpoint directory.
function Install-SdkPackage($name, $destination, $sha512) {
    $file = "$name.$packageVersion.nupkg"
    $url = "https://api.nuget.org/v3-flatcontainer/$name/$packageVersion/$file"
    New-Item -ItemType Directory -Force -Path $destination | Out-Null
    curl.exe -fsSL --retry 4 $url -o "$root\$file"
    if ($LASTEXITCODE) { throw "Cannot download $url" }
    $hash = (Get-FileHash -Algorithm SHA512 -LiteralPath "$root\$file").Hash
    if ($hash -ne [Convert]::ToHexString([Convert]::FromBase64String($sha512))) {
        throw "Wrong NuGet SHA512 for $name"
    }
    tar.exe -xf "$root\$file" -C $destination --strip-components 1 'c/*'
    if ($LASTEXITCODE) { throw "Cannot extract $file" }
    Remove-Item -LiteralPath "$root\$file"
}

if (!(Test-Path "$root\$packageVersion.ready")) {
    Install-SdkPackage 'microsoft.windows.sdk.cpp' $sdk 'dQjr0W5oTPTsOCS8YCYQivFJG3Ypc+gRcnAfrTa6jIwK3nDFSLwNy0m9TUqWuzUMdQZQdD5RXHCJ9fcUxaYi8A=='
    Install-SdkPackage 'microsoft.windows.sdk.cpp.x64' "$sdk\Lib\$version" 'WhB8d1r7+9OX8tXCKkwXubz4539F0cqxWPyYXILgqQnjAxCmZVaAaxE/9Ka44ELsziRi5BaSbx4KLxyZmOe0zA=='
    Install-SdkPackage 'microsoft.windows.sdk.cpp.x86' "$sdk\Lib\$version" 'QBQdjfL+NxQI4K6smE+VenNjUo7uCv8077oKVCCrNTFrWGJwa6NHdjUu5wu7JcecPJVjs2KNefYgdrnK66cTwQ=='
    New-Item -ItemType File -Path "$root\$packageVersion.ready" | Out-Null
}

New-Item -ItemType Directory -Force -Path "$vs\VC" | Out-Null
$links = @{ "$sdk\Debuggers" = $debuggers }
foreach ($dir in 'DIA SDK', 'VC\Tools', 'VC\Auxiliary', 'VC\Redist') {
    $links["$vs\$dir"] = "$installed\$dir"
}
foreach ($link in $links.Keys) {
    if (!(Test-Path -LiteralPath $link)) {
        New-Item -ItemType Junction -Path $link -Target $links[$link] | Out-Null
    }
}
foreach ($file in "$sdk\Debuggers\x64\dbghelp.dll", "$sdk\Debuggers\x64\dbgcore.dll", "$vs\DIA SDK\bin\amd64\msdia140.dll", "$sdk\bin\$version\x64\midl.exe") {
    if (!(Test-Path -LiteralPath $file)) { throw "Missing toolchain file $file" }
}

# Chromium calls VC\vcvarsall.bat with an explicit SDK version. The installed
# VS script only discovers registered kits, so expose a private entry point.
@"
@echo off
set "VSCMD_ARG_TGT_ARCH=x64"
if /i "%~1"=="amd64_x86" set "VSCMD_ARG_TGT_ARCH=x86"
if /i "%~1"=="x86" set "VSCMD_ARG_TGT_ARCH=x86"
if /i "%~1"=="amd64_arm64" exit /b 1
set "VSCMD_ARG_HOST_ARCH=x64"
set "VSINSTALLDIR=$vs\"
set "VCINSTALLDIR=%VSINSTALLDIR%VC\"
set "VCToolsVersion=$toolset"
set "VCToolsInstallDir=%VCINSTALLDIR%Tools\MSVC\%VCToolsVersion%\"
set "WindowsSdkDir=$sdk\"
set "WindowsSDKVersion=$version\"
set "WindowsSDKLibVersion=%WindowsSDKVersion%"
set "WindowsSdkBinPath=%WindowsSdkDir%bin\"
set "WindowsSdkVerBinPath=%WindowsSdkBinPath%%WindowsSDKVersion%"
set "UniversalCRTSdkDir=%WindowsSdkDir%"
set "UCRTVersion=$version"
set "DIA_SDK=%VSINSTALLDIR%DIA SDK"
set "SI=%WindowsSdkDir%Include\%WindowsSDKVersion%"
set "SL=%WindowsSdkDir%Lib\%WindowsSDKVersion%"
set "INCLUDE=%VCToolsInstallDir%include;%VCToolsInstallDir%atlmfc\include;%SI%ucrt;%SI%shared;%SI%um;%SI%winrt;%SI%cppwinrt"
set "LIB=%VCToolsInstallDir%lib\%VSCMD_ARG_TGT_ARCH%;%VCToolsInstallDir%atlmfc\lib\%VSCMD_ARG_TGT_ARCH%;%SL%ucrt\%VSCMD_ARG_TGT_ARCH%;%SL%um\%VSCMD_ARG_TGT_ARCH%"
set "LIBPATH=%LIB%;%WindowsSdkDir%UnionMetadata\%UCRTVersion%;%WindowsSdkDir%References\%UCRTVersion%"
set "PATH=%VCToolsInstallDir%bin\Hostx64\%VSCMD_ARG_TGT_ARCH%;%VCToolsInstallDir%bin\Hostx64\x64;%WindowsSdkVerBinPath%x64;%DIA_SDK%\bin\amd64;%PATH%"
exit /b 0
"@ | Set-Content "$vs\VC\vcvarsall.bat" -Encoding ascii

Push-Location $root
try {
    @'
#include <windows.h>
#include <atlbase.h>
int main() { return GetCurrentProcessId() == 0; }
'@ | Set-Content probe.cpp -Encoding ascii
    '1 RCDATA { 1 }' | Set-Content probe.rc -Encoding ascii
    cmd.exe /d /c "call VS\VC\vcvarsall.bat amd64 $version && rc.exe /nologo probe.rc && cl.exe /nologo /EHsc probe.cpp probe.res && probe.exe"
    if ($LASTEXITCODE) { throw "Windows SDK $version compile/link probe failed" }
} finally {
    Pop-Location
}

@"
DEPOT_TOOLS_WIN_TOOLCHAIN=0
GYP_MSVS_OVERRIDE_PATH=$vs
vs2026_install=$vs
WindowsSdkDir=$sdk\
WindowsSDKVersion=$version\
UniversalCRTSdkDir=$sdk\
UCRTVersion=$version
"@ | Add-Content $env:GITHUB_ENV -Encoding utf8
"$sdk\bin\$version\x64" | Add-Content $env:GITHUB_PATH -Encoding utf8
