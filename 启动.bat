@echo off
rem =====================================================================
rem JunkCleaner 启动脚本：只开界面，不自动扫描、不自动清理
rem
rem 它启动的是"本文件所在目录"里的 JunkCleaner.pyw，不是某个固定安装目录：
rem   从开发目录运行  -> 起开发副本（改完代码直接生效，开发/调试用）
rem   从安装目录运行  -> 起安装副本（%LOCALAPPDATA%\Programs\JunkCleaner）
rem 本文件由 scripts\sync-to-install.ps1 复制到安装目录，两边内容一致，
rem 各自启动自己身边的副本；开发目录这份不是"快捷方式指向安装版"。
rem 数据不在这里：journal.db、webui-error.log 在 %LOCALAPPDATA%\JunkCleaner\data。
rem =====================================================================
cd /d "%~dp0"
where pythonw >nul 2>nul
if %errorlevel%==0 (
    start "" pythonw "JunkCleaner.pyw"
) else (
    start "" python "JunkCleaner.pyw"
)
