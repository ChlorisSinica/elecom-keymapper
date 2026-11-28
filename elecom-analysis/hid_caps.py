"""Read currently exposed ELECOM HID capabilities; never send device reports."""
import ctypes as c
from ctypes import wintypes as w
import json, pathlib

user32 = c.WinDLL('user32', use_last_error=True)
hid = c.WinDLL('hid')
class Device(c.Structure):
    _fields_ = [('handle', w.HANDLE), ('type', w.DWORD)]
class Caps(c.Structure):
    _fields_ = [(n, w.USHORT) for n in ('Usage', 'UsagePage', 'InputReportByteLength', 'OutputReportByteLength', 'FeatureReportByteLength')] + [('Reserved', w.USHORT * 17)] + [(n, w.USHORT) for n in ('NumberLinkCollectionNodes', 'NumberInputButtonCaps', 'NumberInputValueCaps', 'NumberInputDataIndices', 'NumberOutputButtonCaps', 'NumberOutputValueCaps', 'NumberOutputDataIndices', 'NumberFeatureButtonCaps', 'NumberFeatureValueCaps', 'NumberFeatureDataIndices')]
user32.GetRawInputDeviceList.argtypes = [c.POINTER(Device), c.POINTER(w.UINT), w.UINT]
user32.GetRawInputDeviceList.restype = w.UINT
user32.GetRawInputDeviceInfoW.argtypes = [w.HANDLE, w.UINT, c.c_void_p, c.POINTER(w.UINT)]
user32.GetRawInputDeviceInfoW.restype = w.UINT
hid.HidP_GetCaps.argtypes = [c.c_void_p, c.POINTER(Caps)]
hid.HidP_GetCaps.restype = w.LONG
count = w.UINT()
if user32.GetRawInputDeviceList(None, c.byref(count), c.sizeof(Device)) == 0xffffffff:
    raise c.WinError(c.get_last_error())
devices = (Device * count.value)()
actual = user32.GetRawInputDeviceList(devices, c.byref(count), c.sizeof(Device))
if actual == 0xffffffff:
    raise c.WinError(c.get_last_error())
results = []
for dev in devices[:actual]:
    length = w.UINT()
    user32.GetRawInputDeviceInfoW(dev.handle, 0x20000007, None, c.byref(length))
    name = c.create_unicode_buffer(length.value + 1)
    user32.GetRawInputDeviceInfoW(dev.handle, 0x20000007, name, c.byref(length))
    if 'vid_056e' not in name.value.lower():
        continue
    row = {'path': name.value, 'raw_type': dev.type}
    size = w.UINT()
    user32.GetRawInputDeviceInfoW(dev.handle, 0x20000005, None, c.byref(size))
    if size.value:
        data = c.create_string_buffer(size.value)
        result = user32.GetRawInputDeviceInfoW(dev.handle, 0x20000005, data, c.byref(size))
        caps = Caps()
        if result != 0xffffffff and hid.HidP_GetCaps(data, c.byref(caps)) == 0x110000:
            row['caps'] = {n: getattr(caps, n) for n, _ in caps._fields_ if n != 'Reserved'}
    results.append(row)
output = json.dumps(results, indent=2)
(pathlib.Path(__file__).parent / 'hid-caps.json').write_text(output, encoding='utf-8')
print(output)
