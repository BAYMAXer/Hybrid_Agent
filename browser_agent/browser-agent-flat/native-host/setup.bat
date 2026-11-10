@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo 正在自动配置项目日志组件...
python setup.py
if errorlevel 1 goto fail
echo.
echo 正在注册原生组件到 Chrome / Edge...
call register.bat
echo.
echo 配置完成！请【完全重启浏览器】后即可使用（Chrome 只在启动时读取注册表）。
goto end
:fail
echo.
echo 配置失败。请确认已安装 Python 且已加入 PATH。
:end
echo.
pause
