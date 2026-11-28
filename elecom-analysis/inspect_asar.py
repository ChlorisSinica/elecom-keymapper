import json, pathlib, struct, re

root = pathlib.Path(__file__).resolve().parent
source = pathlib.Path(r'C:\Program Files\ELECOM\MouseAssistant')
with (source / 'resources/app.asar').open('rb') as f:
    header = struct.unpack('<4I', f.read(16))
    tree = json.loads(f.read(header[3]))
    base = 8 + header[1]
    def walk(entries, prefix=''):
        for name, entry in entries.items():
            path = prefix + name
            if 'files' in entry:
                walk(entry['files'], path + '/')
            elif 'node_modules/' not in path and path.endswith(('.js', '.json', '.map')):
                print(path, entry.get('size'))
                if 'offset' in entry:
                    f.seek(base + int(entry['offset']))
                    data = f.read(entry['size'])
                    dest = root / 'extracted' / path
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    dest.write_bytes(data)
    walk(tree['files'])
devices = json.loads((source / 'devicesetting/device_setting.json').read_text('utf-8-sig'))
(root / 'device-definition.json').write_text(json.dumps([d for d in devices if d['pid'] == 317], indent=2), encoding='utf-8')
