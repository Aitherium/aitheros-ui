@echo off
rem Start the Desk desktop avatar, fully detached from this console.
rem Double-click this file, or run `desk-start` from apps\desk. `desk-start --fleet` opens the Fleet window.
cd /d "%~dp0"
start "Desk" /min cmd /c "npx.cmd electron . %*"
echo Desk starting - avatar appears bottom-right. Right-click the avatar or the floating beads for controls.
