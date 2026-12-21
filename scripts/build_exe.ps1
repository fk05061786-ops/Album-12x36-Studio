<#
.SYNOPSIS
    Build the Windows executable for Album 12x36 Studio with PyInstaller.

.DESCRIPTION
    Creates dist\Album12x36Studio\Album12x36Studio.exe from src/main.py.
    Existing build artifacts are only deleted when -Clean is passed.
    The 12x36 app has no external ICC files: sRGB profiles are generated at
    runtime by Pillow/littlecms, which PyInstaller's Pillow hook bundles.

.EXAMPLE
    .\scripts\build_exe.ps1 -DryRun     # print the exact command, build nothing

.EXAMPLE
    .\scripts\build_exe.ps1 -Clean      # rebuild from scratch
#>
[CmdletBinding()]
param(
    [string]$Python = "C:\Users\asus\AppData\Local\Programs\Python\Python312\python.exe",
    [switch]$DryRun,
    [switch]$Clean
)

$ErrorActionPreference = "Stop"
$repoRoot = Split-Path -Parent $PSScriptRoot
Push-Location $repoRoot
try {
    Write-Host "Repo: $repoRoot"

    $hasPyInstaller = (& $Python -c "import importlib.util; print(1 if importlib.util.find_spec('PyInstaller') else 0)") -eq "1"
    if (-not $hasPyInstaller) {
        throw "PyInstaller is not installed for $Python. Run: & '$Python' -m pip install -r requirements.txt"
    }

    $pyInstallerArgs = @(
        "-m", "PyInstaller",
        "--noconfirm",
        "--windowed",
        "--name", "Album12x36Studio",
        "--paths", ".",
        # Theme stylesheet is loaded from disk at runtime.
        "--add-data", "src/ui/theme.qss;src/ui",
        # PySide6 modules actually used by the UI.
        "--hidden-import", "PySide6.QtCore",
        "--hidden-import", "PySide6.QtGui",
        "--hidden-import", "PySide6.QtWidgets",
        # Pillow plugins for photo import, multi-format export and ICC conversion.
        "--hidden-import", "PIL.Image",
        "--hidden-import", "PIL.ImageCms",
        "--hidden-import", "PIL.ImageOps",
        "--hidden-import", "PIL.ImageDraw",
        "--hidden-import", "PIL.JpegImagePlugin",
        "--hidden-import", "PIL.PngImagePlugin",
        "--hidden-import", "PIL.TiffImagePlugin",
        "--hidden-import", "PIL.PdfImagePlugin",
        # PSD inspection/compositing.
        "--hidden-import", "psd_tools",
        "--hidden-import", "psd_tools.api"
    )

    if ($Clean) {
        $pyInstallerArgs += "--clean"
    }

    # Optional face-detection backend: only bundle cv2 when it is installed.
    $hasCv2 = (& $Python -c "import importlib.util; print(1 if importlib.util.find_spec('cv2') else 0)") -eq "1"
    if ($hasCv2) {
        $pyInstallerArgs += @("--hidden-import", "cv2")
        Write-Host "cv2 found: adding the optional face-detection backend."
    } else {
        Write-Host "cv2 not installed: skipping (MediaPipe/Pillow fallback is used)."
    }

    $icon = Join-Path $repoRoot "assets\Album12x36Studio.ico"
    if (Test-Path $icon) {
        $pyInstallerArgs += @(
            "--icon", $icon,
            "--add-data", "assets/Album12x36Studio.ico;assets"
        )
    } else {
        Write-Host "assets\Album12x36Studio.ico not found: building with the default icon."
    }

    $pyInstallerArgs += "src/main.py"

    $display = "& '$Python' " + ($pyInstallerArgs -join " ")
    Write-Host $display
    if ($DryRun) {
        Write-Host "Dry run: nothing was built."
        return
    }

    if ($Clean) {
        # --clean only clears the PyInstaller cache; also drop old output so a
        # stale, locked exe fails with a readable message instead of WinError 5.
        foreach ($folder in @("build\Album12x36Studio", "dist\Album12x36Studio")) {
            if (Test-Path $folder) {
                try {
                    Remove-Item $folder -Recurse -Force -ErrorAction Stop
                    Write-Host "Removed $folder"
                }
                catch {
                    throw "Could not remove '$folder' (close Album12x36Studio.exe first): $($_.Exception.Message)"
                }
            }
        }
    }

    & $Python @pyInstallerArgs
    if ($LASTEXITCODE -ne 0) {
        throw "PyInstaller failed with exit code $LASTEXITCODE"
    }
    Write-Host "Built: dist\Album12x36Studio\Album12x36Studio.exe"
}
finally {
    Pop-Location
}
