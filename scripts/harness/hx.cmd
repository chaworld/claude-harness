@echo off
rem hx launcher. ASCII only: cmd.exe reads .cmd files in the console code page (cp950), UTF-8 comments break it.
rem -S skips site import (~25ms on this host); -X utf8 avoids cp950 mojibake.
"C:\Users\USER\AppData\Local\Programs\Python\Python312\python.exe" -S -X utf8 "%~dp0hx.py" %*
