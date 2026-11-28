"""Read-only HID metadata / bounded Raw Input capture for VID056E PID013D.

No device output reports, feature reports, key injection or profile changes.
By default only enumerate. Use --capture SECONDS for a timed mouse-only test.
"""
import argparse, ctypes as c, json, pathlib, struct, time
from ctypes import wintypes as w

ROOT = pathlib.Path(__file__).resolve().parent
TARGET = 'vid_056e&pid_013d'
PTR = c.c_void_p
setup = c.WinDLL('setupapi', use_last_error=True)
hid = c.WinDLL('hid', use_last_error=True)
kernel = c.WinDLL('kernel32', use_last_error=True)
user = c.WinDLL('user32', use_last_error=True)

class GUID(c.Structure):
    _fields_ = [('a', w.DWORD), ('b', w.WORD), ('c', w.WORD), ('d', c.c_byte*8)]
class Interface(c.Structure):
    _fields_ = [('cbSize', w.DWORD), ('guid', GUID), ('flags', w.DWORD), ('reserved', c.c_size_t)]
class Caps(c.Structure):
    _fields_ = [(n,w.USHORT) for n in ('usage','page','input_bytes','output_bytes','feature_bytes')] + [('reserved',w.USHORT*17)] + [(n,w.USHORT) for n in ('links','input_buttons','input_values','input_indices','output_buttons','output_values','output_indices','feature_buttons','feature_values','feature_indices')]

def bind(lib, name, restype, *args):
    fn = getattr(lib,name); fn.restype=restype; fn.argtypes=list(args); return fn

bind(hid,'HidD_GetHidGuid',None,c.POINTER(GUID))
bind(setup,'SetupDiGetClassDevsW',PTR,c.POINTER(GUID),w.LPCWSTR,PTR,w.DWORD)
bind(setup,'SetupDiEnumDeviceInterfaces',w.BOOL,PTR,PTR,c.POINTER(GUID),w.DWORD,c.POINTER(Interface))
bind(setup,'SetupDiGetDeviceInterfaceDetailW',w.BOOL,PTR,c.POINTER(Interface),PTR,w.DWORD,c.POINTER(w.DWORD),PTR)
bind(setup,'SetupDiDestroyDeviceInfoList',w.BOOL,PTR)
bind(kernel,'CreateFileW',w.HANDLE,w.LPCWSTR,w.DWORD,w.DWORD,PTR,w.DWORD,w.DWORD,w.HANDLE)
bind(kernel,'CloseHandle',w.BOOL,w.HANDLE)
bind(hid,'HidD_GetPreparsedData',w.BOOL,w.HANDLE,c.POINTER(PTR))
bind(hid,'HidD_FreePreparsedData',w.BOOL,PTR)
bind(hid,'HidP_GetCaps',w.LONG,PTR,c.POINTER(Caps))
bind(hid,'HidP_GetButtonCaps',w.LONG,c.c_int,PTR,c.POINTER(w.USHORT),PTR)

