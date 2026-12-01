Option Explicit

Dim WshShell, fso, baseDir, launcherPath, logPath, pythonCmd, hasDeps, checkDepsCode, cmd

Set WshShell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")

' Fijar siempre la carpeta donde esta ubicado este script (funciona desde accesos directos o inicio de Windows)
baseDir = fso.GetParentFolderName(WScript.ScriptFullName)
WshShell.CurrentDirectory = baseDir

launcherPath = fso.BuildPath(baseDir, "launcher.py")
If Not fso.FileExists(launcherPath) Then
    MsgBox "No se encontro 'launcher.py' en la carpeta:" & vbCrLf & baseDir & vbCrLf & vbCrLf & _
           "Si queres abrirlo desde el Escritorio, crea un ACCESO DIRECTO a iniciar_oculto.vbs en lugar de copiar el archivo.", _
           vbCritical, "GestorArchivo - Error de inicio"
    WScript.Quit 1
End If

checkDepsCode = "import importlib.util, sys; sys.exit(0 if importlib.util.find_spec('uvicorn') and importlib.util.find_spec('streamlit') else 1)"

Function TestCommand(cmdLine)
    On Error Resume Next
    Dim rc
    rc = WshShell.Run("cmd /c " & cmdLine & " >nul 2>&1", 0, True)
    If Err.Number <> 0 Then
        Err.Clear
        TestCommand = False
    Else
        TestCommand = (rc = 0)
    End If
    On Error GoTo 0
End Function

pythonCmd = ""
hasDeps = False

' 1. Priorizar el interprete (py o python) que ya tenga las dependencias instaladas
If TestCommand("py -c " & Chr(34) & checkDepsCode & Chr(34)) Then
    pythonCmd = "py"
    hasDeps = True
ElseIf TestCommand("python -c " & Chr(34) & checkDepsCode & Chr(34)) Then
    pythonCmd = "python"
    hasDeps = True
' 2. Si faltan dependencias, detectar cual interprete funciona en esta PC
ElseIf TestCommand("py -c " & Chr(34) & "import sys" & Chr(34)) Then
    pythonCmd = "py"
    hasDeps = False
ElseIf TestCommand("python -c " & Chr(34) & "import sys" & Chr(34)) Then
    pythonCmd = "python"
    hasDeps = False
End If

If pythonCmd = "" Then
    MsgBox "No se encontro Python instalado en esta PC (ni 'py' ni 'python')." & vbCrLf & vbCrLf & _
           "Instala Python o verifica la instalacion y volve a intentar.", _
           vbCritical, "GestorArchivo - Python no encontrado"
    WScript.Quit 1
End If

If Not hasDeps Then
    ' Faltan paquetes para este usuario: abrir iniciar.cmd visible para instalarlos automaticamente
    WshShell.Run Chr(34) & fso.BuildPath(baseDir, "iniciar.cmd") & Chr(34), 1, False
Else
    ' Iniciar completamente oculto guardando log en launcher.log
    logPath = fso.BuildPath(baseDir, "launcher.log")
    cmd = "cmd /c set " & Chr(34) & "PYTHONIOENCODING=utf-8" & Chr(34) & _
          " && set " & Chr(34) & "PYTHONUTF8=1" & Chr(34) & _
          " && " & pythonCmd & " -u " & Chr(34) & launcherPath & Chr(34) & _
          " > " & Chr(34) & logPath & Chr(34) & " 2>&1"
    WshShell.Run cmd, 0, False
End If

Set fso = Nothing
Set WshShell = Nothing
