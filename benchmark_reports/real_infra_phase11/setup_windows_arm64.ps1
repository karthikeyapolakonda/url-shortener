<#
.SYNOPSIS
  Read-only Windows 11 ARM64 diagnostic & guided Docker/WSL2 setup helper for Phase 11.

.DESCRIPTION
  Checks administrator status, HypervisorPresent, WSL2 installation, Docker Desktop presence,
  winget package availability, RAM, free disk space, and local ports required by docker-compose.yml.
  Prints the exact elevated commands to install WSL2 + Docker Desktop ARM64 and the recommended
  .wslconfig cap for a ~16 GB host.

  SAFETY: This script NEVER installs software, modifies system features, writes .wslconfig,
  or reboots Windows automatically.
#>

[CmdletBinding()]
param()

$ErrorActionPreference = "Continue"

Write-Host "=== Phase 11 Windows ARM64 Environment Diagnostic (Read-Only) ===" -ForegroundColor Cyan

# 1. OS & Architecture
$os = Get-CimInstance Win32_OperatingSystem
$cs = Get-CimInstance Win32_ComputerSystem
$cpu = Get-CimInstance Win32_Processor | Select-Object -First 1
$disk = Get-PSDrive -Name C
$isAdmin = ([Security.Principal.WindowsPrincipal] [Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
    [Security.Principal.WindowsBuiltInRole]::Administrator
)

Write-Host ("OS            : {0} ({1}, Build {2})" -f $os.Caption, $os.OSArchitecture, $os.BuildNumber)
Write-Host ("CPU           : {0} ({1} cores / {2} logical)" -f $cpu.Name.Trim(), $cpu.NumberOfCores, $cpu.NumberOfLogicalProcessors)
Write-Host ("RAM           : {0:N2} GB total / {1:N2} GB free" -f ($cs.TotalPhysicalMemory / 1GB), ($os.FreePhysicalMemory / 1MB))
Write-Host ("Disk (C:)     : {0:N2} GB free" -f ($disk.Free / 1GB))
Write-Host ("Hypervisor    : {0}" -f $cs.HypervisorPresent)
Write-Host ("IsAdmin       : {0}" -f $isAdmin)

# 2. WSL2 status
Write-Host "`n--- WSL2 Status ---" -ForegroundColor Yellow
$wslCmd = Get-Command wsl.exe -ErrorAction SilentlyContinue
if ($null -eq $wslCmd) {
    Write-Host "WSL           : MISSING (wsl.exe not found)" -ForegroundColor Red
} else {
    $env:WSL_UTF8 = "1"
    $prevEAP = $ErrorActionPreference
    $ErrorActionPreference = "SilentlyContinue"
    $wslOut = (cmd /c "wsl.exe --list --verbose 2>&1") | Out-String
    $ErrorActionPreference = $prevEAP
    $wslClean = ($wslOut -replace "`0", "").Trim()
    if ($wslClean) { Write-Host $wslClean } else { Write-Host "WSL           : No output returned" }
}

# 3. Docker Desktop & CLI status
Write-Host "`n--- Docker Status ---" -ForegroundColor Yellow
$dockerCmd = Get-Command docker.exe -ErrorAction SilentlyContinue
$ddPaths = @(
    "$Env:ProgramFiles\Docker\Docker\Docker Desktop.exe",
    "$Env:LocalAppData\Docker\Docker Desktop.exe"
)
$ddFound = $ddPaths | Where-Object { Test-Path $_ } | Select-Object -First 1
if ($dockerCmd) {
    Write-Host ("docker CLI    : FOUND ({0})" -f $dockerCmd.Source) -ForegroundColor Green
    & docker.exe --version
    $composeVer = (& docker.exe compose version 2>&1) | Out-String
    Write-Host ("compose       : {0}" -f $composeVer.Trim())
} else {
    Write-Host "docker CLI    : MISSING" -ForegroundColor Red
}
if ($ddFound) {
    Write-Host ("Docker Desktop: FOUND ({0})" -f $ddFound) -ForegroundColor Green
} else {
    Write-Host "Docker Desktop: MISSING" -ForegroundColor Red
}

# 4. winget availability (read-only lookup)
Write-Host "`n--- winget Check ---" -ForegroundColor Yellow
$wingetCmd = Get-Command winget.exe -ErrorAction SilentlyContinue
if ($wingetCmd) {
    Write-Host ("winget        : FOUND ({0})" -f $wingetCmd.Source) -ForegroundColor Green
} else {
    Write-Host "winget        : MISSING" -ForegroundColor Red
}

# 5. Port availability for docker-compose.yml + Locust
Write-Host "`n--- Required Host Ports ---" -ForegroundColor Yellow
$ports = @(
    @{ Port = 5432; Service = "postgres" },
    @{ Port = 6432; Service = "pgbouncer" },
    @{ Port = 6379; Service = "redis-cache" },
    @{ Port = 6380; Service = "redis-streams" },
    @{ Port = 8000; Service = "nginx (API gateway)" },
    @{ Port = 9090; Service = "prometheus" },
    @{ Port = 3001; Service = "grafana" },
    @{ Port = 8089; Service = "locust-master (opt-in)" }
)
foreach ($p in $ports) {
    $listener = Get-NetTCPConnection -LocalPort $p.Port -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($listener) {
        Write-Host ("  Port {0,-5} ({1,-22}): IN USE by PID {2}" -f $p.Port, $p.Service, $listener.OwningProcess) -ForegroundColor Red
    } else {
        Write-Host ("  Port {0,-5} ({1,-22}): FREE" -f $p.Port, $p.Service) -ForegroundColor Green
    }
}

# 6. Check existing .wslconfig
Write-Host "`n--- .wslconfig Recommendation (15.61 GB Host) ---" -ForegroundColor Yellow
$wslConfigPath = Join-Path $Env:USERPROFILE ".wslconfig"
if (Test-Path $wslConfigPath) {
    Write-Host ("Existing {0}:" -f $wslConfigPath) -ForegroundColor Cyan
    Get-Content $wslConfigPath
} else {
    Write-Host ("Not present at {0}. Recommended contents to avoid starving Windows:" -f $wslConfigPath)
    @"
[wsl2]
memory=8GB
processors=6
swap=4GB
localhostForwarding=true
"@ | Write-Host
}

# 7. Check Windows Optional Features safely one-by-one (only if elevated)
Write-Host "`n--- Windows Virtualization Features ---" -ForegroundColor Yellow
if ($isAdmin) {
    foreach ($feat in @("Microsoft-Windows-Subsystem-Linux", "VirtualMachinePlatform")) {
        $f = Get-WindowsOptionalFeature -Online -FeatureName $feat -ErrorAction SilentlyContinue
        if ($f) {
            Write-Host ("  {0}: {1}" -f $feat, $f.State)
        } else {
            Write-Host ("  {0}: Unable to query" -f $feat) -ForegroundColor DarkYellow
        }
    }
} else {
    Write-Host "  Skipped (requires Administrator PowerShell)." -ForegroundColor DarkYellow
}

# 8. Guided manual steps (NEVER executed automatically)
Write-Host "`n=== Guided Manual Installation Steps (NOT Executed Automatically) ===" -ForegroundColor Cyan
Write-Host "Windows 11 Home ARM64 requires WSL2 backend for Docker Desktop (no Hyper-V VM mode)."
Write-Host "Run these commands yourself in an Administrator PowerShell window:"
Write-Host "  1. wsl --install --no-distribution"
Write-Host "     (Reboot Windows when prompted)"
Write-Host "  2. wsl --install -d Ubuntu-24.04"
Write-Host "  3. Save the recommended .wslconfig above to $wslConfigPath, then run: wsl --shutdown"
Write-Host "  4. winget install --id Docker.DockerDesktop --accept-source-agreements --accept-package-agreements"
Write-Host "     (Start Docker Desktop -> Settings -> General -> 'Use the WSL 2 based engine')"
Write-Host "     (Settings -> Resources -> WSL Integration -> Enable Ubuntu-24.04)"
Write-Host "  5. Inside Ubuntu-24.04 WSL2 terminal, verify:"
Write-Host "       docker info --format '{{.Architecture}} {{.ServerVersion}}'"
Write-Host "       docker compose version"
Write-Host "  6. Run the Phase 11 real-infra validation suite:"
Write-Host "       bash benchmark_reports/real_infra_phase11/run_real_infra_validation.sh --skip-soak"
Write-Host "       # or full run including 15m + 30m soak:"
Write-Host "       bash benchmark_reports/real_infra_phase11/run_real_infra_validation.sh"
