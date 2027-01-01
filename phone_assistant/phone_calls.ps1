# Asks Windows itself about the linked phone's calls, so no pop-up is needed. Started by windows_calls.py.
# Reads one command per line (calls, accept <id>, end <id>) and answers each with one line of JSON.
# It is PowerShell because Windows PowerShell can use this part of Windows without installing anything.
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding $false
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$manager = [Windows.ApplicationModel.Calls.PhoneCallManager, Windows.ApplicationModel.Calls, ContentType = WindowsRuntime]
$storeType = [Windows.ApplicationModel.Calls.PhoneCallStore, Windows.ApplicationModel.Calls, ContentType = WindowsRuntime]
$lineType = [Windows.ApplicationModel.Calls.PhoneLine, Windows.ApplicationModel.Calls, ContentType = WindowsRuntime]
$asTask = [System.WindowsRuntimeSystemExtensions].GetMethods() |
    Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' } |
    Select-Object -First 1

function Wait-Operation($operation, $type) {
    $task = $asTask.MakeGenericMethod($type).Invoke($null, @($operation))
    if (-not $task.Wait(3000)) { throw 'Windows did not answer in time' }
    $task.Result
}

function Get-LinkedPhoneCall {
    # Looked up every time, because the line changes when the phone disconnects and comes back.
    $id = Wait-Operation $store.GetDefaultLineAsync() ([Guid])
    if ($id -eq [Guid]::Empty) { return }
    $line = Wait-Operation $lineType::FromIdAsync($id) $lineType
    if ($null -eq $line) { return }
    $result = $line.GetAllActivePhoneCalls()
    if ("$($result.OperationStatus)" -ne 'Succeeded') { throw "Windows could not list the calls: $($result.OperationStatus)" }
    foreach ($call in $result.AllActivePhoneCalls) { $call }
}

while ($null -ne ($command = [Console]::In.ReadLine())) {
    try {
        if ($null -eq $store) { $store = Wait-Operation $manager::RequestStoreAsync() $storeType }
        $verb, $wanted = $command.Trim() -split ' ', 2
        $calls = @(Get-LinkedPhoneCall)
        if ($verb -eq 'calls') {
            $list = @(foreach ($call in $calls) {
                $info = $call.GetPhoneCallInfo()
                @{ id = "$($call.CallId)"; status = "$($call.Status)"; name = "$($info.DisplayName)"; number = "$($info.PhoneNumber)" }
            })
            $answer = @{ calls = $list }
        } else {
            $call = $calls | Where-Object { "$($_.CallId)" -eq $wanted } | Select-Object -First 1
            if ($null -eq $call) { throw 'This call is gone' }
            $done = switch ($verb) { 'accept' { $call.AcceptIncoming() } 'end' { $call.End() } default { throw "Unknown command $verb" } }
            $answer = @{ result = "$done" }
        }
    } catch {
        $problem = $_.Exception
        while ($problem.InnerException) { $problem = $problem.InnerException }
        $answer = @{ error = $problem.Message }
    }
    [Console]::Out.WriteLine((ConvertTo-Json $answer -Compress -Depth 4))
    [Console]::Out.Flush()
}
