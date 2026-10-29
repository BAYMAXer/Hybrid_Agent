@echo off
set MANIFEST=%~dp0com.yaero.project_logs.json
reg add "HKCU\Software\Google\Chrome\NativeMessagingHosts\com.yaero.project_logs" /ve /t REG_SZ /d "%MANIFEST%" /f
reg add "HKCU\Software\Microsoft\Edge\NativeMessagingHosts\com.yaero.project_logs" /ve /t REG_SZ /d "%MANIFEST%" /f
echo Registered com.yaero.project_logs for Chrome and Edge.