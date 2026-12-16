param([switch]$Rebuild, [switch]$NoBrowser, [switch]$LocalOnly)

$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$envFile = Join-Path $root '.env.original-local'
$composeFile = Join-Path $root 'docker-compose.original-local.yml'
$project = 'comprefacil-original-local'
$baseUrl = 'http://127.0.0.1:3001'
$gateUrl = 'http://127.0.0.1:3004'
$expectedHostName = 'desktop-fft5buj.tail23b7c4.ts.net'
$runtime = Join-Path $root 'demo/.runtime'

function Assert-Exit([string]$step) {
  if ($LASTEXITCODE -ne 0) { throw "$step falló (código $LASTEXITCODE)." }
}

function Status([string]$url, [string]$cookieJar = '') {
  $args = @('-s','-o','NUL','-w','%{http_code}','--max-time','12')
  if ($cookieJar) { $args += @('-b',$cookieJar) }
  $args += $url
  $code = & curl.exe @args 2>$null
  if ($LASTEXITCODE -ne 0) { return '000' }
  return $code
}

function PrivateHttpsReady([string]$url, [string[]]$expectedIps, [string]$scenario = '') {
  $curlArgs = @('-s','-L','-o','NUL','-w','%{http_code}|%{ssl_verify_result}|%{remote_ip}','--max-time','15')
  if ($scenario) { $curlArgs += @('-b',"cf_scenario=$scenario") }
  $curlArgs += $url
  $result = & curl.exe @curlArgs 2>$null
  if ($LASTEXITCODE -ne 0) { return $false }
  $parts = $result -split '\|'
  return $parts.Count -eq 3 -and $parts[0] -eq '200' -and $parts[1] -eq '0' `
    -and ($expectedIps -contains $parts[2])
}

function Assert-ComposeServices([string[]]$compose) {
  $lines = & docker @compose ps --format json
  Assert-Exit 'Estado de PostgreSQL, FastAPI y Next.js'
  $services = @($lines | ForEach-Object { $_ | ConvertFrom-Json })
  foreach ($name in @('db','api','horizon_db','horizon_api','web')) {
    $item = $services | Where-Object { $_.Service -eq $name } | Select-Object -First 1
    if (-not $item -or $item.State -ne 'running') { throw "El servicio $name no está en ejecución." }
    if ($name -in @('db','horizon_db') -and $item.Health -ne 'healthy') { throw "PostgreSQL $name no está saludable." }
    if ($name -eq 'web') {
      $localPort = @($item.Publishers | Where-Object {
        $_.URL -eq '127.0.0.1' -and $_.PublishedPort -eq 3001 -and $_.TargetPort -eq 3000
      })
      if ($localPort.Count -ne 1) { throw 'Next.js no está limitado a 127.0.0.1:3001.' }
    }
  }
}

function Test-DockerEngine {
  try {
    & docker info --format '{{.ServerVersion}}' 2>$null | Out-Null
    return $LASTEXITCODE -eq 0
  } catch { return $false }
}

function Start-DockerEngine {
  if (Test-DockerEngine) { return }
  $desktop = Join-Path $env:LOCALAPPDATA 'Programs/DockerDesktop/Docker Desktop.exe'
  if (-not (Test-Path -LiteralPath $desktop)) {
    $desktop = 'C:\Program Files\Docker\Docker\Docker Desktop.exe'
  }
  if (-not (Test-Path -LiteralPath $desktop)) { throw 'No se encontró Docker Desktop.' }
  Start-Process -FilePath $desktop -WindowStyle Hidden | Out-Null
  for ($i = 0; $i -lt 90; $i++) {
    Start-Sleep -Seconds 2
    if (Test-DockerEngine) { return }
  }
  throw 'Docker Desktop no inició en tres minutos.'
}

function New-LocalTicket([string]$secret) {
  $issued = [DateTimeOffset]::UtcNow.ToUnixTimeSeconds()
  $bytes = New-Object byte[] 24
  $rng = [Security.Cryptography.RandomNumberGenerator]::Create()
  try { $rng.GetBytes($bytes) } finally { $rng.Dispose() }
  $nonce = ([BitConverter]::ToString($bytes)).Replace('-','').ToLowerInvariant()
  $message = "local-start.$issued.$nonce"
  $hmac = New-Object Security.Cryptography.HMACSHA256 -ArgumentList (,[Text.Encoding]::UTF8.GetBytes($secret))
  try { $digest = $hmac.ComputeHash([Text.Encoding]::UTF8.GetBytes($message)) }
  finally { $hmac.Dispose() }
  $signature = ([BitConverter]::ToString($digest)).Replace('-','').ToLowerInvariant()
  return "$issued.$nonce.$signature"
}

function Test-PrivateGate {
  $health = & curl.exe -s --max-time 5 "$gateUrl/_gateway-health" 2>$null
  return $LASTEXITCODE -eq 0 -and $health -eq 'tailscale-ready' `
    -and (Status "$gateUrl/") -eq '403' `
    -and (Status "$gateUrl/api/v1/products") -eq '403'
}

function Start-PrivateGate {
  if (Test-PrivateGate) { return }
  $old = @(Get-CimInstance Win32_Process -Filter "name='node.exe'" -ErrorAction SilentlyContinue |
    Where-Object { $_.CommandLine -match 'demo[/\\](original-gate|tailscale-gate)\.mjs' })
  foreach ($process in $old) { Stop-Process -Id $process.ProcessId -Force -ErrorAction SilentlyContinue }
  New-Item -ItemType Directory -Path $runtime -Force | Out-Null
  $stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
  $node = (Get-Command node -ErrorAction Stop).Source
  Start-Process -FilePath $node -ArgumentList @('demo/tailscale-gate.mjs') -WorkingDirectory $root `
    -WindowStyle Hidden -RedirectStandardOutput (Join-Path $runtime "original-gate-$stamp.out.log") `
    -RedirectStandardError (Join-Path $runtime "original-gate-$stamp.err.log") | Out-Null
  for ($i = 0; $i -lt 15; $i++) {
    Start-Sleep -Seconds 1
    if (Test-PrivateGate) { return }
  }
  throw 'La puerta privada de Tailscale no conecta con la web original.'
}

function Get-ServeProxy($config, [string]$serveHost) {
  if (-not $config -or -not $config.Web) { return '' }
  $webEntry = $config.Web.PSObject.Properties[$serveHost]
  if (-not $webEntry -or -not $webEntry.Value.Handlers) { return '' }
  $handler = $webEntry.Value.Handlers.PSObject.Properties['/']
  if (-not $handler) { return '' }
  return [string]$handler.Value.Proxy
}

function Test-ServeHttps443($config) {
  if (-not $config -or -not $config.TCP) { return $false }
  $listener = $config.TCP.PSObject.Properties['443']
  return $null -ne $listener -and $listener.Value.HTTPS -eq $true
}

function Start-PrivateHttps {
  $tailscale = Get-Command tailscale.exe -ErrorAction SilentlyContinue
  if (-not $tailscale) {
    $path = 'C:\Program Files\Tailscale\tailscale.exe'
    if (Test-Path -LiteralPath $path) { $tailscale = @{ Source = $path } }
  }
  if (-not $tailscale) { throw 'Tailscale no está instalado.' }
  $service = Get-Service -Name Tailscale -ErrorAction Stop
  if ($service.StartType -ne 'Automatic') {
    Set-Service -Name Tailscale -StartupType Automatic
  }
  if ($service.Status -ne 'Running') { Start-Service -Name Tailscale }
  $state = $null
  for ($i = 0; $i -lt 45; $i++) {
    try {
      $raw = & $tailscale.Source status --json 2>$null
      if ($LASTEXITCODE -eq 0 -and $raw) {
        $state = $raw | ConvertFrom-Json
        if ($state.BackendState -eq 'Running') { break }
        if ($state.BackendState -eq 'NeedsLogin') { throw 'Tailscale requiere iniciar sesión de nuevo.' }
      }
    } catch {
      if ($_.Exception.Message -match 'requiere iniciar sesión') { throw }
    }
    Start-Sleep -Seconds 2
  }
  if (-not $state -or $state.BackendState -ne 'Running') { throw 'Tailscale no se conectó después de iniciar el servicio.' }
  $unattended = & $tailscale.Source get unattended 2>$null
  Assert-Exit 'Modo persistente de Tailscale'
  if ($unattended.Trim() -ne 'true') {
    & $tailscale.Source set --unattended=true
    Assert-Exit 'Activación persistente de Tailscale'
  }
  $hostName = [string]$state.Self.DNSName
  $hostName = $hostName.TrimEnd('.').ToLowerInvariant()
  if ($hostName -notmatch '^[a-z0-9-]+(\.[a-z0-9-]+)+\.ts\.net$') {
    throw 'Tailscale no entregó un nombre HTTPS válido.'
  }
  if ($hostName -ne $expectedHostName) {
    throw "Tailscale cambió el nombre DNS esperado ($expectedHostName); revise la tailnet antes de cambiar la URL."
  }
  New-Item -ItemType Directory -Path $runtime -Force | Out-Null
  Set-Content -LiteralPath (Join-Path $runtime 'original-tailnet-host.txt') -Value $hostName -Encoding ASCII
  Start-PrivateGate
  $serve = & $tailscale.Source serve status --json 2>$null | ConvertFrom-Json
  Assert-Exit 'Estado de Tailscale Serve'
  if ($serve.AllowFunnel) {
    foreach ($entry in $serve.AllowFunnel.PSObject.Properties) {
      if ($entry.Value -eq $true) { throw 'Tailscale Funnel está activo; se rechazó el acceso público.' }
    }
  }
  $serveHost = "${hostName}:443"
  $currentProxy = Get-ServeProxy $serve $serveHost
  $currentHttps = Test-ServeHttps443 $serve
  if ($currentProxy -ne $gateUrl -or $currentHttps -ne $true) {
    & $tailscale.Source serve --bg --yes --https=443 $gateUrl
    Assert-Exit 'Tailscale Serve privado'
  }
  $verified = & $tailscale.Source serve status --json 2>$null | ConvertFrom-Json
  Assert-Exit 'Verificación de Tailscale Serve'
  if ($verified.AllowFunnel) {
    foreach ($entry in $verified.AllowFunnel.PSObject.Properties) {
      if ($entry.Value -eq $true) { throw 'Tailscale Funnel está activo; se rechazó el acceso público.' }
    }
  }
  $proxy = Get-ServeProxy $verified $serveHost
  $https = Test-ServeHttps443 $verified
  if ($proxy -ne $gateUrl -or $https -ne $true) { throw 'Tailscale Serve no apunta a la puerta privada de 3001.' }
  $httpsUrl = "https://$hostName"
  $remoteReady = $false
  for ($i = 0; $i -lt 8; $i++) {
    if ((PrivateHttpsReady "$httpsUrl/" $state.Self.TailscaleIPs) `
      -and (PrivateHttpsReady "$httpsUrl/api/v1/products" $state.Self.TailscaleIPs) `
      -and (PrivateHttpsReady "$httpsUrl/api/v1/products" $state.Self.TailscaleIPs 'horizonte')) {
      $remoteReady = $true
      break
    }
    Start-Sleep -Seconds 2
  }
  if (-not $remoteReady) { throw "La web o la API no respondieron por HTTPS privado en $httpsUrl." }
  Write-Host "iPhone (Tailscale privado): https://$hostName"
}

try {
  foreach ($path in @($envFile,$composeFile)) {
    if (-not (Test-Path -LiteralPath $path)) { throw "Falta $path" }
  }
  Set-Location $root
  Start-DockerEngine
  $volume = & docker volume inspect "${project}_original_data" --format '{{.Name}}' 2>$null
  Assert-Exit 'Volumen de la copia original'
  if ($volume.Trim() -ne "${project}_original_data") { throw 'El volumen original aislado no coincide.' }
  $horizonVolume = & docker volume inspect "${project}_horizon_data" --format '{{.Name}}' 2>$null
  Assert-Exit 'Volumen de Horizonte'
  if ($horizonVolume.Trim() -ne "${project}_horizon_data") { throw 'El volumen simulado aislado no coincide.' }
  $compose = @('compose','--env-file',$envFile,'-f',$composeFile)
  & docker @compose config --quiet
  Assert-Exit 'Configuración de la copia original'
  foreach ($image in @('comprefacil-original-api:local','comprefacil-original-web:local')) {
    try {
      & docker image inspect $image --format '{{.Id}}' 2>$null | Out-Null
      if ($LASTEXITCODE -ne 0) { $Rebuild = $true }
    } catch { $Rebuild = $true }
  }
  if ($Rebuild) {
    & docker @compose build api web
    Assert-Exit 'Construcción API y web'
  }
  & docker @compose up -d --no-build
  Assert-Exit 'Arranque de la copia original'
  Assert-ComposeServices $compose
  $ready = $false
  for ($i = 0; $i -lt 45; $i++) {
    if ((Status "$baseUrl/demo-access") -eq '200' -and (Status "$baseUrl/api/v1/products") -eq '401') { $ready = $true; break }
    Start-Sleep -Seconds 2
  }
  if (-not $ready) { throw 'localhost:3001 no respondió con la protección interna esperada.' }

  $secretLine = Get-Content -LiteralPath $envFile | Where-Object { $_ -match '^ORIGINAL_SESSION_SECRET=' } | Select-Object -First 1
  if (-not $secretLine) { throw 'Falta ORIGINAL_SESSION_SECRET.' }
  $secret = ($secretLine -split '=',2)[1].Trim().Trim('"',"'")
  if ($secret.Length -lt 32) { throw 'ORIGINAL_SESSION_SECRET debe tener al menos 32 caracteres.' }
  $ticket = New-LocalTicket $secret
  $launchUrl = "http://localhost:3001/api/local-session?ticket=$ticket"
  $cookieJar = Join-Path $env:TEMP ("comprefacil-local-" + [Guid]::NewGuid().ToString('N') + '.txt')
  try {
    $code = & curl.exe -s -o NUL -w '%{http_code}' --max-time 12 -c $cookieJar $launchUrl
    if ($LASTEXITCODE -ne 0 -or $code -ne '307') { throw 'No se pudo abrir la sesión local automática.' }
    for ($i = 0; $i -lt 30; $i++) {
      $pageStatus = Status 'http://localhost:3001/' $cookieJar
      $productsStatus = Status 'http://localhost:3001/api/v1/products' $cookieJar
      if ($pageStatus -eq '200' -and $productsStatus -eq '200') { break }
      Start-Sleep -Seconds 2
    }
    if ($pageStatus -ne '200' -or $productsStatus -ne '200') {
      throw "La sesión local no abrió la aplicación ($pageStatus) y los productos ($productsStatus)."
    }
    if ((Status 'http://localhost:3001/api/v1/reports/insight-center?date_from=2026-10-12&date_to=2026-12-10' $cookieJar) -ne '404') {
      throw 'El negocio original no está aislado de los informes simulados.'
    }
    $scenarioCode = & curl.exe -s -o NUL -w '%{http_code}' --max-time 12 -b $cookieJar -c $cookieJar `
      -H 'Origin: http://localhost:3001' -H 'Content-Type: application/json' `
      -d '{\"scenario\":\"horizonte\"}' 'http://localhost:3001/api/scenario'
    if ($LASTEXITCODE -ne 0 -or $scenarioCode -ne '200') { throw 'No se pudo seleccionar Horizonte en la misma aplicación.' }
    $horizonReady = $false
    for ($i = 0; $i -lt 30; $i++) {
      if ((Status 'http://localhost:3001/api/v1/products' $cookieJar) -eq '200' `
          -and (Status 'http://localhost:3001/api/v1/reports/insight-center?date_from=2026-10-12&date_to=2026-12-10' $cookieJar) -eq '200' `
          -and (Status 'http://localhost:3001/api/v1/reports/daily?limit=60' $cookieJar) -eq '200') {
        $horizonReady = $true
        break
      }
      Start-Sleep -Seconds 2
    }
    if (-not $horizonReady) {
      throw 'El escenario de demostración no respondió en la aplicación de 3001.'
    }
  } finally {
    Remove-Item -LiteralPath $cookieJar -ErrorAction SilentlyContinue
  }
  if (-not $NoBrowser) { Start-Process $launchUrl | Out-Null }
  Write-Host 'Merqia disponible: http://localhost:3001'
  if (-not $LocalOnly) {
    Start-PrivateHttps
  }
} catch {
  Write-Error "Copia original: $($_.Exception.Message)"
  exit 1
}
