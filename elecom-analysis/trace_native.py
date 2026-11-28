"""Disassemble selected native functions and direct callees without executing them."""
import hashlib, json, pathlib, sys
from datetime import datetime, timezone
ROOT=pathlib.Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT/'tools/python_lib'))
import pefile
from capstone import Cs, CS_ARCH_X86, CS_MODE_64
from capstone.x86 import X86_OP_IMM, X86_OP_MEM, X86_REG_RIP

source=pathlib.Path(r'C:\Program Files\ELECOM\MouseAssistant\HardwareService.dll')
source_bytes=source.read_bytes()
source_hash=hashlib.sha256(source_bytes).hexdigest()
# These manually identified internal RVAs belong to this previously analyzed build.
expected='f3e9bfe993248fa980d4c3b066f922f6dbe704fa3825b07f484915f64e209e54'
if source_hash != expected:
    raise RuntimeError('HardwareService.dll has changed; internal RVAs require a new analysis.')
pe=pefile.PE(data=source_bytes)
if pe.FILE_HEADER.Machine != 0x8664:
    raise RuntimeError('Expected Windows x64 PE')
base=pe.OPTIONAL_HEADER.ImageBase
exports={s.name.decode():s.address for s in pe.DIRECTORY_ENTRY_EXPORT.symbols if s.name}
ranges={e.struct.BeginAddress:e.struct.EndAddress for e in pe.DIRECTORY_ENTRY_EXCEPTION}
imports={i.address:d.dll.decode()+'!'+i.name.decode() for d in pe.DIRECTORY_ENTRY_IMPORT for i in d.imports if i.name}
dis=Cs(CS_ARCH_X86,CS_MODE_64); dis.detail=True
todo=[(name,exports[name],0) for name in ('set_device_temp_config','get_device_information','db_edit_button_function','ota_update','ota_post_update')]
todo.append(('transport_from_temp_config',0x2dbf0,0))
hid_imports={address:name for address,name in imports.items() if 'HidD_' in name}
for section in pe.sections:
    if not section.Characteristics & 0x20000000:
        continue
    for ins in dis.disasm(section.get_data(),base+section.VirtualAddress):
        for op in ins.operands:
            if op.type==X86_OP_MEM and op.mem.base==X86_REG_RIP:
                target=ins.address+ins.size+op.mem.disp
                if target in hid_imports:
                    rva=ins.address-base
                    owner=next((s for s,e in ranges.items() if s<=rva<e),None)
                    if owner is not None:
                        todo.append((hid_imports[target]+'_caller',owner,0))
seen=set(); output=[]; callmap={}
while todo:
    name,start,depth=todo.pop(0)
    if start in seen or start not in ranges:
        continue
    seen.add(start); end=ranges[start]
    output.append(f'\n; {name}, RVA 0x{start:x}..0x{end:x}, direct-call depth {depth}')
    callees=[]
    for ins in dis.disasm(pe.get_data(start,end-start),base+start):
        note=''
        for op in ins.operands:
            if op.type==X86_OP_MEM and op.mem.base==X86_REG_RIP:
                address=ins.address+ins.size+op.mem.disp
                if address in imports: note=' ; '+imports[address]
        if ins.mnemonic=='call' and ins.operands and ins.operands[0].type==X86_OP_IMM:
            dest=ins.operands[0].imm-base
            callees.append(hex(dest))
            if depth<1 and dest in ranges:
                todo.append((f'sub_{dest:x} (from {name})',dest,depth+1))
        output.append(f'{ins.address:016x}  {ins.bytes.hex(" "):44}  {ins.mnemonic:8} {ins.op_str}{note}')
    callmap[name]={'start_rva':hex(start),'bytes':end-start,'direct_calls':callees}
(ROOT/'native/selected-functions.asm').write_text('\n'.join(output),encoding='utf-8')
(ROOT/'native/selected-functions.json').write_text(json.dumps(callmap,indent=2),encoding='utf-8')
metadata=dict(source_path=str(source), source_sha256=source_hash, architecture='Windows x64',
              generated_utc=datetime.now(timezone.utc).isoformat(), image_base=hex(base),
              analysis='static disassembly of selected PC DLL functions', instruction_trace=False,
              firmware_available=False, function_count=len(callmap),
              asm_sha256=hashlib.sha256((ROOT/'native/selected-functions.asm').read_bytes()).hexdigest())
(ROOT/'native/selected-functions.meta.json').write_text(json.dumps(metadata,indent=2),encoding='utf-8')
for name,info in list(callmap.items())[:5]: print(name,info)
