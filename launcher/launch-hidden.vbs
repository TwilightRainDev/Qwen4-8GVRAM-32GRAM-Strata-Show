' Starts the Strata server and the chat archive with no window at all.
' Called by start-strata.bat; returns at once, the two cmd processes keep running hidden.
Option Explicit
Dim sh, here
Set sh = CreateObject("WScript.Shell")
here = Left(WScript.ScriptFullName, InStrRev(WScript.ScriptFullName, "\"))
sh.Run "cmd /c """ & here & "hidden-server.bat""", 0, False
sh.Run "cmd /c """ & here & "hidden-archive.bat""", 0, False
