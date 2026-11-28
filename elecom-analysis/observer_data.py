"""Raw Input decoding and on-disk sessions; no OS or device writes."""
from collections import Counter
from datetime import datetime, timezone
import json
from pathlib import Path
import struct
import time
from observer_distance import DISTANCE_MM, distance_comparison, distance_report

BUTTON_NAMES = ((1, '左↓'), (2, '左↑'), (4, '右↓'), (8, '右↑'),
                (16, '中央↓'), (32, '中央↑'), (64, '戻る↓'), (128, '戻る↑'),
                (256, '進む↓'), (512, '進む↑'))

SOURCE_LABELS = {'receiver': '受信機', 'elecom_virtual': 'ELECOM仮想出力', 'unknown': '経路不明'}


def classify_source(path, raw_type=None):
    if raw_type == 1:
        return None
    path = path.lower().replace('\\', '#')
    if 'vid_056e&pid_013d' in path:
        return 'receiver'
    if 'hid#elcvirtualbus#' in path:
        return 'elecom_virtual'
    return None


def count_input(count, row):
    kind = row['kind']
    count[kind] += 1
    if kind == 'mouse':
        count['sum_x'] += row['x']
        count['sum_y'] += row['y']
        count['abs_x'] += abs(row['x'])
        count['abs_y'] += abs(row['y'])
        if row.get('mode', 0) & 1:
            count['absolute_motion'] += 1
        if row['x'] or row['y']:
            count['motion'] += 1
            if 'seconds' in row:
                count.setdefault('motion_first_seconds', row['seconds'])
                count['motion_last_seconds'] = row['seconds']
        if row['button_flags'] & 0x3ff:
            count['button_transitions'] += 1
        if row['button_flags'] & 0xc00:
            count['wheel'] += 1
        if row.get('payload_hex') and not any(bytes.fromhex(row['payload_hex'])):
            count['zero_payload'] += 1


def control_observation(phases):
    """Packet count alone is not a successful movement/wheel control test."""
    if 'control' not in phases:
        return dict(status='not_requested', motion=0, wheel=0, mouse=0, zero_payload=0)
    control = phases['control']
    result = {key: control.get(key, 0) for key in ('motion', 'wheel', 'mouse', 'zero_payload')}
    if result['motion'] and result['wheel']:
        result['status'] = 'motion_and_wheel_observed'
    elif result['motion'] or result['wheel']:
        result['status'] = 'partial'
    else:
        result['status'] = 'unverified'
    return result


def control_message(result):
    status = result['status']
    if status == 'not_requested':
        return '通常操作の対照区間がない記録です。距離比較モードの結果は別に集計します。'
    if status == 'motion_and_wheel_observed':
        return '通常操作区間で移動とホイールを確認。どの経路に届いたかは経路別集計を参照してください。'
    if status == 'partial':
        return '通常操作区間で移動・ホイールの片方だけを確認。対照試験は一部のみ成立しています。'
    return '通常操作区間で移動・ホイールを確認できません。通知件数があっても対照試験は未成立で、DPI信号の有無を判定できません。'


def decode_payload(raw_type, payload):
    if raw_type == 0:
        if len(payload) < 24:
            raise ValueError('RAWMOUSEが24バイト未満')
        mode = struct.unpack_from('<H', payload)[0]
        flags, data, raw, x, y, extra = struct.unpack_from('<HHIiiI', payload, 4)
        wheel = struct.unpack('<h', struct.pack('<H', data))[0]
        labels = [label for flag, label in BUTTON_NAMES if flags & flag]
        if flags & 0x400:
            labels.append(f'縦ホイール {wheel:+}')
        if flags & 0x800:
            labels.append(f'横ホイール {wheel:+}')
        if not labels:
            labels.append(f'移動 x={x:+}, y={y:+}' if x or y else 'マウス状態')
        return [dict(kind='mouse', mode=mode, button_flags=flags, button_data=data,
                     raw_buttons=raw, x=x, y=y, extra=extra,
                     payload_hex=payload.hex(), detail=' / '.join(labels))]
    if raw_type == 2:
        if len(payload) < 8:
            raise ValueError('RAWHIDヘッダーが8バイト未満')
        size, count = struct.unpack_from('<II', payload)
        if not size or size * count > len(payload) - 8:
            raise ValueError('RAWHIDのサイズまたは個数が不正')
        return [dict(kind='hid', report_size=size, batch_count=count, batch_index=i,
                     report_hex=payload[8+i*size:8+(i+1)*size].hex(),
                     detail=payload[8+i*size:8+(i+1)*size].hex(' ')) for i in range(count)]
    return []  # Keyboards are never recorded.


def report_diff(previous, current):
    if previous is None:
        return '初回'
    before, after = bytes.fromhex(previous), bytes.fromhex(current)
    changed = [f'{i}: {a:02x}→{b:02x}' for i, (a, b) in enumerate(zip(before, after)) if a != b]
    if len(before) != len(after):
        changed.append(f'長さ {len(before)}→{len(after)}')
    return ', '.join(changed) or '変化なし'


