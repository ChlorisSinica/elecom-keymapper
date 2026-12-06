"""Application lifecycle: the explicitly requested profile transaction, and starting
Mouse Assistant when it is not running."""
import ctypes
from ctypes import wintypes
from functools import cache
import os
from pathlib import Path
import subprocess
import time

from mapper_model import (ROOT, INSTALL, SHORTCUT, commit, equivalent, parse, read_json, settings_version,
                          support_enabled, verify_compatibility)

POWERSHELL = Path(os.environ.get('SystemRoot', r'C:\Windows'))/'System32/WindowsPowerShell/v1.0/powershell.exe'
EXECUTABLE = 'MouseAssistant.exe'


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


def launch_manufacturer():
    # Keep the manufacturer app at the user's normal privilege. The working folder
    # matters: Mouse Assistant starts its settings UI as .\MouseAssistantUi.exe.
    return subprocess.Popen([str(INSTALL/EXECUTABLE)], cwd=INSTALL, creationflags=subprocess.CREATE_NO_WINDOW,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def failed_to_start(process):
    """Watch the first three seconds; an early non-zero exit is a failed start."""
    for _ in range(12):
        time.sleep(.25)
        if process.poll() is not None and process.returncode != 0:
            return True
    return False


class ProcessEntry(ctypes.Structure):
    _fields_ = [('dwSize', wintypes.DWORD), ('cntUsage', wintypes.DWORD), ('th32ProcessID', wintypes.DWORD),
                ('th32DefaultHeapID', ctypes.c_size_t), ('th32ModuleID', wintypes.DWORD),
                ('cntThreads', wintypes.DWORD), ('th32ParentProcessID', wintypes.DWORD),
                ('pcPriClassBase', wintypes.LONG), ('dwFlags', wintypes.DWORD), ('szExeFile', wintypes.WCHAR*260)]


@cache
def kernel32():
    # A private instance, so these prototypes never affect ctypes.windll users elsewhere.
    library = ctypes.WinDLL('kernel32', use_last_error=True)
    for name, arguments, result in (
            ('CreateToolhelp32Snapshot', [wintypes.DWORD, wintypes.DWORD], wintypes.HANDLE),
            ('Process32FirstW', [wintypes.HANDLE, ctypes.POINTER(ProcessEntry)], wintypes.BOOL),
            ('Process32NextW', [wintypes.HANDLE, ctypes.POINTER(ProcessEntry)], wintypes.BOOL),
            ('ProcessIdToSessionId', [wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)], wintypes.BOOL),
            ('OpenProcess', [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD], wintypes.HANDLE),
            ('QueryFullProcessImageNameW', [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                            ctypes.POINTER(wintypes.DWORD)], wintypes.BOOL),
            ('CloseHandle', [wintypes.HANDLE], wintypes.BOOL)):
        function = getattr(library, name)
        function.argtypes, function.restype = arguments, result
    return library


def session_of(pid):
    session = wintypes.DWORD()
    return session.value if kernel32().ProcessIdToSessionId(pid, ctypes.byref(session)) else None


def image_path(pid):
    """Full executable path, or None when Windows does not reveal it."""
    handle = kernel32().OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return None
    try:
        size = wintypes.DWORD(32768)
        buffer = ctypes.create_unicode_buffer(size.value)
        return buffer.value if kernel32().QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)) else None
    finally:
        kernel32().CloseHandle(handle)


def processes_named(name):
    """(pid, session, path or None) of every process whose executable file is `name`."""
    snapshot = kernel32().CreateToolhelp32Snapshot(0x2, 0)  # TH32CS_SNAPPROCESS
    if snapshot is None or snapshot == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    found = []
    try:
        entry = ProcessEntry()
        entry.dwSize = ctypes.sizeof(entry)
        more = kernel32().Process32FirstW(snapshot, ctypes.byref(entry))
        while more:
            if entry.szExeFile.lower() == name.lower():
                pid = entry.th32ProcessID
                found.append((pid, session_of(pid), image_path(pid)))
            more = kernel32().Process32NextW(snapshot, ctypes.byref(entry))
    finally:
        kernel32().CloseHandle(snapshot)
    return found


def manufacturer_pids(processes=None, session=None, install=INSTALL):
    """Mouse Assistant in this Windows session, by the rule of Stop-MouseAssistant.ps1
    (exact executable path). A same-named process whose path Windows does not reveal
    counts as well, so a second copy is never started next to it."""
    processes = processes_named(EXECUTABLE) if processes is None else processes
    session = session_of(os.getpid()) if session is None else session
    target = os.path.normcase(os.path.normpath(Path(install)/EXECUTABLE))
    return [pid for pid, owner, path in processes
            if owner == session and (path is None or os.path.normcase(os.path.normpath(path)) == target)]


def manufacturer_running():
    return bool(manufacturer_pids())


def start_manufacturer():
    """Start Mouse Assistant unless it already runs. A second copy would not duplicate
    the button handling (Mouse Assistant detects it and exits), but it opens the
    settings window, so check first."""
    if manufacturer_pids():
        return dict(started=False, message='Mouse Assistantは起動しています。')
    try:
        process = launch_manufacturer()
    except OSError as exc:
        raise RuntimeError(f'Mouse Assistantを起動できませんでした: {exc}') from exc
    if failed_to_start(process):
        raise RuntimeError(f'Mouse Assistantが起動直後に終了しました（終了コード {process.returncode}）。')
    if not manufacturer_pids():
        raise RuntimeError('Mouse Assistantを起動しましたが、動作中のプロセスを確認できませんでした。')
    return dict(started=True, message='Mouse Assistantを起動しました。')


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
            process = launch_manufacturer()
        except OSError as exc:
            raise RuntimeError(f'Mouse Assistantの起動に失敗しました。バックアップ: {folder} / 適用エラー: {failure or "なし"}') from exc
    if failure:
        raise failure
    if failed_to_start(process):
        raise RuntimeError(f'設定は保存しましたがMouse Assistantの起動に失敗しました。バックアップ: {folder}')
    for item in plan['files']:
        if not equivalent(Path(item['path']).read_bytes(), item['after']):
            raise RuntimeError(f'Mouse Assistantの再起動後に設定が変わりました。バックアップ: {folder}')
    return dict(backup=str(folder), saved=True, key_output_verified=False,
                message='設定を保存し、Mouse Assistantを再起動しました。「入力確認」で押下・解放とホイールを確認してください。')
