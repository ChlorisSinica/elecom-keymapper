"""Create "EX-G Launcher" shortcuts on the Desktop and in the Start menu.

    py create_shortcuts.py            # create or update (run again after moving this folder)
    py create_shortcuts.py --remove   # delete both shortcuts

The shortcuts start mapper_web.py through the Python launcher (pyw.exe), so they
keep working after a Python upgrade, and do not depend on the PowerShell
execution policy. No console window is shown.
"""
import argparse
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
NAME = 'EX-G Launcher.lnk'
SCRIPT = r'''
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$shell = New-Object -ComObject WScript.Shell
foreach ($folder in @([Environment]::GetFolderPath('Desktop'), [Environment]::GetFolderPath('Programs'))) {
    $path = Join-Path $folder $env:EXG_NAME
    if ($env:EXG_REMOVE -eq '1') {
        if (Test-Path -LiteralPath $path) { Remove-Item -LiteralPath $path; 'removed ' + $path }
        continue
    }
    $link = $shell.CreateShortcut($path)
    $link.TargetPath = $env:EXG_TARGET
    $link.Arguments = $env:EXG_ARGUMENTS
    $link.WorkingDirectory = $env:EXG_ROOT
    $link.IconLocation = $env:EXG_ICON + ',0'
    $link.Description = $env:EXG_DESCRIPTION
    $link.Save()
    'created ' + $path
}
'''


def windowless_python():
    """pyw.exe follows the newest installed Python; fall back to this interpreter."""
    launcher = Path(os.environ.get('SystemRoot', r'C:\Windows'))/'pyw.exe'
    if launcher.is_file():
        return launcher
    pythonw = Path(sys.executable).with_name('pythonw.exe')
    return pythonw if pythonw.is_file() else Path(sys.executable)


def main():
    parser = argparse.ArgumentParser(description='EX-G Launcher のショートカットを作成・削除します。')
    parser.add_argument('--remove', action='store_true', help='デスクトップとスタートメニューのショートカットを削除')
    args = parser.parse_args()
    env = dict(os.environ, EXG_NAME=NAME, EXG_REMOVE='1' if args.remove else '0',
               EXG_TARGET=str(windowless_python()), EXG_ARGUMENTS=f'"{ROOT/"mapper_web.py"}"',
               EXG_ROOT=str(ROOT), EXG_ICON=str(ROOT/'web'/'launcher.ico'),
               EXG_DESCRIPTION='ELECOM EX-G PRO のボタン割り当て（ブラウザで開きます）')
    powershell = Path(os.environ.get('SystemRoot', r'C:\Windows'))/'System32/WindowsPowerShell/v1.0/powershell.exe'
    # -Command text is not subject to the execution policy, unlike a .ps1 file.
    result = subprocess.run([str(powershell), '-NoProfile', '-NonInteractive', '-Command', SCRIPT],
                            env=env, capture_output=True)
    print(result.stdout.decode('utf-8', errors='replace').strip() or '変更はありません。')
    if result.returncode:
        sys.exit(result.stderr.decode('oem', errors='replace').strip())
    if not args.remove:
        print('スタートメニューで「EX-G」と入力して起動できます。タスクバーへのピン留めはショートカットの右クリックから行えます。')


if __name__ == '__main__':
    main()
