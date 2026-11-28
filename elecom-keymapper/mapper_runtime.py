"""Application lifecycle for an explicitly requested profile transaction."""
import os
from pathlib import Path
import subprocess
import time

from mapper_model import (ROOT, INSTALL, SHORTCUT, commit, equivalent, parse, read_json, settings_version,
                          support_enabled, verify_compatibility)

POWERSHELL = Path(os.environ.get('SystemRoot', r'C:\Windows'))/'System32/WindowsPowerShell/v1.0/powershell.exe'


def stop_command():
    # Windows PowerShell's default policy (Restricted) refuses every .ps1 file.
    # Bypass applies to this one child process only; the machine policy is untouched.
    return [str(POWERSHELL), '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass',
            '-File', str(ROOT/'Stop-MouseAssistant.ps1')]


def console_text(data):
    """Windows PowerShell writes redirected errors in the OEM code page (cp932 here)."""
    try:
        return data.decode('utf-8')
    except UnicodeDecodeError:
        return data.decode('oem', errors='replace')


def check_written_versions(plan, installed):
    """Never hand Mouse Assistant a settings file written by another version."""
    for item in plan['files']:
        written = settings_version(parse(item['after']))
        if written != installed:
            hint = ('古いバージョンで作成したバックアップは自動で復元できません。' if plan.get('restoring') else
                    'Mouse Assistantを一度起動して設定を更新してから、もう一度変更内容を確認してください。')
            raise ValueError(f'保存する設定のMouse Assistantバージョン（{written}）が、インストール済みの{installed}と一致しません。'+hint)


def apply(plan):
    check_written_versions(plan, verify_compatibility())
    if plan.get('requires_support',True) and not support_enabled(read_json(SHORTCUT)):
        raise ValueError('先に「F13〜F24の利用準備」を実行してください。')
    # Keep the GUI and restarted manufacturer app at the user's normal privilege.
    folder = None
    failure = None
    try:
        result = subprocess.run(stop_command(), capture_output=True, timeout=20, creationflags=subprocess.CREATE_NO_WINDOW)
        if result.returncode:
            raise RuntimeError('Mouse Assistantを終了できませんでした。設定は変更していません。\n'+console_text(result.stderr).strip())
        folder = commit(plan, ROOT/'backups')
    except Exception as exc:
        failure = exc
    finally:
        # Restore the manufacturer application even when preflight detects a conflict.
        try:
            process = subprocess.Popen([str(INSTALL/'MouseAssistant.exe')], cwd=INSTALL,
                                       creationflags=subprocess.CREATE_NO_WINDOW,
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError as exc:
            raise RuntimeError(f'Mouse Assistantの起動に失敗しました。バックアップ: {folder} / 適用エラー: {failure or "なし"}') from exc
    if failure:
        raise failure
    for _ in range(12):
        time.sleep(.25)
        if process.poll() is not None and process.returncode != 0:
            raise RuntimeError(f'設定は保存しましたがMouse Assistantの起動に失敗しました。バックアップ: {folder}')
    for item in plan['files']:
        if not equivalent(Path(item['path']).read_bytes(), item['after']):
            raise RuntimeError(f'Mouse Assistantの再起動後に設定が変わりました。バックアップ: {folder}')
    return dict(backup=str(folder), saved=True, key_output_verified=False,
                message='設定を保存し、Mouse Assistantを再起動しました。「入力確認」で押下・解放とホイールを確認してください。')
