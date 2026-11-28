"""Cross-check saved USB bytes against Windows' HID parser and saved Raw Input.

Reads cached HID metadata through a zero-access device handle. Does not read
new input or send reports. Adds review files without changing original logs.
"""
import argparse
from bisect import bisect_right
from collections import Counter
import ctypes as c
from ctypes import wintypes as w
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import statistics
import struct

import dpi_probe as win
from observer_usb_analysis import records
from review_session import review as review_raw


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def parse_hid(payloads, metadata):
    interfaces = [r for r in win.enumerate_caps() if r.get('caps', {}).get('page') == 1 and r['caps']['usage'] == 2]
    if len(interfaces) != 1:
        raise ValueError('Exactly one EX-G receiver mouse collection is required')
    interface = interfaces[0]
    old = next(r for r in metadata['interfaces'] if r['path'].lower() == interface['path'].lower())
    if old['caps'] != interface['caps'] or old.get('input_button_caps') != interface.get('input_button_caps'):
        raise ValueError('The current HID capabilities differ from the recorded session')
    handle = win.kernel.CreateFileW(interface['path'], 0, 3, None, 3, 0, None)
    if handle == win.PTR(-1).value:
        raise c.WinError(c.get_last_error())
    prep = win.PTR()
    win.bind(win.hid, 'HidP_GetScaledUsageValue', w.LONG, c.c_int, w.USHORT, w.USHORT, w.USHORT, c.POINTER(w.LONG), win.PTR, win.PTR, w.ULONG)
    win.bind(win.hid, 'HidP_GetUsages', w.LONG, c.c_int, w.USHORT, w.USHORT, c.POINTER(w.USHORT), c.POINTER(w.ULONG), win.PTR, win.PTR, w.ULONG)
    decoded = []
    try:
        if not win.hid.HidD_GetPreparsedData(handle, c.byref(prep)):
            raise c.WinError(c.get_last_error())
        for payload in payloads:
            data = bytes.fromhex(payload)
            buf = c.create_string_buffer(data)
            row = {}
            for name, page, usage in (('x', 1, 0x30), ('y', 1, 0x31), ('wheel', 1, 0x38), ('pan', 12, 0x238)):
                value = w.LONG()
                status = win.hid.HidP_GetScaledUsageValue(0, page, 0, usage, c.byref(value), prep, buf, len(data))
                if status != 0x110000:
                    raise ValueError(f'HidP_GetScaledUsageValue({name}) status 0x{status & 0xffffffff:08x}')
                row[name] = value.value
            buttons = (w.USHORT * 8)()
            count = w.ULONG(8)
            status = win.hid.HidP_GetUsages(0, 9, 0, buttons, c.byref(count), prep, buf, len(data))
            if status != 0x110000:
                raise ValueError(f'HidP_GetUsages status 0x{status & 0xffffffff:08x}')
            row['buttons'] = list(buttons[:count.value])
            decoded.append(row)
    finally:
        if prep:
            win.hid.HidD_FreePreparsedData(prep)
        win.kernel.CloseHandle(handle)
    return decoded, interface


