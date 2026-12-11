# Two fixes to the official GoodbyeDPI 0.2.3rc3 x86_64 engine (each verified by its surrounding
# bytes, so nothing else is ever patched). engine/build.sh makes the same changes in the source.
#
# 1. Recognize every TLS ClientHello record version (16 03 00..03), not only 3.1 and 3.3.
#    Older game clients (EA's Blaze games, e.g. A Way Out) label records 3.0 or 3.2; the engine
#    skipped them, so the network saw the server name and cut them.
#    memcmp(packet, "\x16\x03\x01", 3) -> length 2.
#
# 2. Plain HTTP on extra ports. The HTTPS branch takes every packet on a port other than 80 and,
#    when it is not a ClientHello, does nothing, so the HTTP branch (-w) never ran there. EA's ping
#    check (port 3658) is plain HTTP and gets a "Web Page Blocked" page. Now a non-ClientHello
#    packet falls through to the HTTP branch, exactly as on port 80.
#    jne <end> after the ClientHello check -> jne <start of HTTP branch>.
param([Parameter(Mandatory = $true)][string]$Exe)
$ErrorActionPreference = 'Stop'
$b = [IO.File]::ReadAllBytes($Exe)

function Set-Patch([int]$off, [byte[]]$orig, [byte[]]$new, [string]$what) {
    $cur = [byte[]]$script:b[$off..($off + $orig.Length - 1)]
    if (-not (Compare-Object $cur $new -SyncWindow 0)) { Write-Host "engine: $what already patched"; return }
    if (Compare-Object $cur $orig -SyncWindow 0) { throw "engine binary is not the expected GoodbyeDPI 0.2.3rc3 build ($what); not patching" }
    for ($i = 0; $i -lt $new.Length; $i++) { $script:b[$off + $i] = $new[$i] }
    Write-Host "engine: patched $what"
}

# mov r8d,3 ; lea rdx,[rip+0x5b86] ("\x16\x03\x01") ; mov rcx,r11
Set-Patch 0xd7eb ([byte[]](0x41,0xb8,0x03,0x00,0x00,0x00,0x48,0x8d,0x15,0x86,0x5b,0x00,0x00,0x4c,0x89,0xd9)) `
                 ([byte[]](0x41,0xb8,0x02,0x00,0x00,0x00,0x48,0x8d,0x15,0x86,0x5b,0x00,0x00,0x4c,0x89,0xd9)) "all TLS record versions"
# test eax,eax ; jne 0xde38 (end)  ->  jne 0xdc1f (HTTP branch: outbound, len > 16, -w / port 80, Host header)
Set-Patch 0xd831 ([byte[]](0x85,0xc0,0x0f,0x85,0xff,0xf9,0xff,0xff)) `
                 ([byte[]](0x85,0xc0,0x0f,0x85,0xe6,0xf7,0xff,0xff)) "plain HTTP on extra ports"
[IO.File]::WriteAllBytes($Exe, $b)
