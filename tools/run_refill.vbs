' waimao weekly list refill - launched by scheduled task Waimao_RefillWeekly (Monday 09:00)
' Collects new dealers from vendor locator pages, re-probes held addresses, writes logs\refill_YYYYMMDD_HHMM.log
Option Explicit

Dim sh, fso, py, root, logDir, logFile, cmd, d, stamp

Set sh = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")

root = "D:\@kaifa\waimao"
py = "C:\Users\Administrator\AppData\Local\Programs\Python\Python311\python.exe"
logDir = root & "\logs"

If Not fso.FolderExists(logDir) Then fso.CreateFolder logDir

d = Year(Now) & Right("0" & Month(Now), 2) & Right("0" & Day(Now), 2)
stamp = d & "_" & Right("0" & Hour(Now), 2) & Right("0" & Minute(Now), 2)
logFile = logDir & "\refill_" & stamp & ".log"

If Not fso.FileExists(py) Then
  Dim f
  Set f = fso.CreateTextFile(logFile, True)
  f.WriteLine "python not found: " & py
  f.Close
  WScript.Quit 1
End If

cmd = "cmd /c set PYTHONIOENCODING=utf-8&&cd /d """ & root & """ && """ & py & """ workers\refill.py >> """ & logFile & """ 2>&1"

sh.Run cmd, 0, False