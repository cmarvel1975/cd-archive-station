' CD Archive Station launcher: starts the window with pythonw (no console flash).
' First start (or Python missing): runs setup.ps1 in a window first.
Set fso = CreateObject("Scripting.FileSystemObject")
Set sh = CreateObject("WScript.Shell")
d = fso.GetParentFolderName(WScript.ScriptFullName)
cfgPath = d & "\config.json"

Function FindPythonw()
    FindPythonw = ""
    If Not fso.FileExists(cfgPath) Then Exit Function
    s = fso.OpenTextFile(cfgPath, 1).ReadAll
    Set re = New RegExp
    re.Pattern = """python""\s*:\s*""([^""]+)"""
    Set m = re.Execute(s)
    If m.Count = 0 Then Exit Function
    py = Replace(m(0).SubMatches(0), "\\", "\")
    If Not fso.FileExists(py) Then Exit Function
    pyw = fso.BuildPath(fso.GetParentFolderName(py), "pythonw.exe")
    If fso.FileExists(pyw) Then FindPythonw = pyw Else FindPythonw = py
End Function

pyw = FindPythonw()
If pyw = "" Then
    ps = sh.ExpandEnvironmentStrings("%SystemRoot%") & "\System32\WindowsPowerShell\v1.0\powershell.exe"
    rc = sh.Run("""" & ps & """ -NoProfile -ExecutionPolicy Bypass -Command ""& '" & d & "\setup.ps1' -InstallDir '" & d & "'; if ($LASTEXITCODE) { Read-Host 'Setup had problems (see setup.log). Press Enter to close' }""", 1, True)
    pyw = FindPythonw()
    If pyw = "" Then
        MsgBox "Setup could not finish. See " & d & "\setup.log", 48, "CD Archive Station"
        WScript.Quit 1
    End If
End If
sh.Run """" & pyw & """ """ & d & "\station_ui.py""", 0, False