def enumerate_caps(include_virtual=False):
    guid=GUID(); hid.HidD_GetHidGuid(c.byref(guid))
    devs=setup.SetupDiGetClassDevsW(c.byref(guid),None,None,18)
    if devs == PTR(-1).value: raise c.WinError(c.get_last_error())
    rows=[]
    try:
        index=0
        while True:
            item=Interface(); item.cbSize=c.sizeof(item)
            if not setup.SetupDiEnumDeviceInterfaces(devs,None,c.byref(guid),index,c.byref(item)):
                if c.get_last_error()!=259: raise c.WinError(c.get_last_error())
                break
            index+=1; size=w.DWORD()
            setup.SetupDiGetDeviceInterfaceDetailW(devs,c.byref(item),None,0,c.byref(size),None)
            detail=c.create_string_buffer(size.value)
            c.cast(detail,c.POINTER(w.DWORD))[0]=8 if c.sizeof(PTR)==8 else 6
            if not setup.SetupDiGetDeviceInterfaceDetailW(devs,c.byref(item),detail,size,None,None):
                raise c.WinError(c.get_last_error())
            path=c.wstring_at(c.addressof(detail)+4)
            if TARGET not in path.lower() and not (include_virtual and 'hid#elcvirtualbus#' in path.lower()): continue
            row={'path':path}; rows.append(row)
            handle=kernel.CreateFileW(path,0,3,None,3,0,None)
            if handle == PTR(-1).value:
                row['open_error']=c.get_last_error(); continue
            prep=PTR()
            try:
                if not hid.HidD_GetPreparsedData(handle,c.byref(prep)):
                    row['caps_error']=c.get_last_error(); continue
                caps=Caps(); status=hid.HidP_GetCaps(prep,c.byref(caps))
                row['caps_status']=status
                if status==0x110000:
                    row['caps']={n:getattr(caps,n) for n,_ in Caps._fields_ if n!='reserved'}
                    if caps.input_buttons:
                        count=w.USHORT(caps.input_buttons)
                        data=c.create_string_buffer(72*count.value)
                        if hid.HidP_GetButtonCaps(0,data,c.byref(count),prep)==0x110000:
                            row['input_button_caps']=[]
                            for pos in range(count.value):
                                block=bytes(data)[pos*72:(pos+1)*72]
                                row['input_button_caps'].append({'page':struct.unpack_from('<H',block)[0], 'report_id':block[2], 'is_range':bool(block[12]), 'usage_min_or_usage':struct.unpack_from('<H',block,56)[0], 'usage_max_if_range':struct.unpack_from('<H',block,58)[0] if block[12] else None})
            finally:
                if prep: hid.HidD_FreePreparsedData(prep)
                kernel.CloseHandle(handle)
    finally: setup.SetupDiDestroyDeviceInfoList(devs)
    return rows

class RawDevice(c.Structure):
    _fields_=[('page',w.USHORT),('usage',w.USHORT),('flags',w.DWORD),('window',w.HWND)]
class Header(c.Structure):
    _fields_=[('type',w.DWORD),('size',w.DWORD),('device',w.HANDLE),('wparam',w.WPARAM)]
CALLBACK=c.WINFUNCTYPE(c.c_ssize_t,w.HWND,w.UINT,w.WPARAM,w.LPARAM)
class WindowClass(c.Structure):
    _fields_=[('style',w.UINT),('proc',CALLBACK),('cls_extra',c.c_int),('wnd_extra',c.c_int),('instance',w.HINSTANCE),('icon',w.HICON),('cursor',w.HANDLE),('background',w.HBRUSH),('menu',w.LPCWSTR),('name',w.LPCWSTR)]

