"""Recheck saved payloads without modifying the original capture files."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import struct

from observer_data import SOURCE_LABELS, classify_source, control_message, control_observation, count_input, decode_payload
from observer_distance import distance_comparison, distance_report


def review(folder):
    folder = Path(folder).resolve()
    phases, sources, bursts, active_burst, mismatches = {}, {}, {}, {}, []
    kinds = Counter()
    payloads = Counter()
    total = 0
    session = {}
    packet_mismatches = []
    motion_bursts = []
    active_motion = {}
    with (folder / 'events.jsonl').open(encoding='utf-8') as stream:
        for number, line in enumerate(stream, 1):
            row = json.loads(line)
            kinds[row['kind']] += 1
            if row['kind'] == 'session':
                session = row
            if row['kind'] == 'phase':
                phases.setdefault(row['phase'], Counter())
            if row['kind'] not in ('mouse', 'hid'):
                continue
            total += 1
            if row['kind'] == 'mouse':
                decoded, = decode_payload(0, bytes.fromhex(row['payload_hex']))
                for key in ('mode', 'button_flags', 'button_data', 'raw_buttons', 'x', 'y', 'extra'):
                    if decoded[key] != row[key]:
                        mismatches.append(dict(line=number, field=key))
                payloads[row['payload_hex']] += 1
                if 'rawinput_hex' in row:
                    packet = bytes.fromhex(row['rawinput_hex'])
                    kind, size = struct.unpack_from('<II', packet)
                    if (kind != 0 or size != len(packet) or
                            packet[row['rawinput_header_bytes']:].hex() != row['payload_hex']):
                        packet_mismatches.append(number)
            phase = row['phase']
            source = row.get('source') or classify_source(row.get('path', '')) or 'unknown'
            count_input(phases.setdefault(phase, Counter()), row)
            count_input(sources.setdefault(phase, {}).setdefault(source, Counter()), row)
            if row['kind'] == 'mouse' and (row['x'] or row['y']):
                previous_motion = active_motion.get(source)
                if previous_motion is None or row['seconds'] - previous_motion['end'] > .3:
                    previous_motion = dict(source=source, start=row['seconds'], end=row['seconds'],
                                           x=0, y=0, count=0, phases={})
                    active_motion[source] = previous_motion
                    motion_bursts.append(previous_motion)
                previous_motion['end'] = row['seconds']
                previous_motion['x'] += row['x']
                previous_motion['y'] += row['y']
                previous_motion['count'] += 1
                portion = previous_motion['phases'].setdefault(phase, dict(x=0, y=0, count=0))
                portion['x'] += row['x']
                portion['y'] += row['y']
                portion['count'] += 1
            key = (phase, source, row['kind'])
            previous = active_burst.get(key)
            if previous is None or row['seconds'] - previous['end'] > .5:
                previous = dict(phase=phase, source=source, kind=row['kind'], start=row['seconds'], end=row['seconds'], count=0)
                bursts.setdefault(phase, []).append(previous)
                active_burst[key] = previous
            previous['end'] = row['seconds']
            previous['count'] += 1
    hashes = {name: hashlib.sha256((folder/name).read_bytes()).hexdigest()
              for name in ('events.jsonl', 'metadata.json', 'summary.json', 'analysis.md') if (folder/name).is_file()}
    result = dict(session_utc=session.get('utc'), schema=session.get('schema'), events=total,
                  event_kinds=dict(kinds), phases=phases, phase_sources=sources, bursts=bursts,
                  mouse_unique_payloads=dict(payloads), decoder_mismatches=mismatches,
                  packet_mismatches=packet_mismatches, motion_bursts=motion_bursts,
                  distance_comparison=distance_comparison(sources) if session.get('test_mode') == 'distance' else None,
                  control_observation=control_observation(phases), input_sha256=hashes)
    lines = ['# 保存ログの再解析', '', f'対象: {folder.name}', '',
             control_message(result['control_observation']), '',
             '| 区間 | マウス通知 | 移動 | ボタン変化 | ホイール | 全ゼロ | HID |',
             '| --- | ---: | ---: | ---: | ---: | ---: | ---: |']
    for phase, count in phases.items():
        values = [str(count.get(k, 0)) for k in ('mouse', 'motion', 'button_transitions', 'wheel', 'zero_payload', 'hid')]
        lines.append('| ' + phase + ' | ' + ' | '.join(values) + ' |')
    lines += ['', f'元バイトからの再デコードと保存済みフィールドの不一致: {len(mismatches)}件。', '',
              '## DPI区間の通知時刻', '',
              '同じ経路・種類の通知を、間隔0.5秒以下で便宜的にまとめたもの。押下・解放の回数を意味しない。', '',
              '| 開始秒 | 終了秒 | 経路 | 種類 | 件数 |', '| ---: | ---: | --- | --- | ---: |']
    for burst in sorted(bursts.get('dpi', []), key=lambda b: b['start']):
        lines.append(f"| {burst['start']:.6f} | {burst['end']:.6f} | {SOURCE_LABELS.get(burst['source'], burst['source'])} | {burst['kind']} | {burst['count']} |")
    lines += ['', '## 解釈', '',
              'DPI区間の通知件数だけでは、DPIボタンの押下・解放の識別やF24への割り当て可能性は判断できない。',
              '通常操作区間で移動とホイールが見えていなければ、DPIの無信号を評価する前に観測経路を検証する必要がある。']
    if result['distance_comparison'] is not None:
        lines += ['', *distance_report(result['distance_comparison'], SOURCE_LABELS), '',
                  '## 区間をまたぐ移動の確認', '',
                  '0.3秒以内の間隔で届いた移動を、区間名にかかわらず便宜的にまとめたもの。物理的に同じ操作だった証明ではない。', '',
                  '| 開始秒 | 終了秒 | 経路 | 正味X | 含む区間 |',
                  '| ---: | ---: | --- | ---: | --- |']
        for burst in motion_bursts:
            if len(burst['phases']) > 1:
                lines.append(f"| {burst['start']:.6f} | {burst['end']:.6f} | {SOURCE_LABELS.get(burst['source'], burst['source'])} | {burst['x']} | {', '.join(burst['phases'])} |")
    if session.get('schema') == 1:
        lines += ['', 'この旧版GUIはVID_056E&PID_013Dの経路だけを保存しており、ELECOMの仮想マウス出力を除外していた。',
                  '2026-09-11の別途の読み取り調査で、このPCにHID\\ELCVIRTUALBUSのマウスが存在することを確認した。',
                  'メーカーのフィルターが入力を仮想経路へ送る可能性はあるが、このログには仮想出力がないため因果関係は未確認。',
                  '元のanalysis.mdの「対照区間でマウス入力を受信」は通知件数だけによる判定で、移動・ホイールの確認には不十分だった。',
                  'GUI v2では受信機とELECOM仮想出力を別々に保存し、全ゼロ通知を集計し、移動とホイールで対照試験を評価する。',
                  '元ログを保全したまま、新しい版を再起動して再測定する必要がある。']
    lines += ['', 'Raw Inputの元バイトはPCが提供したデータであり、USBパケットやCPU命令列ではない。',
              'アセンブリの参照画面は保存済みPC側DLLの静的解析。本体ファームウェアの解析や実行トレースとは別である。',
              '', '## 保全', '', '元の4ファイルは変更せず、review.jsonにSHA-256を記録した。',
              '', '構造体と取得APIの確認資料:',
              '- [Microsoft RAWMOUSE](https://learn.microsoft.com/en-us/windows/win32/api/winuser/ns-winuser-rawmouse)',
              '- [Microsoft GetRawInputData](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-getrawinputdata)']
    (folder / 'review.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    (folder / 'review.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('folder', type=Path)
    args = parser.parse_args()
    result = review(args.folder)
    print(json.dumps(dict(events=result['events'], control=result['control_observation'], mismatches=len(result['decoder_mismatches'])), ensure_ascii=True))
