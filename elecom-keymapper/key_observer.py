"""Read-only key and wheel verification on ELECOM virtual HID paths."""
import ctypes as c
from ctypes import wintypes as w
from datetime import datetime, timezone
import json
from pathlib import Path
import queue
import struct
import threading
import time
import uuid

# Self-contained Win32 definitions (previously imported from ../elecom-analysis,
# which broke the input test whenever this folder was used on its own).
PTR = c.c_void_p
user = c.WinDLL('user32', use_last_error=True)
kernel = c.WinDLL('kernel32', use_last_error=True)


def bind(lib, name, restype, *args):
    fn = getattr(lib, name); fn.restype = restype; fn.argtypes = list(args); return fn


class RawDevice(c.Structure):
    _fields_ = [('page', w.USHORT), ('usage', w.USHORT), ('flags', w.DWORD), ('window', w.HWND)]


class Header(c.Structure):
    _fields_ = [('type', w.DWORD), ('size', w.DWORD), ('device', w.HANDLE), ('wparam', w.WPARAM)]


CALLBACK = c.WINFUNCTYPE(c.c_ssize_t, w.HWND, w.UINT, w.WPARAM, w.LPARAM)


class WindowClass(c.Structure):
    _fields_ = [('style', w.UINT), ('proc', CALLBACK), ('cls_extra', c.c_int), ('wnd_extra', c.c_int),
                ('instance', w.HINSTANCE), ('icon', w.HICON), ('cursor', w.HANDLE), ('background', w.HBRUSH),
                ('menu', w.LPCWSTR), ('name', w.LPCWSTR)]


def key_identity(vk,make,flags):
    if vk==0x10:vk=0xa1 if make==0x36 else 0xa0
    elif vk==0x11:vk=0xa3 if flags&2 else 0xa2
    elif vk==0x12:vk=0xa5 if flags&2 else 0xa4
    names={0xa0:'左Shift',0xa1:'右Shift',0xa2:'左Ctrl',0xa3:'右Ctrl',0xa4:'左Alt',0xa5:'右Alt',
           0x5b:'左Win',0x5c:'右Win',0x08:'Backspace',0x09:'Tab',0x0d:'Enter',0x1b:'Esc',0x20:'Space',
           0x25:'Left',0x26:'Up',0x27:'Right',0x28:'Down',0x2e:'Delete',0x24:'Home',0x23:'End'}
    if 0x70<=vk<=0x87:return f'F{vk-0x70+1}',vk
    if 0x30<=vk<=0x39 or 0x41<=vk<=0x5a:return chr(vk),vk
    return names.get(vk,f'VK 0x{vk:02X}'),vk