def capture(rows,seconds):
    bind(user,'GetRawInputDeviceInfoW',w.UINT,w.HANDLE,w.UINT,PTR,c.POINTER(w.UINT))
    bind(user,'GetRawInputData',w.UINT,w.HANDLE,w.UINT,PTR,c.POINTER(w.UINT),w.UINT)
    bind(user,'DefWindowProcW',c.c_ssize_t,w.HWND,w.UINT,w.WPARAM,w.LPARAM)
    bind(user,'RegisterClassW',w.WORD,c.POINTER(WindowClass))
    bind(user,'CreateWindowExW',w.HWND,w.DWORD,w.LPCWSTR,w.LPCWSTR,w.DWORD,c.c_int,c.c_int,c.c_int,c.c_int,w.HWND,w.HMENU,w.HINSTANCE,PTR)
    bind(user,'RegisterRawInputDevices',w.BOOL,c.POINTER(RawDevice),w.UINT,w.UINT)
    bind(user,'PeekMessageW',w.BOOL,c.POINTER(w.MSG),w.HWND,w.UINT,w.UINT,w.UINT)
    bind(user,'DispatchMessageW',c.c_ssize_t,c.POINTER(w.MSG))
    bind(user,'DestroyWindow',w.BOOL,w.HWND)
    bind(user,'UnregisterClassW',w.BOOL,w.LPCWSTR,w.HINSTANCE)
    bind(kernel,'GetModuleHandleW',w.HMODULE,w.LPCWSTR)
    names={}; counts={}; events=[]; start=time.monotonic()
    def device_name(handle):
        if handle not in names:
            size=w.UINT(); user.GetRawInputDeviceInfoW(handle,0x20000007,None,c.byref(size))
            buf=c.create_unicode_buffer(size.value+1)
            user.GetRawInputDeviceInfoW(handle,0x20000007,buf,c.byref(size))
            names[handle]=buf.value
        return names[handle]
    @CALLBACK
    def proc(hwnd,msg,wp,lp):
        if msg==255:
            size=w.UINT()
            user.GetRawInputData(lp,0x10000003,None,c.byref(size),c.sizeof(Header))
            buf=c.create_string_buffer(size.value)
            if user.GetRawInputData(lp,0x10000003,buf,c.byref(size),c.sizeof(Header))!=0xffffffff:
                header=Header.from_buffer_copy(buf)
                path=device_name(header.device)
                if TARGET in path.lower() and header.type!=1:
                    counts[path]=counts.get(path,0)+1
                    payload=bytes(buf)[c.sizeof(Header):size.value]
                    row={'seconds':round(time.monotonic()-start,4),'path':path,'type':header.type}
                    if header.type==0 and len(payload)>=24:
                        flags,data=struct.unpack_from('<HH',payload,4)
                        raw=struct.unpack_from('<I',payload,8)[0]
                        # Movement counts are retained, not individual cursor trajectories.
                        if flags or raw: row.update(button_flags=flags,button_data=data,raw_buttons=raw)
                        else: row=None
                    elif header.type==2: row['hid_payload_hex']=payload.hex()
                    if row and len(events)<10000: events.append(row)
        return user.DefWindowProcW(hwnd,msg,wp,lp)
    instance=kernel.GetModuleHandleW(None)
    name='ElecomDpiReadOnlyProbe'
    wc=WindowClass(); wc.proc=proc; wc.instance=instance; wc.name=name
    if not user.RegisterClassW(c.byref(wc)): raise c.WinError(c.get_last_error())
    hwnd=user.CreateWindowExW(0,name,name,0,0,0,0,0,w.HWND(-3),None,instance,None)
    if not hwnd: raise c.WinError(c.get_last_error())
    pairs={(row['caps']['page'],row['caps']['usage']) for row in rows if 'caps' in row and row['caps']['input_bytes']}
    pairs.discard((1,6)) # Never register keyboards.
    registrations=(RawDevice*len(pairs))(*(RawDevice(page,usage,0x100,hwnd) for page,usage in sorted(pairs)))
    if not user.RegisterRawInputDevices(registrations,len(registrations),c.sizeof(RawDevice)):
        raise c.WinError(c.get_last_error())
    print(json.dumps({'status':'CAPTURE_READY','seconds':seconds,'usage_pairs':sorted(pairs)}),flush=True)
    try:
        msg=w.MSG()
        while time.monotonic()-start<seconds:
            while user.PeekMessageW(c.byref(msg),None,0,0,1): user.DispatchMessageW(c.byref(msg))
            time.sleep(.005)
    finally:
        unregister=(RawDevice*len(pairs))(*(RawDevice(page,usage,1,None) for page,usage in sorted(pairs)))
        user.RegisterRawInputDevices(unregister,len(unregister),c.sizeof(RawDevice))
        user.DestroyWindow(hwnd); user.UnregisterClassW(name,instance)
    result={'seconds':seconds,'counts':counts,'events':events,'registered_pairs':sorted(pairs)}
    stamp=time.strftime('%Y%m%d-%H%M%S')
    dest=ROOT/f'dpi-capture-{stamp}.json'
    dest.write_text(json.dumps(result,indent=2),encoding='utf-8')
    print(json.dumps({'saved':str(dest),'counts':counts,'event_count':len(events)}),flush=True)

if __name__=='__main__':
    parser=argparse.ArgumentParser(); parser.add_argument('--capture',type=int,default=0)
    args=parser.parse_args()
    if not 0<=args.capture<=120: parser.error('capture must be 0..120 seconds')
    rows=enumerate_caps()
    (ROOT/'dpi-hid-interfaces.json').write_text(json.dumps(rows,indent=2),encoding='utf-8')
    print(json.dumps(rows,indent=2))
    if args.capture: capture(rows,args.capture)
