"""Offline LINKTYPE_USBPCAP decoder. Original PCAP and Raw Input logs stay intact."""
from bisect import bisect_right
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
import struct

PACKET = struct.Struct('<HQIHBHHBBI')


def records(path):
    with Path(path).open('rb') as file:
        header = file.read(24)
        if len(header) != 24:
            raise ValueError('PCAP global header is missing or truncated')
        magic, major, minor, _, _, snaplen, linktype = struct.unpack('<IHHIIII', header)
        if magic != 0xa1b2c3d4 or (major, minor) != (2, 4) or linktype != 249:
            raise ValueError('Expected little-endian microsecond USBPcap PCAP (linktype 249)')
        if not 27 <= snaplen <= 16*1024*1024:
            raise ValueError('Invalid PCAP snaplen')
        number = 0
        while True:
            offset = file.tell()
            frame = file.read(16)
            if not frame:
                return
            if len(frame) != 16:
                raise ValueError(f'Truncated PCAP record header at {offset}')
            sec, usec, saved, original = struct.unpack('<IIII', frame)
            if usec >= 1000000 or saved > snaplen or saved > original:
                raise ValueError(f'Invalid PCAP record length/timestamp at {offset}')
            data = file.read(saved)
            if len(data) != saved:
                raise ValueError(f'Truncated PCAP record at {offset}')
            if len(data) < PACKET.size:
                raise ValueError(f'Truncated USBPcap header at {offset}')
            length, irp, status, function, info, bus, device, endpoint, transfer, payload_len = PACKET.unpack_from(data)
            if not PACKET.size <= length <= len(data) or (transfer == 2 and length < 28):
                raise ValueError(f'Invalid USBPcap header length at {offset}')
            if saved != original or payload_len != len(data)-length:
                raise ValueError(f'Truncated/inconsistent USB payload at {offset}')
            number += 1
            yield dict(record=number, file_offset=offset, epoch=sec+usec/1e6,
                       irp_id=f'{irp:016x}', status=status, function=function, info=info,
                       bus=bus, device=device, endpoint=endpoint, transfer=transfer,
                       completion=bool(info & 1), direction='IN' if endpoint & 0x80 else 'OUT',
                       payload_hex=data[length:].hex(), payload_bytes=payload_len,
                       stage=data[27] if transfer == 2 else None)


def setup_request(payload):
    data = bytes.fromhex(payload)
    if len(data) < 8:
        raise ValueError('Control SETUP packet has fewer than 8 bytes')
    bm, request, value, index, length = struct.unpack_from('<BBHHH', data)
    result = dict(bmRequestType=bm, bRequest=request, wValue=value, wIndex=index, wLength=length)
    if bm & 0x60 == 0x20 and request in (1, 9):
        result.update(hid_request='GET_REPORT' if request == 1 else 'SET_REPORT',
                      report_type=value >> 8, report_id=value & 255)
    return result


