"""Offline input interval analysis. Timing candidates are not diagnoses."""
from collections import defaultdict
import math
import statistics

BIN_EDGES = [0, 5, 10, 20, 30, 50, 80, 120, 200, 500, 1000, math.inf]


def distribution(values):
    if not values:
        return dict(n=0, minimum=None, median=None, p95=None)
    ordered = sorted(values)
    return dict(n=len(values), minimum=round(ordered[0], 3),
                median=round(statistics.median(values), 3),
                p95=round(ordered[max(0, math.ceil(len(ordered)*.95)-1)], 3))


def analyze(events, threshold=20, stream='windows', device='all', control='all',
            include_injected=False, labels=None, start_ms=0, end_ms=math.inf):
    if not math.isfinite(threshold) or not 1 <= threshold <= 200:
        raise ValueError('候補のしきい値は1〜200msです。')
    labels = labels or {}
    groups = defaultdict(list)
    for event in events:
        if event['kind'] == 'marker' or event['stream'] != stream:
            continue
        if device != 'all' and event['device'] != device:
            continue
        if control != 'all' and event['control'] != control:
            continue
        if not include_injected and event.get('injected'):
            continue
        if start_ms <= event['t_ms'] <= end_ms:
            groups[(event['stream'], event['device'], event['control'])].append(event)
    rows, details = [], []
    for (source, dev, key), items in groups.items():
        items.sort(key=lambda e: (e['t_ms'], e['id']))
        held = False
        down_at = last_down = last_up = None
        holds, gaps, cycles = [], [], []
        counts = dict(down=0, up=0, repeat=0, duplicate_down=0, orphan_up=0, wheel=0, candidates=0)
        intentional = suspected = 0
        for event in items:
            action, moment = event['action'], event['t_ms']
            detail = dict(event, dd_ms=None, gap_ms=None, hold_ms=None, reason='',
                          classification=labels.get(str(event['id']), 'unreviewed'))
            if action == 'wheel':
                counts['wheel'] += 1
            elif action == 'down':
                if held:
                    if event['kind'] == 'key':
                        counts['repeat'] += 1
                        detail['reason'] = 'キーリピート'
                    else:
                        counts['duplicate_down'] += 1
                        detail['reason'] = '解放のない重複Down'
                        counts['candidates'] += 1
                else:
                    counts['down'] += 1
                    if last_down is not None:
                        detail['dd_ms'] = round(moment-last_down, 3)
                        cycles.append(detail['dd_ms'])
                    if last_up is not None and last_down is not None:
                        detail['gap_ms'] = round(moment-last_up, 3)
                        gaps.append(detail['gap_ms'])
                    reasons = []
                    if detail['gap_ms'] is not None and detail['gap_ms'] <= threshold:
                        reasons.append('短いUp→Down')
                    if detail['dd_ms'] is not None and detail['dd_ms'] <= threshold:
                        reasons.append('短いDown→Down')
                    if reasons:
                        counts['candidates'] += 1
                        detail['reason'] = ' / '.join(reasons)
                    held = True
                    down_at = last_down = moment
            elif action == 'up':
                counts['up'] += 1
                if held:
                    detail['hold_ms'] = round(moment-down_at, 3)
                    holds.append(detail['hold_ms'])
                    held = False
                    last_up = moment
                else:
                    counts['orphan_up'] += 1
                    detail['reason'] = '対応するDownなし'
            if detail['classification'] == 'intentional':
                intentional += 1
            elif detail['classification'] == 'suspected':
                suspected += 1
            detail['candidate'] = detail['reason'] not in ('', 'キーリピート', '対応するDownなし')
            details.append(detail)
        bins = [sum(left <= value < right for value in gaps) for left, right in zip(BIN_EDGES, BIN_EDGES[1:])]
        rows.append(dict(stream=source, device=dev, device_label=items[0].get('device_label', dev),
                         control=key, kind=items[0]['kind'], **counts, held_at_end=held,
                         holds=distribution(holds), gaps=distribution(gaps), cycles=distribution(cycles),
                         histogram=bins, intentional=intentional, suspected=suspected,
                         thresholds=[dict(ms=ms, count=sum(v <= ms for v in gaps)) for ms in (5, 10, 20, 30, 50, 80, 100)]))
    details.sort(key=lambda e: (e['t_ms'], e['id']))
    rows.sort(key=lambda r: (-r['candidates'], r['device'], r['control']))
    return dict(threshold_ms=threshold, stream=stream, device=device, control=control,
                include_injected=include_injected, start_ms=start_ms,
                end_ms=end_ms if math.isfinite(end_ms) else None,
                rows=rows, details=details,
                totals={key:sum(r[key] for r in rows) for key in ('down','up','repeat','wheel','candidates','duplicate_down','orphan_up')},
                histogram_labels=['0–5','5–10','10–20','20–30','30–50','50–80','80–120','120–200','200–500','500–1000','1000+'],
                limitation='候補は受信間隔による抽出です。意図した連打・二度押しも含み、故障や抑止時間を自動確定するものではありません。')