class KeyObserver(threading.Thread):
    def __init__(self, messages, base, duration=45):
        super().__init__(name='ElecomKeyVerification', daemon=False)
        self.messages, self.base, self.duration = messages, Path(base), duration
        self.stop_requested = threading.Event()
        self.folder = None

    def post(self, row):
        try:
            self.messages.put_nowait(row)
        except queue.Full:
            pass

    def run(self):
        try:
            self.capture()
        except Exception as exc:
            self.post(dict(kind='key_test_finished', folder=str(self.folder or self.base),
                           summary=dict(error=str(exc), elapsed_seconds=0, wheel=0,
                                        wheel_while_held=0, held_at_stop=[], keys={})))

    def capture(self):
        self.folder = self.base/datetime.now().strftime('%Y%m%d-%H%M%S-%f')
        self.folder.mkdir(parents=True)
        summary = dict(started_utc=datetime.now(timezone.utc).isoformat(), keys={}, mouse_buttons={}, wheel=0, wheel_while_held=0,
                       input_injection=False, only_elecom_virtual_hid=True, key_range='ELECOM virtual keyboard output', error=None)
        held, held_codes, names, callback_errors = set(), {}, {}, []
        start = time.perf_counter()
        for name, restype, args in (
            ('GetRawInputData', w.UINT, (w.HANDLE,w.UINT,PTR,c.POINTER(w.UINT),w.UINT)),
            ('GetRawInputDeviceInfoW', w.UINT, (w.HANDLE,w.UINT,PTR,c.POINTER(w.UINT))),
            ('DefWindowProcW',c.c_ssize_t,(w.HWND,w.UINT,w.WPARAM,w.LPARAM)),
            ('RegisterClassW',w.WORD,(c.POINTER(WindowClass),)),
            ('CreateWindowExW',w.HWND,(w.DWORD,w.LPCWSTR,w.LPCWSTR,w.DWORD,c.c_int,c.c_int,c.c_int,c.c_int,w.HWND,w.HMENU,w.HINSTANCE,PTR)),
            ('RegisterRawInputDevices',w.BOOL,(c.POINTER(RawDevice),w.UINT,w.UINT)),
            ('PeekMessageW',w.BOOL,(c.POINTER(w.MSG),w.HWND,w.UINT,w.UINT,w.UINT)),
            ('DispatchMessageW',c.c_ssize_t,(c.POINTER(w.MSG),)),
            ('DestroyWindow',w.BOOL,(w.HWND,)),
            ('UnregisterClassW',w.BOOL,(w.LPCWSTR,w.HINSTANCE)),
            ('GetAsyncKeyState',c.c_short,(c.c_int,))):
            bind(user,name,restype,*args)
        bind(kernel,'GetModuleHandleW',w.HMODULE,w.LPCWSTR)
        instance = kernel.GetModuleHandleW(None)
        class_name = 'ElecomFKeyObserver_'+uuid.uuid4().hex
        hwnd, registered, atom = None, False, None
        with (self.folder/'events.jsonl').open('x', encoding='utf-8') as stream:
            def save(row):
                row['seconds'] = round(time.perf_counter()-start, 6)
                stream.write(json.dumps(row,ensure_ascii=False)+'\n')
                stream.flush()
                self.post(dict(kind='key_test_event', event=row))

            @CALLBACK
            def proc(window, message, wp, lp):
                if message == 255:
                    try:
                        size=w.UINT()
                        if user.GetRawInputData(lp,0x10000003,None,c.byref(size),c.sizeof(Header))==0xffffffff:
                            raise c.WinError(c.get_last_error())
                        if size.value < c.sizeof(Header) or size.value > 65536:
                            raise ValueError('Invalid RAWINPUT size')
                        buf=c.create_string_buffer(size.value)
                        got=user.GetRawInputData(lp,0x10000003,buf,c.byref(size),c.sizeof(Header))
                        if got==0xffffffff:
                            raise c.WinError(c.get_last_error())
                        header=Header.from_buffer_copy(buf)
                        if header.size != got:
                            raise ValueError('RAWINPUT header size differs')
                        if header.device not in names:
                            n=w.UINT()
                            user.GetRawInputDeviceInfoW(header.device,0x20000007,None,c.byref(n))
                            name=c.create_unicode_buffer(n.value+1)
                            user.GetRawInputDeviceInfoW(header.device,0x20000007,name,c.byref(n))
                            names[header.device]=name.value
                        path=names[header.device]
                        if 'hid#elcvirtualbus#' in path.lower():
                            payload=buf.raw[c.sizeof(Header):got]
                            if header.type==1 and len(payload)>=16:
                                make,flags,reserved,vk,msg,extra=struct.unpack_from('<HHHHII',payload)
                                if 1<=vk<255:
                                    key,state_vk=key_identity(vk,make,flags)
                                    up=bool(flags&1)
                                    action='up' if up else 'repeat' if key in held else 'down'
                                    count=summary['keys'].setdefault(key,dict(down=0,up=0,repeat=0))
                                    count[action]+=1
                                    held.discard(key) if up else held.add(key)
                                    if up:held_codes.pop(key,None)
                                    else:held_codes[key]=state_vk
                                    save(dict(type='key',key=key,action=action,vkey=vk,make_code=make,flags=flags,path=path,held=sorted(held)))
                            elif header.type==0 and len(payload)>=24:
                                flags,data=struct.unpack_from('<HH',payload,4)
                                for index,button in enumerate(('左クリック','右クリック','ホイールクリック','戻る','進む')):
                                    for bit,action in ((index*2,'down'),(index*2+1,'up')):
                                        if flags & (1<<bit):
                                            count=summary['mouse_buttons'].setdefault(button,dict(down=0,up=0))
                                            count[action]+=1
                                            save(dict(type='mouse_button',key=button,action=action,path=path,held=sorted(held)))
                                if flags&0xc00:
                                    summary['wheel']+=1
                                    async_held=[key for key,vk in held_codes.items() if user.GetAsyncKeyState(vk)&0x8000]
                                    if held and set(async_held)&held:
                                        summary['wheel_while_held']+=1
                                    save(dict(type='wheel',axis='horizontal' if flags&0x800 else 'vertical',
                                              delta=struct.unpack('<h',struct.pack('<H',data))[0],
                                              held=sorted(held),os_held=async_held,path=path))
                    except Exception as exc:
                        callback_errors.append(str(exc));self.stop_requested.set()
                return user.DefWindowProcW(window,message,wp,lp)
            try:
                wc=WindowClass();wc.proc,wc.instance,wc.name=proc,instance,class_name
                atom=user.RegisterClassW(c.byref(wc))
                if not atom:raise c.WinError(c.get_last_error())
                hwnd=user.CreateWindowExW(0,class_name,class_name,0,0,0,0,0,w.HWND(-3),None,instance,None)
                if not hwnd:raise c.WinError(c.get_last_error())
                devices=(RawDevice*2)(RawDevice(1,6,0x100,hwnd),RawDevice(1,2,0x100,hwnd))
                if not user.RegisterRawInputDevices(devices,2,c.sizeof(RawDevice)):raise c.WinError(c.get_last_error())
                registered=True
                self.post(dict(kind='key_test_ready',folder=str(self.folder)))
                message=w.MSG()
                while not self.stop_requested.is_set() and time.perf_counter()-start<self.duration:
                    end=time.perf_counter()+.02
                    while user.PeekMessageW(c.byref(message),None,0,0,1):
                        user.DispatchMessageW(c.byref(message))
                        if time.perf_counter()>end:break
                    time.sleep(.003)
                if callback_errors:raise RuntimeError(callback_errors[0])
            except Exception as exc:
                summary['error']=str(exc)
            finally:
                if registered:
                    remove=(RawDevice*2)(RawDevice(1,6,1,None),RawDevice(1,2,1,None))
                    user.RegisterRawInputDevices(remove,2,c.sizeof(RawDevice))
                if hwnd:user.DestroyWindow(hwnd)
                if atom:user.UnregisterClassW(class_name,instance)
        summary.update(elapsed_seconds=time.perf_counter()-start,held_at_stop=sorted(held),
                       limitation='Only ELECOM virtual HID keyboard, mouse buttons and wheel events are recorded. Physical button identity and intended hold time require user observation.')
        (self.folder/'summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf-8')
        self.post(dict(kind='key_test_finished',folder=str(self.folder),summary=summary))