def analyze_usb(folder):
    folder = Path(folder)
    capture = json.loads((folder / 'usb-capture.json').read_text(encoding='utf-8'))
    phases = []
    with (folder / 'events.jsonl').open(encoding='utf-8') as file:
        for line in file:
            row = json.loads(line)
            if row['kind'] in ('phase', 'stop'):
                phases.append((row['seconds'], row['phase'] if row['kind'] == 'phase' else 'stopped'))
    phases.sort()
    times = [t for t, _ in phases]
    counts, endpoints = defaultdict(Counter), Counter()
    phase_seconds = {}
    for i, (start, phase) in enumerate(phases):
        if phase != 'stopped':
            counts[phase]  # Preserve zero-event phases in the result table.
            end = phases[i+1][0] if i+1 < len(phases) else capture.get('stopped_session_seconds', start)
            phase_seconds[phase] = round(max(0, end-start), 3)
    samples, pending = defaultdict(Counter), {}
    errors, control_examples = [], []
    total, outside, failed = 0, 0, 0
    if capture.get('error'):
        errors.append('Capture error: ' + capture['error'])
    if abs(capture.get('wall_clock_drift_seconds', 0)) > .05:
        errors.append('Wall-clock drift exceeds 50ms; phase alignment is uncertain')
    target = capture['target']
    path = folder / 'usb.pcap'
    if 'epoch_minus_session_seconds' not in capture:
        errors.append('Capture start/time anchor was not established')
    with (folder / 'usb-events.jsonl').open('w', encoding='utf-8') as output:
        try:
            for row in records(path):
                total += 1
                if (row['bus'], row['device']) != (target['bus'], target['address']):
                    outside += 1
                    continue
                seconds = row['epoch'] - capture.get('epoch_minus_session_seconds', 0)
                i = bisect_right(times, seconds) - 1
                phase = phases[i][1] if i >= 0 else 'initializing'
                row.update(seconds=round(seconds, 6), phase=phase)
                counter = counts[phase]
                counter['urb_records'] += 1
                if row['completion'] and row['status']:
                    counter['failed_completions'] += 1
                    failed += 1
                if row['transfer'] == 1 and row['completion'] and row['direction'] == 'IN' and row['status'] == 0 and row['payload_bytes']:
                    counter['interrupt_in_reports'] += 1
                    ep = f"0x{row['endpoint']:02x}"
                    endpoints[ep] += 1
                    counter['endpoint_' + ep] += 1
                    sample_key = (phase, ep)
                    signature = row['payload_hex']
                    if signature in samples[sample_key] or len(samples[sample_key]) < 256:
                        samples[sample_key][signature] += 1
                    else:
                        counter['sample_variants_omitted'] += 1
                if row['transfer'] == 2:
                    key = row['irp_id']
                    if row['stage'] == 0:
                        setup = setup_request(row['payload_hex'])
                        row['setup'] = setup
                        if len(pending) >= 4096:
                            raise ValueError('Too many outstanding control requests')
                        pending[key] = setup
                        counter['control_setup'] += 1
                    elif row['stage'] == 3:
                        row['setup'] = pending.pop(key, None)
                        counter['control_complete'] += 1
                        if row['setup'] is None:
                            counter['control_setup_not_in_capture'] += 1
                    if len(control_examples) < 100:
                        control_examples.append(row.copy())
                output.write(json.dumps(row, ensure_ascii=False) + '\n')
        except (OSError, ValueError) as exc:
            errors.append(str(exc))
    if outside:
        errors.append(f'{outside} records did not match the receiver bus/address')
    pcap_hash = None
    if path.is_file():
        with path.open('rb') as file:
            pcap_hash = hashlib.file_digest(file, 'sha256').hexdigest()
    summary = dict(schema=1, target=target, total_records=total, outside_target_records=outside,
                   failed_completions=failed, errors=errors,
                   pcap_sha256=pcap_hash,
                   phases={p: dict(n) for p, n in counts.items()}, endpoints=dict(endpoints),
                   phase_seconds=phase_seconds,
                   samples=[dict(phase=p, endpoint=ep, variants=[dict(payload_hex=h, count=n) for h, n in c.most_common(20)])
                            for (p, ep), c in samples.items()],
                   control_examples=control_examples, capture=capture,
                   physical_dpi_action_verified=False,
                   limitation='USB URB observation; no wireless capture, firmware dump or instruction trace. Capture drops cannot be counted by this driver interface.')
    (folder / 'usb-summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding='utf-8')
    lines = ['# USB通信の観測結果', '',
             f"対象: 056E:013D · {target['capture_device']} · アドレス {target['address']}",
             f'PCAPレコード数: {total} / 対象外: {outside} / エラー完了: {failed}', '',
             '| 区間 | 秒 | URBレコード | 成功した割り込みINレポート | 制御要求 | 制御完了 |',
             '| --- | ---: | ---: | ---: | ---: | ---: |']
    for _, phase in [(0, 'initializing'), *phases]:
        if phase in counts:
            n = counts[phase]
            lines.append('| ' + phase + f' | {phase_seconds.get(phase, "—")} | ' + ' | '.join(str(n.get(k, 0)) for k in ('urb_records', 'interrupt_in_reports', 'control_setup', 'control_complete')) + ' |')
    lines += ['', 'URBの要求と完了は別レコードです。割り込みINは成功したデータ付き完了だけを数えています。']
    dpi_present = any(p == 'dpi' for _, p in phases)
    if errors:
        lines += ['', '記録・解析に問題があるため、無信号を根拠にした判定はできません。', *['- ' + e for e in errors]]
    elif dpi_present:
        control = counts.get('control', {}).get('interrupt_in_reports', 0)
        dpi = counts.get('dpi', {})
        if not control:
            lines += ['', '通常操作区間のUSB入力が未確認です。DPI通知の有無は判定できません。']
        elif not dpi.get('urb_records', 0):
            lines += ['', '通常操作のUSB入力は確認できましたが、DPI案内区間ではこの受信機のURBレコードを観測していません。',
                      'その区間で長押しによるLED切り替えが成立したか、LEDメモと合わせて確認してください。']
        else:
            lines += ['', 'DPI案内区間にUSB通信があります。下記バイト列を通常操作・静止区間と比較します。通信の存在だけではDPI通知とは断定できません。']
        if phase_seconds.get('dpi', 0) < 19:
            lines += ['', 'DPI区間の記録が19秒未満です。案内途中で終了した可能性があるため、通常の50秒テストとしての判定は保留します。']
    for sample in summary['samples']:
        if sample['phase'] in ('baseline', 'dpi', 'after'):
            lines += ['', f"区間 {sample['phase']} / エンドポイント {sample['endpoint']} の主なバイト列:"]
            lines.extend(f"- {v['payload_hex']}（{v['count']}件）" for v in sample['variants'])
    lines += ['', '詳細: usb.pcap / usb-events.jsonl / usb-summary.json / usb-capture.json',
              'PCAPへの記述子の追加はしていません。接続時の機器記述子はusb-capture.jsonに別保存しています。',
              'マウスの設定書き込みは行っていません。制御要求があれば、OSや既存アプリが発行した通信です。',
              'USBPcapはWindowsのUSB要求を観測します。無線通信やマウス内部の命令実行は含みません。',
              'ドライバーの取りこぼし数は取得できません。無信号は本体の書き換え不可を証明しません。',
              '[USBPcap公式フォーマット](https://desowin.org/usbpcap/captureformat.html)']
    (folder / 'usb-analysis.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')
    return summary


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument('session', type=Path)
    print(json.dumps(analyze_usb(parser.parse_args().session), ensure_ascii=False, indent=2))