def validate_import(data):
    if not isinstance(data, dict) or data.get('format') != 'chatter-observer-v1':
        raise ValueError('このアプリのsession.jsonを選んでください。')
    events = data.get('events')
    if not isinstance(events, list) or len(events) > 50000:
        raise ValueError('入力ログは50,000件までです。')
    seen = set()
    previous = -1
    for event in events:
        if not isinstance(event, dict):
            raise ValueError('イベント形式が不正です。')
        number, moment = event.get('id'), event.get('t_ms')
        if type(number) is not int or number != len(seen)+1:
            raise ValueError('イベントIDが不正・重複しています。')
        if type(moment) not in (float, int) or not math.isfinite(moment) or not 0 <= moment <= 86400000 or moment < previous:
            raise ValueError('時刻が不正、または順序が逆転しています。')
        for key in ('control', 'device', 'device_label'):
            if not isinstance(event.get(key), str) or len(event[key]) > 1024:
                raise ValueError('入力名・機器名が不正です。')
        if event.get('stream') not in ('windows', 'raw', 'note') or event.get('kind') not in ('button','key','wheel','marker') or event.get('action') not in ('down','up','wheel','marker'):
            raise ValueError('対象外のイベントです。')
        if 'delta' in event and (type(event['delta']) is not int or not -32768 <= event['delta'] <= 32767):
            raise ValueError('ホイール値が不正です。')
        if event.get('injected') is not None and type(event['injected']) is not bool:
            raise ValueError('注入入力フラグが不正です。')
        seen.add(number)
        previous = moment
    labels = data.get('labels', {})
    valid_ids={str(i) for i in seen}
    if not isinstance(labels, dict) or any(str(k) not in valid_ids or v not in ('intentional','suspected','unreviewed') for k,v in labels.items()):
        raise ValueError('分類データが不正です。')
    if not isinstance(data.get('metadata', {}), dict):
        raise ValueError('記録情報が不正です。')
    duration=data.get('metadata',{}).get('duration_ms',0)
    if type(duration) not in (int,float) or not math.isfinite(duration) or not 0<=duration<=86400000:
        raise ValueError('記録時間が不正です。')
    return data


def demo_session():
    events = []
    def add(t, control, action, kind='button', stream='windows', device='windows', **extra):
        events.append(dict(t_ms=t, control=control, action=action, kind=kind, stream=stream,
                           device=device, device_label='Windows入力' if stream=='windows' else 'デモ EX-G', injected=False, **extra))
    # Normal clicks; a short D-U-D bounce; a long hold with a short release/repress.
    for down, up in [(500,580),(1200,1290),(2000,2040),(2046,2100),(3100,3800),(3807,4000),(4700,4770),(4880,4960)]:
        for stream, device in [('windows','windows'),('raw','demo-exg')]:
            add(down,'LButton','down',stream=stream,device=device)
            add(up,'LButton','up',stream=stream,device=device)
    for down,up in [(800,910),(2200,2300),(4300,4360)]:
        add(down,'XButton1','down');add(up,'XButton1','up')
    add(1000,'F24','down','key');add(1500,'F24','down','key');add(1535,'F24','down','key');add(1800,'F24','up','key')
    add(5600,'RButton','down');add(5604,'RButton','down');add(5700,'RButton','up')
    add(6000,'Wheel','wheel','wheel',delta=120);add(6030,'Wheel','wheel','wheel',delta=120)
    events.sort(key=lambda e:e['t_ms'])
    for i,event in enumerate(events,1):event['id']=i
    return dict(format='chatter-observer-v1', metadata=dict(scenario='demo',note='疑似データ：実機の観測結果ではありません。',duration_ms=6500,keyboard='fkeys'),events=events,labels={})
