"""Static PE/COFF inspection. Never loads or executes vendor native code."""
import json, pathlib, sys, re

ROOT = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT/'tools/python_lib'))
import pefile
from capstone import Cs, CS_ARCH_X86, CS_MODE_64

source = pathlib.Path(r'C:\Program Files\ELECOM\MouseAssistant')
out = ROOT/'native'
out.mkdir(exist_ok=True)
summaries = []
for name in ('HardwareService.dll', 'HidTransaction.dll', 'DeviceControl.dll', 'MacroInputProcess.dll'):
    path = source/name
    pe = pefile.PE(str(path))
    exports = [{'name':s.name.decode(errors='replace') if s.name else f'ordinal_{s.ordinal}', 'rva':s.address}
               for s in getattr(getattr(pe,'DIRECTORY_ENTRY_EXPORT',None),'symbols',[])]
    imports = [{'dll':d.dll.decode(), 'name':i.name.decode(errors='replace') if i.name else str(i.ordinal), 'address':i.address}
               for d in getattr(pe,'DIRECTORY_ENTRY_IMPORT',[]) for i in d.imports]
    summary = dict(file=name, machine=hex(pe.FILE_HEADER.Machine), image_base=hex(pe.OPTIONAL_HEADER.ImageBase),
                   managed=bool(pe.OPTIONAL_HEADER.DATA_DIRECTORY[14].VirtualAddress), exports=exports, imports=imports)
    summaries.append(summary)
    (out/(name+'.json')).write_text(json.dumps(summary,indent=2),encoding='utf-8')
    if summary['managed'] or pe.FILE_HEADER.Machine != 0x8664:
        continue
    text = []
    dis = Cs(CS_ARCH_X86,CS_MODE_64)
    # Save each interesting exported function's beginning and annotate imported calls.
    iat={i['address']:i['dll']+'!'+i['name'] for i in imports}
    for export in exports:
        if not re.search(r'hid|read|write|feature|trans|hardware_config|button|firmware|fw|flash|init', export['name'], re.I):
            continue
        text.append('\n; '+export['name'])
        rva=export['rva']
        for ins in dis.disasm(pe.get_data(rva,256),pe.OPTIONAL_HEADER.ImageBase+rva):
            text.append(f'{ins.address:016x}  {ins.mnemonic:8} {ins.op_str}')
            if ins.mnemonic=='ret':
                break
    (out/(name+'.asm')).write_text('\n'.join(text),encoding='utf-8')
for s in summaries:
    print(s['file'],s['machine'],'managed='+str(s['managed']), 'exports='+str(len(s['exports'])))
    print([i['name'] for i in s['imports'] if re.search('Hid|DeviceIo|ReadFile|WriteFile',i['name'])])
    print([e['name'] for e in s['exports']][:60])