def review(folder):
    folder = Path(folder).resolve()
    originals = ('metadata.json', 'events.jsonl', 'summary.json', 'analysis.md', 'usb.pcap',
                 'usb-capture.json', 'usb-events.jsonl', 'usb-summary.json', 'usb-analysis.md')
    before = {name: digest(folder/name) for name in originals}
    raw_review = review_raw(folder)
    raw_rows = [json.loads(s) for s in (folder/'events.jsonl').read_text(encoding='utf-8').splitlines()]
    capture = json.loads((folder/'usb-capture.json').read_text(encoding='utf-8'))
    metadata = json.loads((folder/'metadata.json').read_text(encoding='utf-8'))
    saved_summary = json.loads((folder/'usb-summary.json').read_text(encoding='utf-8'))
    usb_rows = list(records(folder/'usb.pcap'))
    saved_rows = [json.loads(s) for s in (folder/'usb-events.jsonl').read_text(encoding='utf-8').splitlines()]
    usb_mismatches = []
    if len(usb_rows) != len(saved_rows):
        usb_mismatches.append('USB decoded record count differs')
    for row, saved in zip(usb_rows, saved_rows):
        if any(row[key] != saved.get(key) for key in row):
            usb_mismatches.append(row['record'])
    phases = [(r['seconds'], r['phase']) for r in raw_rows if r['kind'] == 'phase']
    phase_times = [t for t, _ in phases]
    reports, other = [], []
    for row in usb_rows:
        row['seconds'] = row['epoch'] - capture['epoch_minus_session_seconds']
        index = bisect_right(phase_times, row['seconds']) - 1
        row['phase'] = phases[index][1] if index >= 0 else 'initializing'
        if (row['bus'], row['device']) != (capture['target']['bus'], capture['target']['address']):
            other.append(row['record'])
        if row['transfer'] == 1 and row['completion'] and not row['status'] and row['direction'] == 'IN' and row['payload_bytes']:
            reports.append(row)
    expected = [r for r in reports if r['payload_bytes'] == 8 and r['payload_hex'].startswith('01')]
    parsed, interface = parse_hid([r['payload_hex'] for r in expected], metadata)
    layout_errors = []
    last_buttons = set()
    decoded_reports = []
    for usb, hid in zip(expected, parsed):
        data = bytes.fromhex(usb['payload_hex'])
        report_id, mask, x, y, wheel, pan = struct.unpack('<BBhhbb', data)
        model = dict(x=x, y=y, wheel=wheel, pan=pan, buttons=[i+1 for i in range(8) if mask & (1 << i)])
        if model != hid:
            layout_errors.append(usb['record'])
        current = set(hid['buttons'])
        flags = 0
        for button in range(1, 6):
            if button in current-last_buttons:
                flags |= 1 << (2*(button-1))
            if button in last_buttons-current:
                flags |= 2 << (2*(button-1))
        if hid['wheel']:
            flags |= 0x400
        if hid['pan']:
            flags |= 0x800
        labels = []
        if 1 in current-last_buttons:
            labels.append('左ボタン押下')
        if 1 in last_buttons-current:
            labels.append('左ボタン解放')
        if hid['x'] or hid['y']:
            labels.append(f"移動 X={hid['x']:+d}, Y={hid['y']:+d}")
        if hid['wheel'] or hid['pan']:
            labels.append('ホイール')
        decoded_reports.append(dict(usb, hid=hid, raw_expected_flags=flags, interpretation=' / '.join(labels) or '状態'))
        last_buttons = current
    virtual = [r for r in raw_rows if r['kind'] == 'mouse' and r.get('source') == 'elecom_virtual']
    correspondence_errors, delays, boundary_differences = [], [], []
    if len(virtual) != len(decoded_reports):
        correspondence_errors.append('Report count differs; ordinal matching is not reliable')
    else:
        for usb, raw in zip(decoded_reports, virtual):
            hid = usb['hid']
            signed_wheel = struct.unpack('<h', struct.pack('<H', raw['button_data']))[0]
            equal = (hid['x'], hid['y'], usb['raw_expected_flags'], 120*(hid['wheel'] or hid['pan'])) == (
                raw['x'], raw['y'], raw['button_flags'], signed_wheel)
            delay = raw['seconds']-usb['seconds']
            if not equal or not -.002 <= delay <= .05:
                correspondence_errors.append(dict(record=usb['record'], raw_seconds=raw['seconds'], delay=delay, equal=equal))
            usb['raw_input_seconds'] = raw['seconds']
            usb['raw_input_delay_ms'] = round(delay*1000, 6)
            delays.append(delay*1000)
            if usb['phase'] != raw['phase']:
                boundary_differences.append(dict(record=usb['record'], usb_phase=usb['phase'], raw_phase=raw['phase'], delay_ms=delay*1000))
    issues = list(saved_summary['errors'])
    if usb_mismatches or layout_errors or correspondence_errors or other or raw_review['decoder_mismatches'] or raw_review['packet_mismatches']:
        issues.append('Cross-check discrepancies: see detailed fields')
    if before['usb.pcap'] != saved_summary['pcap_sha256']:
        issues.append('PCAP hash differs from capture-time summary')
    dpi = [r for r in decoded_reports if r['phase'] == 'dpi']
    result = dict(schema=1, reviewed_utc=datetime.now(timezone.utc).isoformat(), session=str(folder),
                  source_sha256=before, pcap_records=len(usb_rows), input_reports=len(reports),
                  report_ids=dict(Counter(r['payload_hex'][:2] for r in reports)),
                  endpoint_counts=dict(Counter(f"0x{r['endpoint']:02x}" for r in reports)),
                  control_records=sum(r['transfer'] == 2 for r in usb_rows),
                  decoded_mouse_reports=len(decoded_reports), unknown_input_reports=len(reports)-len(decoded_reports),
                  usb_redecode_mismatches=usb_mismatches, layout_mismatches=layout_errors,
                  raw_input_correspondence_mismatches=correspondence_errors, outside_target_records=other,
                  raw_input_events=raw_review['events'], raw_input_virtual_mouse_reports=len(virtual),
                  raw_input_decoder_mismatches=raw_review['decoder_mismatches'], raw_input_packet_mismatches=raw_review['packet_mismatches'],
                  raw_input_delay_ms=dict(min=min(delays), median=statistics.median(delays), max=max(delays)) if delays else None,
                  phase_boundary_differences=boundary_differences, hid_parser_interface=interface,
                  hid_parser_uses_current_cached_metadata=True, capabilities_match_capture=True,
                  dpi_reports=dpi, issues=issues)
    with (folder/'usb-hid-decoded.jsonl').open('w', encoding='utf-8') as stream:
        for row in decoded_reports:
            stream.write(json.dumps(row, ensure_ascii=False)+'\n')
    result['originals_unchanged'] = all(digest(folder/name) == value for name, value in before.items())
    if not result['originals_unchanged']:
        raise RuntimeError('Original capture files changed during analysis')
    (folder/'usb-review.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('session', type=Path)
    result = review(parser.parse_args().session)
    print(json.dumps({key: value for key, value in result.items() if key not in ('dpi_reports', 'source_sha256', 'hid_parser_interface')}, ensure_ascii=False, indent=2))
