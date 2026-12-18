<#
.SYNOPSIS
  Builds (or refreshes) the Corvane Procurement SharePoint site for one environment from the
  generator's output: site, libraries, cost-center folders, permission groups, folder grants,
  document upload and, optionally, the agent's Sites.Selected grant. Safe to re-run.

.DESCRIPTION
  Run by Joel, signed in as himself, through the "p2p-setup" app registration (delegated, no
  secret). See README.md "SharePoint setup" for the one-time app registration.
  Each environment gets its own site so each agent identity can be granted only its own site:
    dev  -> https://<tenant>.sharepoint.com/sites/corvane-procurement-dev
    prod -> https://<tenant>.sharepoint.com/sites/corvane-procurement
  Requires PowerShell 7.4+ and PnP.PowerShell 3.x:  Install-Module PnP.PowerShell -Scope CurrentUser

.EXAMPLE
  ./setup-sharepoint.ps1 -Environment dev -Tenant contoso -ClientId <p2p-setup app id> -WhatIf
  ./setup-sharepoint.ps1 -Environment dev -Tenant contoso -ClientId <p2p-setup app id>
  ./setup-sharepoint.ps1 -Environment dev -Tenant contoso -ClientId <id> -AgentAppId <agent app id> -SkipUpload
#>
[CmdletBinding(SupportsShouldProcess)]
param(
    [Parameter(Mandatory)][ValidateSet('dev', 'prod')][string]$Environment,
    [Parameter(Mandatory)][string]$Tenant,          # the part before .sharepoint.com
    [Parameter(Mandatory)][string]$ClientId,        # p2p-setup app registration (application) id
    [string]$OutDir = (Join-Path $PSScriptRoot 'out'),
    [string]$AgentAppId,                            # optional: grant this agent identity Read on this site only
    [string]$AgentName = "p2p agent ($Environment)",
    [switch]$SkipUpload                             # create structure and permissions only
)
$ErrorActionPreference = 'Stop'

$suffix   = if ($Environment -eq 'prod') { '' } else { "-$Environment" }
$title    = if ($Environment -eq 'prod') { 'Corvane Procurement' } else { "Corvane Procurement ($($Environment.ToUpper()))" }
$siteUrl  = "https://$Tenant.sharepoint.com/sites/corvane-procurement$suffix"
$adminUrl = "https://$Tenant-admin.sharepoint.com"
$spRoot   = Join-Path $OutDir 'sharepoint'
$keyPath  = Join-Path $OutDir 'answer-key.json'
foreach ($p in @($spRoot, $keyPath, (Join-Path $spRoot 'permissions.csv'))) {
    if (-not (Test-Path $p)) { throw "Missing $p. Run generate.py with --domain <your tenant domain> first." }
}
$key      = Get-Content $keyPath -Raw | ConvertFrom-Json
$personas = @($key.personas)
$grants   = Import-Csv (Join-Path $spRoot 'permissions.csv')
$libraries = 'Policies', 'Contracts', 'Invoices'
$financeGroup = 'P2P Finance'
$membersGroup = 'P2P Members'

Write-Host "Environment $Environment -> $siteUrl" -ForegroundColor Cyan
Write-Host ("Personas: " + (($personas | ForEach-Object { $_.Upn }) -join ', '))

# 1. Site (communication site: no Microsoft 365 group, so access is exactly what this script grants)
Write-Host '[1/6] Site (a new site can take a few minutes to finish provisioning)...'
Connect-PnPOnline -Url $adminUrl -Interactive -ClientId $ClientId
$site = Get-PnPTenantSite -Identity $siteUrl -ErrorAction SilentlyContinue
if (-not $site) {
    if ($PSCmdlet.ShouldProcess($siteUrl, 'Create communication site')) {
        New-PnPSite -Type CommunicationSite -Title $title -Url $siteUrl -Description 'Fictional procure-to-pay demo content for AI agents. Not real data.' -Wait | Out-Null
    }
} else { Write-Host "Site exists: $siteUrl" }
if ($WhatIfPreference -and -not $site) { Write-Host 'WhatIf: stopping here because the site does not exist yet.'; return }
Connect-PnPOnline -Url $siteUrl -Interactive -ClientId $ClientId

