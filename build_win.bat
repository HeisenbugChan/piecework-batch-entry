@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

echo ==================================================
echo   计件批量录入助手 - Windows 绿色版打包脚本
echo ==================================================
echo 当前目录: %CD%
echo.

set "PY_CMD="
python --version >nul 2>nul
if not errorlevel 1 set "PY_CMD=python"
if defined PY_CMD goto py_found

py -3 --version >nul 2>nul
if not errorlevel 1 set "PY_CMD=py -3"
if defined PY_CMD goto py_found

goto no_python

:py_found
echo [1/4] 检测到可用 Python: %PY_CMD%
if exist ".venv-win\Scripts\python.exe" goto venv_ready

echo [1/4] 正在创建 Windows 虚拟环境 .venv-win ...
%PY_CMD% -m venv .venv-win
if errorlevel 1 goto fail_venv

:venv_ready
echo [2/4] 正在通过清华镜像源安装运行依赖与 PyInstaller...
".venv-win\Scripts\python.exe" -m pip install --upgrade pip -i https://pypi.tuna.tsinghua.edu.cn/simple
if errorlevel 1 goto fail_pip
".venv-win\Scripts\python.exe" -m pip install -r requirements.txt pyinstaller -i https://pypi.tuna.tsinghua.edu.cn/simple
if errorlevel 1 goto fail_pip

echo [3/4] 清理旧打包产物并执行 PyInstaller (--onedir --noconsole 无黑窗)...
if exist "build" rmdir /s /q "build"
if exist "dist\计件批量录入助手" rmdir /s /q "dist\计件批量录入助手"
".venv-win\Scripts\python.exe" -m PyInstaller --clean --noconfirm build_win.spec
if errorlevel 1 goto fail_build

if exist "使用手册.txt" copy /Y "使用手册.txt" "dist\计件批量录入助手\使用手册.txt" >nul

echo.
echo [4/4] 打包完成！
echo 绿色免安装目录位于: %CD%\dist\计件批量录入助手\
echo 目录内已附带「计件批量录入助手.exe」与「使用手册.txt」。
echo 双击「计件批量录入助手.exe」将在后台无黑窗静默启动并自动打开浏览器；
echo 后台标准输出日志位于 state\app.log，使用完毕请点击网页右上角「退出助手」安全关闭。
pause
exit /b 0

:no_python
echo.
echo [错误] 未检测到可用的 Windows Python 环境！
echo 请先安装 Python 3.11 或以上版本，并在安装界面务必勾选 "Add python.exe to PATH"。
pause
exit /b 1

:fail_venv
echo.
echo [错误] 创建 Windows 虚拟环境 .venv-win 失败，请确认已安装完整版 Python 3.11+。
pause
exit /b 1

:fail_pip
echo.
echo [错误] 安装运行依赖或 PyInstaller 失败，请检查网络连接是否畅通。
pause
exit /b 1

:fail_build
echo.
echo [错误] PyInstaller 打包过程出错，请查看上方错误信息。
pause
exit /b 1
