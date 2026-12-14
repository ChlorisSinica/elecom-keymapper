"""ELECOM Mouse Assistant profile editor and additive F13-F24 shortcut definitions.

Supported Mouse Assistant versions are listed in compatibility.json.
No keyboard injection, mouse hook remapping, driver binary patch or firmware I/O.
"""
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
import os
import sys
from pathlib import Path
import tempfile
import time

ROOT = Path(__file__).resolve().parent
INSTALL = Path(os.environ.get('ProgramFiles', r'C:\Program Files')) / 'ELECOM/MouseAssistant'
SETTINGS = Path(os.environ.get('LOCALAPPDATA', str(Path.home()/'AppData/Local'))) / 'Programs/ELECOM/MouseAssistant'
SHORTCUT = INSTALL / 'shortcut/shortcut.json'
COMPATIBILITY = ROOT / 'compatibility.json'
WIRELESS = 'vid056e_pid013d_rev0000.json'
BLUETOOTH = 'vid056e_pid013e_rev0000.json'
KEYS = tuple(f'F{i}' for i in range(13, 25))
BUTTONS = {
    'Button3': 'ホイールクリック', 'Button4': '戻る', 'Button5': '進む',
    'Button6': '追加ボタン 1', 'Button7': '追加ボタン 2', 'Button8': '追加ボタン 3',
    # The device definition has tilt: true and no invalid_button entries.
    'TiltLeft': 'チルト左', 'TiltRight': 'チルト右',
}
KEEP = '変更しない'
FUNCTIONS = {key: 0xFF00 + 96 + int(key[1:]) for key in KEYS}
EXTENDED_NUMBERS = frozenset(FUNCTIONS.values())
# Confirmed with the 6.1.7 and 6.4.0 DLLs: this built-in preset converts to zeros.
UNAVAILABLE_PRESETS = {65330: 'このキーは現在のMouse Assistantでは利用できません。'}
FUNCTION_LABELS = {257:'左クリック',258:'右クリック',259:'ホイールクリック',261:'戻る',262:'進む',
                   260:'ダブルクリック',263:'左スクロール',264:'右スクロール',265:'上スクロール',266:'下スクロール',
                   514:'キーの組み合わせ',515:'マクロ',516:'モード切替',517:'無効',518:'文字入力',519:'起動',
                   520:'ポインター速度切り替え',521:'ポインター速度を一時変更',769:'音量を上げる',770:'音量を下げる',
                   771:'ミュート',772:'前のトラック',773:'次のトラック',774:'再生／停止',1027:'コピー',1028:'貼り付け'}


def sha(data):
    return hashlib.sha256(data).hexdigest()


def json_bytes(data):
    return (json.dumps(data, ensure_ascii=False, indent=2)+'\n').encode('utf-8')


def parse(data):
    return json.loads(data.decode('utf-8-sig'))


def read_json(path):
    return parse(Path(path).read_bytes())


def equivalent(left, right):
    return parse(left) == parse(right)