# 2. Groups: Finance reads everything, every demo persona reads policies
Write-Host '[2/6] Groups and members...'
foreach ($g in @($financeGroup, $membersGroup)) {
    if (-not (Get-PnPGroup -Identity $g -ErrorAction SilentlyContinue)) {
        if ($PSCmdlet.ShouldProcess($g, 'Create SharePoint group')) { New-PnPGroup -Title $g | Out-Null }
    }
}
foreach ($p in $personas) {
    if ($PSCmdlet.ShouldProcess($p.Upn, "Add to $membersGroup")) { Add-PnPGroupMember -Group $membersGroup -LoginName $p.Upn }
    if ($p.Scope.Count -eq 28 -and $PSCmdlet.ShouldProcess($p.Upn, "Add to $financeGroup")) { Add-PnPGroupMember -Group $financeGroup -LoginName $p.Upn }
}

# 3. Libraries with unique permissions: site owners keep control, everyone else only what is granted here
Write-Host '[3/6] Libraries and permission inheritance...'
$owners = Get-PnPGroup -AssociatedOwnerGroup
foreach ($lib in $libraries) {
    if (-not (Get-PnPList -Identity $lib -ErrorAction SilentlyContinue)) {
        if ($PSCmdlet.ShouldProcess($lib, 'Create document library')) { New-PnPList -Title $lib -Template DocumentLibrary -OnQuickLaunch | Out-Null }
    }
    $unique = (Get-PnPList -Identity $lib -Includes HasUniqueRoleAssignments -ErrorAction SilentlyContinue).HasUniqueRoleAssignments
    if (-not $unique -and $PSCmdlet.ShouldProcess($lib, 'Break inheritance (first run only); owners Full Control')) {
        Set-PnPList -Identity $lib -BreakRoleInheritance | Out-Null   # starts empty: no Members/Visitors carry-over
        Set-PnPListPermission -Identity $lib -Group $owners.Title -AddRole 'Full Control'
    }
}

# 4. Grants from permissions.csv (library roots to groups, cost-center folders to named managers)
Write-Host "[4/6] Folders and $($grants.Count) permission grants..."
foreach ($row in $grants) {
    $parts = $row.Path -split '/'
    $lib = $parts[0]
    $principals = $row.GrantTo -split ';\s*'
    if ($parts.Count -eq 1) {
        $group = if ($row.GrantTo -like '*Finance*') { $financeGroup } else { $membersGroup }
        if ($PSCmdlet.ShouldProcess($lib, "Grant $group Read")) { Set-PnPListPermission -Identity $lib -Group $group -AddRole 'Read' }
        continue
    }
    if ($PSCmdlet.ShouldProcess($row.Path, 'Ensure folder')) { Resolve-PnPFolder -SiteRelativePath $row.Path | Out-Null }
    foreach ($upn in $principals) {
        # The folder keeps the library's grants (owners, Finance) and adds this manager.
        if ($PSCmdlet.ShouldProcess($row.Path, "Grant $upn Read")) {
            Set-PnPFolderPermission -List $lib -Identity $row.Path -User $upn -AddRole 'Read'
        }
    }
}

# 5. Upload documents, mirroring the generator's folders (re-uploads overwrite the same file)
if (-not $SkipUpload) {
    $files = Get-ChildItem -Path $spRoot -Recurse -File | Where-Object { $_.Name -ne 'permissions.csv' }
    Write-Host "[5/6] Uploading $($files.Count) documents..."
    $i = 0
    foreach ($f in $files) {
        $i++
        $rel = [IO.Path]::GetRelativePath($spRoot, $f.DirectoryName) -replace '\\', '/'
        if ($PSCmdlet.ShouldProcess("$rel/$($f.Name)", 'Upload')) {
            Resolve-PnPFolder -SiteRelativePath $rel | Out-Null
            Add-PnPFile -Path $f.FullName -Folder $rel | Out-Null
        }
        if ($i % 50 -eq 0) { Write-Host "  uploaded $i of $($files.Count)" }
    }
    Write-Host "Uploaded $($files.Count) files."
}

# 6. Agent access: Sites.Selected grant for this site only. The Procurement Assistant uses DELEGATED Sites.Selected (on behalf
#    of the signed-in user), so it reaches only this site AND only what that user may open. Nothing broader.
if ($AgentAppId) {
    Write-Host '[6/6] Agent site grant...'
    $existing = Get-PnPEntraIDAppSitePermission -Site $siteUrl -AppIdentity $AgentAppId -ErrorAction SilentlyContinue
    if (-not $existing -and $PSCmdlet.ShouldProcess($siteUrl, "Grant $AgentName ($AgentAppId) Read")) {
        Grant-PnPEntraIDAppSitePermission -AppId $AgentAppId -DisplayName $AgentName -Site $siteUrl -Permissions Read | Out-Null
    }
}

Write-Host "Done: $siteUrl" -ForegroundColor Green
Write-Host 'Turn sign-in off again for p2p-setup: Entra admin center > Enterprise applications > p2p-setup > Properties > Enabled for users to sign in = No.'
