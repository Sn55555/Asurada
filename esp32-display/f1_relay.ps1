param(
    [Parameter(Mandatory=$true)][string]$ListenIP,
    [Parameter(Mandatory=$true)][string]$Token,
    [int]$TcpPort = 20779,
    [int]$UdpPort = 20778
)

$ErrorActionPreference = 'Stop'
if ($Token -cnotmatch '\A[0-9a-f]{32}\z') { throw 'Expected a 32-character relay token.' }
$udpAddress = [Net.IPEndPoint]::new([Net.IPAddress]::Loopback, $UdpPort)
$udp = [Net.Sockets.UdpClient]::new($udpAddress)
$listener = [Net.Sockets.TcpListener]::new([Net.IPAddress]::Parse($ListenIP), $TcpPort)
$hello = [Text.Encoding]::ASCII.GetBytes('ASU1')
$heartbeat = [byte[]]::new(2)
$frame = [byte[]]::new(4098)
$sender = [Net.IPEndPoint]::new([Net.IPAddress]::Any, 0)

try {
    $listener.Start(1)
    Write-Host "Waiting for Mac on TCP ${ListenIP}:${TcpPort}"
    while ($true) {
        $client = $listener.AcceptTcpClient()
        try {
            $client.NoDelay = $true
            $stream = $client.GetStream()
            $stream.ReadTimeout = 3000
            $stream.WriteTimeout = 1500
            $reader = [IO.BinaryReader]::new($stream)
            $received = [Text.Encoding]::ASCII.GetString($reader.ReadBytes($Token.Length))
            if ($received -cne $Token) { continue }
            for ($i = 0; $i -lt 256 -and $udp.Available -gt 0; $i++) {
                $null = $udp.Receive([ref]$sender)
            }
            $stream.Write($hello, 0, $hello.Length)
            Write-Host "Mac connected. Listening for F1 at 127.0.0.1:${UdpPort}"
            $clock = [Diagnostics.Stopwatch]::StartNew()
            $count = 0
            while ($true) {
                if ($udp.Client.Poll(250000, [Net.Sockets.SelectMode]::SelectRead)) {
                    $packet = $udp.Receive([ref]$sender)
                    if ($packet.Length -lt 29 -or $packet.Length -gt 4096) { continue }
                    $frame[0] = [byte]($packet.Length -shr 8)
                    $frame[1] = [byte]($packet.Length -band 255)
                    [Buffer]::BlockCopy($packet, 0, $frame, 2, $packet.Length)
                    $stream.Write($frame, 0, $packet.Length + 2)
                    $clock.Restart()
                    $count++
                    if ($count -eq 1) { Write-Host 'First F1 packet forwarded.' }
                } elseif ($clock.ElapsedMilliseconds -ge 1000) {
                    $stream.Write($heartbeat, 0, 2)
                    $clock.Restart()
                }
            }
        } catch {
            Write-Host "Mac disconnected. Waiting for reconnect. $($_.Exception.Message)"
        } finally {
            $client.Dispose()
        }
    }
} finally {
    $listener.Stop()
    $udp.Dispose()
}
