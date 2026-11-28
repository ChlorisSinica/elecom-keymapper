"""One-shot elevated update of the additive ELECOM shortcut definitions."""
import argparse
import ctypes
from datetime import datetime, timezone
import json
from pathlib import Path
import traceback

from mapper_model import (ROOT, SHORTCUT, SETTINGS, atomic_write, extend_shortcuts, json_bytes, read_json, sha,
                          uses_extended_keys, verify_compatibility)


def install():
    verify_compatibility()
    original = SHORTCUT.read_bytes()
    existing = read_json(SHORTCUT)
    updated = extend_shortcuts(existing)
    if updated == existing:
        return dict(changed=False, message='F13〜F24の定義は準備済みです。')
    folder = ROOT/'support-backups'/datetime.now().strftime('%Y%m%d-%H%M%S-%f')
    folder.mkdir(parents=True)
    after = json_bytes(updated)
    (folder/'shortcut.before.json').write_bytes(original)
    (folder/'shortcut.after.json').write_bytes(after)
    manifest = dict(path=str(SHORTCUT), status='prepared', before_sha256=sha(original), after_sha256=sha(after))
    atomic_write(folder/'manifest.json', json_bytes(manifest))
    try:
        if SHORTCUT.read_bytes() != original:
            raise ValueError('準備中にキー定義が変更されました。')
        atomic_write(SHORTCUT, after)
        if SHORTCUT.read_bytes() != after:
            raise OSError('書き込みの確認に失敗しました。')
        manifest['status'] = 'installed'
        atomic_write(folder/'manifest.json', json_bytes(manifest))
    except Exception:
        if SHORTCUT.read_bytes() == after:
            atomic_write(SHORTCUT, original)
        raise
    return dict(changed=True, backup=str(folder), message='F13〜F24の定義を追加しました。ボタン割り当ての適用時にMouse Assistantを再起動します。')


def remove(settings=SETTINGS):
    # Definitions are shared by the manufacturer backend. Keep them if any
    # local ELECOM profile still refers to one of our identifiers.
    settings = Path(settings)
    if not settings.is_dir():
        raise ValueError('Mouse Assistantの設定フォルダーが見つかりません: '+str(settings))
    for path in settings.glob('vid*.json'):
        if uses_extended_keys(read_json(path)):
            raise ValueError('F13〜F24を使う設定が残っています。先にボタンの割り当てを元に戻してください。')
    candidates = sorted((ROOT/'support-backups').glob('*/manifest.json'), reverse=True)
    backup = next((p for p in candidates if read_json(p).get('status') == 'installed'), None)
    if backup is None:
        raise ValueError('追加定義のバックアップがありません。')
    info = read_json(backup)
    original = (backup.parent/'shortcut.before.json').read_bytes()
    if sha(original) != info['before_sha256'] or sha(SHORTCUT.read_bytes()) != info['after_sha256']:
        raise ValueError('定義またはバックアップが変更されています。自動解除を中止しました。')
    atomic_write(SHORTCUT, original)
    info['status'] = 'removed'
    atomic_write(backup, json_bytes(info))
    return dict(changed=True, message='追加定義を解除しました。')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--job', type=Path, required=True)
    args = parser.parse_args()
    path = args.job.resolve()
    if path.parent != (ROOT/'jobs').resolve() or path.suffix != '.json':
        raise ValueError('Invalid job location')
    result = read_json(path)
    try:
        if not ctypes.windll.shell32.IsUserAnAdmin():
            raise PermissionError('キー定義の追加にはWindowsの管理者権限が必要です。')
        if result['action'] not in ('install', 'remove'):
            raise ValueError('Invalid action')
        # The requesting user's folder; this elevated process may belong to another account.
        settings = Path(result.get('settings') or SETTINGS)
        result.update(install() if result['action'] == 'install' else remove(settings))
        result['status'] = 'complete'
    except Exception as exc:
        result.update(status='error', message=str(exc), traceback=traceback.format_exc())
    result['finished_utc'] = datetime.now(timezone.utc).isoformat()
    atomic_write(path, json_bytes(result))


if __name__ == '__main__':
    main()
