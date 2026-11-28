"""Read saved static disassembly. No loading or execution of the target DLL."""
import hashlib
import json
from pathlib import Path
import re


def load_static(root):
    root = Path(root)
    asm = root / 'native' / 'selected-functions.asm'
    metadata = json.loads((root / 'native' / 'selected-functions.meta.json').read_text(encoding='utf-8'))
    data = asm.read_bytes()
    if hashlib.sha256(data).hexdigest() != metadata['asm_sha256']:
        raise ValueError('アセンブリファイルと解析時ハッシュが一致しません。')
    text = data.decode('utf-8')
    sections = {}
    for block in re.split(r'(?m)(?=^; .+, RVA )', text):
        if block.startswith('; '):
            label = block.splitlines()[0][2:]
            sections[label] = block.rstrip()
    source = Path(metadata['source_path'])
    if source.is_file():
        metadata['installed_source_matches'] = hashlib.sha256(source.read_bytes()).hexdigest() == metadata['source_sha256']
    else:
        metadata['installed_source_matches'] = None
    return metadata, sections