def atomic_write(path, data):
    """Replace one file atomically, preserving a separate backup before calling."""
    path = Path(path)
    fd, temporary = tempfile.mkstemp(prefix=path.name+'.', suffix='.tmp', dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        # Windows refuses the replace while another process briefly has the
        # target open (e.g. a job file being polled). Retry for up to 1 second.
        for attempt in range(20):
            try:
                os.replace(temporary, path)
                break
            except PermissionError:
                if attempt == 19:
                    raise
                time.sleep(.05)
    finally:
        if Path(temporary).exists():
            Path(temporary).unlink()


_DIGESTS = {}


def file_sha(path):
    """Stream the digest (app.asar is ~90 MB); cache it by size and mtime."""
    path = Path(path)
    stat = path.stat()
    key = (str(path), stat.st_size, stat.st_mtime_ns)
    if key not in _DIGESTS:
        with path.open('rb') as stream:
            _DIGESTS[key] = hashlib.file_digest(stream, 'sha256').hexdigest()
    return _DIGESTS[key]


def compatibility_entries(manifest_path=COMPATIBILITY):
    """Verified Mouse Assistant versions, oldest first. Accepts the old single-version layout."""
    manifest = read_json(manifest_path)
    entries = manifest['versions'] if 'versions' in manifest else [manifest]
    return [e for e in entries if isinstance(e.get('version'), str) and isinstance(e.get('sha256'), dict) and e['sha256']]


def supported_versions(manifest_path=COMPATIBILITY):
    return tuple(e['version'] for e in compatibility_entries(manifest_path))


def verify_compatibility(install=INSTALL, manifest_path=COMPATIBILITY):
    """Return the verified version whose pinned files all match the installation."""
    entries = compatibility_entries(manifest_path)
    first_mismatch = None
    for entry in reversed(entries):  # The newest verified version is the likely match.
        for relative, expected in entry['sha256'].items():
            path = Path(install)/relative
            if not path.is_file() or file_sha(path) != expected:
                first_mismatch = first_mismatch or relative
                break
        else:
            return entry['version']
    raise ValueError('Mouse Assistantが対応確認済みのバージョン（'+' / '.join(e['version'] for e in entries)+
                     '）と一致しません。更新後は互換性の再確認が必要です: '+str(first_mismatch))


def settings_version(data):
    version = data.get('version') if isinstance(data, dict) else None
    return version.get('ma') if isinstance(version, dict) else None


def uses_extended_keys(value):
    """True when any saved function refers to one of the additive F13-F24 presets."""
    if isinstance(value, dict):
        number = value.get('number')
        return (isinstance(number, int) and number in EXTENDED_NUMBERS) or any(uses_extended_keys(v) for v in value.values())
    if isinstance(value, list):
        return any(uses_extended_keys(v) for v in value)
    return False


def definition(key):
    return dict(low_order=FUNCTIONS[key] & 255, meta='KB_'+key,
                os_version_range=[dict(min='null', index=0)], input_key=[['Down KB_'+key, 'Up KB_'+key]])


def extend_shortcuts(source):
    """Use the existing preset loader; preserve every existing definition."""
    data = deepcopy(source)
    groups = [g for g in data if g.get('high_order') == 255]
    if len(groups) != 1 or groups[0].get('meta') != 'testSingleKey':
        raise ValueError('対応するキー定義グループがありません。')
    items = groups[0]['lower_item']
    for key in KEYS:
        expected = definition(key)
        found = [r for r in items if r['low_order'] == expected['low_order']]
        if found and (len(found) != 1 or found[0] != expected):
            raise ValueError(f'{key}の定義番号が別の設定と競合しています。')
        if not found:
            items.append(expected)
    return data


def support_enabled(source):
    return source == extend_shortcuts(source)


def profile_data(raw, name, check_version=True):
    """Validate one settings file from bytes, so callers can keep the exact bytes they parsed."""
    data = parse(raw)
    name = Path(name).name.lower()
    expected_pid = 317 if name == WIRELESS else 318 if name == BLUETOOTH else None
    info = data.get('mouse', {}).get('information', {})
    if expected_pid is None or (info.get('vid'), info.get('pid'), info.get('rev')) != (1390, expected_pid, 0):
        raise ValueError('このアプリはEX-G PRO 056E:013D / 013E専用です。')
    if check_version:
        version, supported = settings_version(data), supported_versions()
        if version not in supported:
            raise ValueError(f'設定ファイルのMouse Assistantバージョン（{version}）は対応確認済みではありません。対応: '+' / '.join(supported))
    ids = [p['id'] for p in data['profile']['item']]
    if len(ids) != len(set(ids)):
        raise ValueError('プロファイルIDが重複しています。')
    return data


def profile_doc(path, check_version=True):
    """check_version=False is for read-only display after a Mouse Assistant update."""
    return profile_data(Path(path).read_bytes(), path, check_version)


def get_profile(data, profile_id):
    matches = [p for p in data['profile']['item'] if p['id'] == profile_id]
    if len(matches) != 1:
        raise ValueError('同期先に同じプロファイルがありません。Mouse Assistantで同期設定を確認してください。')
    return matches[0]


def button_rows(profile, layer):
    if layer == 'main':
        return profile['button']['item']
    if layer == 'sub':
        return profile['mode']['sub']['button']['item']
    raise ValueError('Unknown layer')


def function_label(function):
    number = function['number']
    for key, assigned in FUNCTIONS.items():
        if assigned == number:
            return key
    return FUNCTION_LABELS.get(number, function.get('meta') or f'機能 {number}')


def key_label(command):
    key=command.removeprefix('Down ').removeprefix('Up ')
    aliases={'KB_LCtrl':'左Ctrl','KB_RCtrl':'右Ctrl','KB_LShift':'左Shift','KB_RShift':'右Shift',
             'KB_LAlt':'左Alt','KB_RAlt':'右Alt','KB_LGUI':'左Win','KB_RGUI':'右Win',
             'KB_Spacebar':'Space','KB_Escape':'Esc','KB_Return':'Enter',
             'KB_Convert':'変換','KB_NonConvert':'無変換','KB_KanaMode':'かな'}
    aliases.update({'KB_BackslashAnd|':'\\ |','KB_BackslashAnd':'\\ |',
                    'KB_BackslashAnd_':'\\ _','KB_NonUSBackslashAnd|':'\\ |（ISO）',
                    'KB_NonUSBackslashAnd':'\\ |（ISO）','GraveAccentAndTilde':'` ~',
                    'KB_PrintScreen':'Print','KB_ScrollLock':'Scroll','KB_Insert':'Ins',
                    'KB_Delete':'Del','KB_NumLock':'N.Lck'})
    return aliases.get(key,key.removeprefix('KB_').replace('KP_','テンキー '))


def assignment_catalog(shortcuts):
    """Only offer presets backed by the installed manufacturer's definitions."""
    rows=[]
    for number in (*range(257,267),516,517,*range(769,775)):
        rows.append(dict(id=f'preset:{number}',number=number,label=FUNCTION_LABELS[number],
                         category='media' if number>=769 else 'mouse',requires_support=False,
                         main_only=number==516,
                         description='押すたびに通常／サブを切り替えます。同じボタンを両方の機能に設定します。' if number==516 else ''))
    labels={1025:'戻る',1026:'進む',1029:'切り取り',1030:'元に戻す',1031:'やり直す',1032:'保存',
            1033:'印刷',1034:'ウィンドウ最大化',1035:'ウィンドウ最小化',1036:'ウィンドウを閉じる',
            1037:'アプリを閉じる',1038:'拡大',1039:'縮小',1040:'Windows設定',1041:'エクスプローラー',
            1042:'アプリ切り替え',1043:'コントロールパネル',1046:'タスクビュー',1047:'Copilot',
            1048:'ChatGPT',1049:'Claude'}
    for group in extend_shortcuts(shortcuts):
        if group['high_order'] not in (4,255):continue
        for item in group['lower_item']:
            number=(group['high_order']<<8)+item['low_order']
            result=describe_function(dict(number=number),{},[group])
            downs=[key_label(c) for c in result['commands'] if c.startswith('Down ')]
            if not downs:continue  # Empty platform-specific entries are not actions.
            extended=number in FUNCTIONS.values()
            label=next((k for k,v in FUNCTIONS.items() if v==number),None) if extended else None
            if not label:label=' + '.join(downs) if group['high_order']==255 else labels.get(number,FUNCTION_LABELS.get(number,' + '.join(downs)))
            rows.append(dict(id=label if extended else f'preset:{number}',number=number,label=label,
                             category='extended' if extended else 'keyboard' if group['high_order']==255 else 'shortcut',
                             requires_support=extended,available=number not in UNAVAILABLE_PRESETS,
                             unavailable_reason=UNAVAILABLE_PRESETS.get(number)))
    return rows


def preset_input_key(shortcuts, number, os_version):
    """Mirror ShortcutDefinitionReader.InputKeyLoader (identical in 6.1.7 and 6.4.0).

    Only the first group with the high byte is searched; the last OS range whose
    minimum is met wins; unparsable minimums and out-of-range indexes are skipped
    instead of breaking the whole state view.
    """
    group = next((g for g in shortcuts if isinstance(g, dict) and g.get('high_order') == (number >> 8)), None)
    if group is None:
        return None
    for item in group.get('lower_item') or []:
        if not isinstance(item, dict) or item.get('low_order') != (number & 255):
            continue
        keys = item.get('input_key') or []
        index = None
        for version in reversed(item.get('os_version_range') or []):
            minimum = version.get('min') if isinstance(version, dict) else None
            if minimum != 'null':
                try:
                    required = tuple(int(v) for v in str(minimum).split('.'))
                except ValueError:
                    continue
                if required > tuple(os_version):
                    continue
            index = version.get('index')
            break
        if isinstance(index, int) and 0 <= index < len(keys) and isinstance(keys[index], list):
            return list(keys[index])
    return None


def describe_function(function, profile, shortcuts, os_version=None):
    """Recognize presets and per-profile custom keys from saved settings."""
    if os_version is None:
        version = sys.getwindowsversion() if sys.platform == 'win32' else (10, 0, 0)
        os_version = tuple(version[:3])
    number=function['number']
    commands=[]
    known=number in FUNCTION_LABELS
    macro_fields={514:('multi_key_id','Multi'),515:('macro_key_id','Macro'),518:('text_key_id','Text'),519:('launch_key_id','Launch')}
    if number in macro_fields:
        field,kind=macro_fields[number]
        matches=[m for m in profile.get('macro',{}).get('item',[]) if m.get('id')==function.get(field) and m.get('type')==kind]
        known=len(matches)==1
        if known:commands=list(matches[0].get('key',[]))
    else:
        found=preset_input_key(shortcuts,number,os_version)
        if found is not None:commands,known=found,True
    combination=' + '.join(key_label(c) for c in commands if c.startswith('Down '))
    label=function_label(function)
    if number==514 and known:label=combination or '空のキー設定'
    elif number in (515,518,519) and known:
        label+=': '+' → '.join(key_label(c) if c.startswith(('Down ','Up ')) else c for c in commands)[:100]
    elif combination and label!=combination:label+=f'（{combination}）'
    if not known:label+='（定義を確認できません）'
    return dict(label=label,number=number,commands=commands,recognized=known)


def edit_profile(data, profile_id, layer, assignments, catalog=None):
    result = deepcopy(data)
    profile = get_profile(result, profile_id)
    rows = button_rows(profile, layer)
    changes = []
    names = {r['number']: r['label'] for r in catalog or [] if 'number' in r and 'label' in r}
    def label(function):
        number = function['number']
        return function_label(function) if number in FUNCTIONS.values() or number in FUNCTION_LABELS else names.get(number) or function_label(function)
    def update_button(target_layer, button, selected, paired=False):
        targets = [r for r in button_rows(profile, target_layer) if r['name'] == button]
        if len(targets) != 1:
            raise ValueError('ボタン定義を一意に特定できません: '+button)
        current = targets[0]['function']
        updated = deepcopy(current)
        updated.update(number=selected['number'], meta=selected['label'],
                       multi_key_id='', macro_key_id='', text_key_id='', launch_key_id='')
        if updated != current:
            changes.append(dict(button=button, layer=target_layer, paired=paired,
                                before=label(current), after=label(updated)))
            targets[0]['function'] = updated
    allowed={r['id']:r for r in (catalog if catalog is not None else [dict(id=k,number=v,label=k) for k,v in FUNCTIONS.items()]) if r.get('available',True)}
    if not isinstance(assignments,dict):raise ValueError('ボタンと割り当ての形式が正しくありません。')
    for button, key in assignments.items():
        if button not in BUTTONS or not isinstance(key,str) or (key!=KEEP and key not in allowed):
            raise ValueError('対象外のボタンまたはキーです。')
        if key == KEEP:
            continue
        targets = [r for r in rows if r['name'] == button]
        if len(targets) != 1:
            raise ValueError('ボタン定義を一意に特定できません: '+button)
        selected=allowed[key]
        if layer=='sub' and (selected['number']==516 or any(r['name']==button and r['function']['number']==516 for r in button_rows(profile,'main'))):
            raise ValueError('モード切替ボタンは通常機能（Layer 0）で設定・解除してください。')
        was_mode=targets[0]['function']['number']==516
        update_button(layer,button,selected)
        # Match Mouse Assistant: the switch stays usable in the sub mode.
        # Replacing it in main clears the matching sub function to Disable.
        if selected['number']==516:
            update_button('sub',button,selected,paired=True)
        elif was_mode:
            update_button('sub',button,dict(number=517,label=FUNCTION_LABELS[517]),paired=True)
    return result, changes


def prepare(settings, profile_id, layer, assignments, shortcut=SHORTCUT):
    settings = Path(settings)
    shortcut_data = read_json(shortcut)
    catalog=assignment_catalog(shortcut_data)
    # Parse exactly the bytes kept as "before"; commit() compares against them.
    snapshots = {settings/WIRELESS: (settings/WIRELESS).read_bytes()}
    source = profile_data(snapshots[settings/WIRELESS], WIRELESS)
    if source['mouse'].get('sync'):
        if not (settings/BLUETOOTH).is_file():
            raise ValueError('同期が有効ですがBluetooth側の設定が見つかりません。')
        snapshots[settings/BLUETOOTH] = (settings/BLUETOOTH).read_bytes()
    files, all_changes = [], []
    for path, before in snapshots.items():
        data = source if path.name == WIRELESS else profile_data(before, path.name)
        after, changes = edit_profile(data, profile_id, layer, assignments,catalog)
        if changes:
            files.append(dict(path=str(path.resolve()), before=before, after=json_bytes(after)))
            all_changes.extend(dict(change, connection='無線受信機' if path.name == WIRELESS else 'Bluetooth') for change in changes)
    if not files:
        raise ValueError('変更するボタンを選んでください。')
    requires_support=any(r['requires_support'] and r['id'] in assignments.values() for r in catalog)
    return dict(profile_id=profile_id, layer=layer, changes=all_changes, files=files,
                requires_support=requires_support,support_ready=not requires_support or support_enabled(shortcut_data), sync=source['mouse'].get('sync', False),
                settings_directory=str(settings.resolve()), driver_based=True, onboard=False)


def commit(plan, backup_root, fault_after=None):
    """Call after Mouse Assistant has stopped. Roll back every partial write."""
    files = plan['files']
    for item in files:
        if not equivalent(Path(item['path']).read_bytes(), item['before']):
            raise ValueError('プレビュー後に設定が変更されました。再読込してください。')
    folder = Path(backup_root)/datetime.now().strftime('%Y%m%d-%H%M%S-%f')
    folder.mkdir(parents=True)
    manifest = dict(created_utc=datetime.now(timezone.utc).isoformat(), status='prepared',
                    changes=plan['changes'], profile_id=plan['profile_id'], layer=plan['layer'], files=[])
    for i, item in enumerate(files):
        original = Path(item['path']).read_bytes()
        (folder/f'{i}.before.json').write_bytes(original)
        (folder/f'{i}.after.json').write_bytes(item['after'])
        manifest['files'].append(dict(path=item['path'], before=f'{i}.before.json', after=f'{i}.after.json',
                                      before_sha256=sha(original), after_sha256=sha(item['after'])))
    atomic_write(folder/'manifest.json', json_bytes(manifest))
    written = []
    try:
        for i, item in enumerate(files):
            atomic_write(item['path'], item['after'])
            written.append(i)
            if fault_after == len(written):
                raise OSError('Simulated transaction failure')
        manifest['status'] = 'applied'
        atomic_write(folder/'manifest.json', json_bytes(manifest))
    except Exception as exc:
        restore_errors = []
        for i in reversed(written):
            try:
                atomic_write(files[i]['path'], (folder/f'{i}.before.json').read_bytes())
            except OSError as error:
                restore_errors.append(str(error))
        manifest.update(status='rollback_failed' if restore_errors else 'rolled_back', error=str(exc), rollback_errors=restore_errors)
        atomic_write(folder/'manifest.json', json_bytes(manifest))
        if restore_errors:
            raise RuntimeError('適用失敗後の復元にも失敗しました。バックアップ: '+str(folder)) from exc
        raise
    return folder


def restoration(folder, settings=SETTINGS, shortcut=SHORTCUT):
    folder, settings = Path(folder), Path(settings).resolve()
    manifest = read_json(folder/'manifest.json')
    if manifest['status'] != 'applied':
        raise ValueError('適用済みのバックアップではありません。')
    files = []
    seen=set()
    for item in manifest['files']:
        path = Path(item['path']).resolve()
        if path.parent != settings or path.name not in (WIRELESS, BLUETOOTH):
            raise ValueError('バックアップの復元先が対象設定フォルダー外です。')
        if path in seen:raise ValueError('バックアップの復元先が重複しています。')
        seen.add(path)
        for key in ('before','after'):
            if (folder/item[key]).resolve().parent!=folder.resolve():
                raise ValueError('バックアップの参照先がフォルダー外です。')
        before = (folder/item['before']).read_bytes()
        after = (folder/item['after']).read_bytes()
        if sha(before) != item['before_sha256'] or sha(after) != item['after_sha256']:
            raise ValueError('バックアップの内容が変更されています。')
        if not equivalent(path.read_bytes(), after):
            raise ValueError('適用後に別の設定変更があります。上書きを避けるため復元を中止しました。')
        files.append(dict(path=str(path), before=after, after=before))
    # A Mouse Assistant update can reset shortcut.json; restoring F13-F24
    # assignments without their definitions would leave dead buttons.
    requires_support = any(uses_extended_keys(parse(f['after'])) for f in files)
    return dict(files=files, changes=[dict(action='restore', backup=str(folder))], restoring=True,
                requires_support=requires_support,
                support_ready=not requires_support or support_enabled(read_json(shortcut)),
                profile_id=manifest['profile_id'], layer=manifest['layer'])
