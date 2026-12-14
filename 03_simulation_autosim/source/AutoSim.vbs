' AutoSim silent launcher (no console window).
' Prefers the bundled pythonw.exe, then falls back to pythonw on PATH.
Option Explicit

Dim fso, sh, root, pyw, target
Set fso = CreateObject("Scripting.FileSystemObject")
Set sh = CreateObject("WScript.Shell")

root = fso.GetParentFolderName(WScript.ScriptFullName)
pyw = sh.ExpandEnvironmentStrings("%USERPROFILE%") & _
      "\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\pythonw.exe"
If Not fso.FileExists(pyw) Then
    pyw = "pythonw.exe"
End If

target = """" & root & "\AutoSim.pyw"""
On Error Resume Next
sh.Run """" & pyw & """ " & target, 0, False
If Err.Number <> 0 Then
    MsgBox "AutoSim failed to start: " & Err.Description & vbCrLf & vbCrLf & _
           "Install Python 3.10+ or run AutoSim.pyw with Python.", 16, "AutoSim"
End If