class SessionLog:
    """One worker owns this writer. Every accepted event is written before display."""
    def __init__(self, base, test_mode='free'):
        base = Path(base)
        base.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime('%Y%m%d-%H%M%S-%f')
        self.folder = base / stamp
        self.folder.mkdir()
        self.file = (self.folder / 'events.jsonl').open('x', encoding='utf-8', buffering=65536)
        self.started = time.perf_counter()
        self.phase = 'initializing'
        self.test_mode = test_mode
        self.counts = Counter()
        self.phases = {}
        self.phase_sources = {}
        self.last_reports = {}
        self.unique_reports = Counter()
        self.events = 0
        self.closed = False
        self.last_flush = self.started
        self.bytes_written = 0
        self.record(dict(kind='session', utc=datetime.now(timezone.utc).isoformat(),
                         target='VID_056E&PID_013D + ELECOM virtual outputs', schema=3,
                         test_mode=test_mode, backend='Windows Raw Input'))

    def elapsed(self):
        return time.perf_counter() - self.started

    def record(self, row):
        row = dict(row)
        row.setdefault('seconds', round(self.elapsed(), 6))
        row.setdefault('phase', self.phase)
        kind = row['kind']
        if kind == 'phase':
            self.phases.setdefault(row['phase'], Counter())
            self.phase_sources.setdefault(row['phase'], {})
        if kind in ('mouse', 'hid'):
            self.events += 1
            phase = self.phases.setdefault(row['phase'], Counter())
            source = row.setdefault('source', classify_source(row.get('path', '')) or 'unknown')
            source_count = self.phase_sources.setdefault(row['phase'], {}).setdefault(source, Counter())
            for count in (self.counts, phase, source_count):
                count_input(count, row)
            if kind == 'hid':
                key = (row['path'], row['report_size'], row['report_hex'][:2])
                row['byte_diff'] = report_diff(self.last_reports.get(key), row['report_hex'])
                self.last_reports[key] = row['report_hex']
                # Bound summary memory; complete reports remain in events.jsonl.
                signature = (row['path'], row['report_hex'])
                if signature in self.unique_reports or len(self.unique_reports) < 1024:
                    self.unique_reports[signature] += 1
        encoded = json.dumps(row, ensure_ascii=False) + '\n'
        self.file.write(encoded)
        self.bytes_written += len(encoded.encode('utf-8'))
        if time.perf_counter() - self.last_flush >= 1:
            self.file.flush()
            self.last_flush = time.perf_counter()
        return row

    def summary(self):
        return dict(elapsed_seconds=round(self.elapsed(), 3), counts=dict(self.counts),
                    test_mode=self.test_mode,
                    phases={p: dict(c) for p, c in self.phases.items()},
                    phase_sources={p: {s: dict(c) for s, c in sources.items()} for p, sources in self.phase_sources.items()},
                    control_observation=control_observation(self.phases),
                    distance_comparison=distance_comparison(self.phase_sources, DISTANCE_MM) if self.test_mode == 'distance' else None,
                    unique_hid_samples=[dict(path=p, report_hex=h, count=n)
                                        for (p, h), n in self.unique_reports.items()],
                    limitation='Raw Input上の観測。USBバス通信やFeature要求の記録ではない。無信号は書き換え不可の証明にならない。',
                    physical_dpi_action_verified=False)

    def close(self, reason):
        if self.closed:
            return
        try:
            self.record(dict(kind='stop', reason=reason))
            summary = self.summary()
            summary['stop_reason'] = reason
            (self.folder / 'summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding='utf-8')
            lines = ['# 観測結果', '', f'終了理由: {reason}', '',
                     '| 区間 | マウス入力 | 移動 | ボタン変化 | ホイール | 全ゼロ | 独自HID等 |',
                     '| --- | ---: | ---: | ---: | ---: | ---: | ---: |']
            for phase, count in self.phases.items():
                values = [str(count.get(k, 0)) for k in ('mouse', 'motion', 'button_transitions', 'wheel', 'zero_payload', 'hid')]
                lines.append('| ' + phase + ' | ' + ' | '.join(values) + ' |')
            lines += ['', control_message(summary['control_observation']), '',
                      '| 区間 | 経路 | マウス入力 | 移動 | ボタン変化 | ホイール | 全ゼロ | HID |',
                      '| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |']
            for phase, sources in self.phase_sources.items():
                for source, count in sources.items():
                    values = [str(count.get(k, 0)) for k in ('mouse', 'motion', 'button_transitions', 'wheel', 'zero_payload', 'hid')]
                    lines.append('| ' + phase + ' | ' + SOURCE_LABELS[source] + ' | ' + ' | '.join(values) + ' |')
            lines += ['', '受信機とELECOM仮想出力は同じ操作が重複する場合があるため、合計件数は物理操作回数ではありません。',
                      'ELECOM仮想出力はメーカーのPC側ドライバーによる出力です。本体からの直接出力やEX-Gだけの入力とは断定できません。',
                      '', '区間名は画面の操作案内です。実際にDPIボタンを押した証明ではありません。',
                      'DPI区間の信号も通常操作や定期通知の可能性があり、繰り返し比較が必要です。',
                      '', summary['limitation'], '', '詳細: events.jsonl / metadata.json / summary.json']
            if summary['distance_comparison'] is not None:
                lines += ['', *distance_report(summary['distance_comparison'], SOURCE_LABELS)]
            (self.folder / 'analysis.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')
        finally:
            self.file.close()
            self.closed = True
