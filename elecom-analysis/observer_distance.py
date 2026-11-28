"""Compare three equal-distance strokes. These are observed counts, not firmware DPI."""

DISTANCE_MM = 50.0
DISTANCE_GUIDE = (
    ('distance_prepare', 10, 'USB-C充電ケーブルを外し、5cmの目印の開始位置へマウスを置いて待ってください。無線受信機は接続したままにします。'),
    ('distance_a', 10, 'A・変更前：右へ5cm、一度だけゆっくり動かしてください。着いたら静止し、この区間では戻さないでください。'),
    ('toggle_b', 8, 'DPIスイッチ⑩を長押しし、LEDが点滅したら離してください。点滅1回＝1000 DPI、2回＝2000 DPI。区間の終わりまで反応がなくても離し、未確認として記録してください。'),
    ('reset_b', 7, 'マウスを持ち上げて開始位置へ戻し、机に置いて待ってください。DPIボタンは押さないでください。'),
    ('distance_b', 10, 'B・長押しした後：右へ同じ5cm、一度だけ動かしてください。着いたら静止し、戻さないでください。'),
    ('toggle_a', 8, 'DPIスイッチ⑩をもう1回長押しし、LEDが点滅したら離してください。正常に切り替われば最初の設定へ戻ります。反応がなくても区間終了時には離してください。'),
    ('reset_a', 7, 'マウスを持ち上げて開始位置へ戻し、机に置いて待ってください。次が最後の測定です。'),
    ('distance_a2', 10, 'A2・戻した後：右へ同じ5cm、一度だけ動かしてください。着いたら静止してください。'),
    ('after', 5, 'そのまま待ってください。3回の移動カウントを比較して保存します。'),
)


def distance_comparison(phase_sources, distance_mm=DISTANCE_MM):
    result = dict(distance_mm=distance_mm, sources={}, physical_distance_verified=False,
                  physical_button_action_verified=False,
                  limitation='机上の同じ距離を動かした前提での比較。メーカー仮想出力はPC側の加工を含む可能性があり、本体DPIの直接測定ではありません。')
    phases = ('distance_a', 'distance_b', 'distance_a2')
    following_phases = {'distance_a': 'toggle_b', 'distance_b': 'toggle_a', 'distance_a2': 'after'}
    names = set().union(*(phase_sources.get(p, {}).keys() for p in phases))
    for source in sorted(names):
        strokes = []
        issues = []
        for phase in phases:
            c = phase_sources.get(phase, {}).get(source, {})
            net = abs(c.get('sum_x', 0))
            total = c.get('abs_x', 0)
            stroke = dict(phase=phase, x=c.get('sum_x', 0), y=c.get('sum_y', 0),
                          abs_x=total, motion=c.get('motion', 0),
                          observed_counts_per_inch=round(net * 25.4 / distance_mm, 1))
            strokes.append(stroke)
            if net < 100 or stroke['motion'] < 3:
                issues.append(phase + ': 移動が不足または全ゼロ')
            if c.get('absolute_motion', 0):
                issues.append(phase + ': 絶対座標のため比較対象外')
            if total and net / total < .9:
                issues.append(phase + ': 測定中に戻す動きが混入')
            if net and abs(stroke['y']) / net > .2:
                issues.append(phase + ': 上下方向のずれが大きい')
            if c.get('button_transitions', 0) or c.get('wheel', 0):
                issues.append(phase + ': クリック・ホイール操作が混入')
            following = phase_sources.get(following_phases[phase], {}).get(source, {})
            last = c.get('motion_last_seconds')
            first_after = following.get('motion_first_seconds')
            # Flag substantial motion continuing across the fixed time boundary.
            # Never silently move it into the sample: the physical action is unknown.
            if (last is not None and first_after is not None and
                    0 <= first_after - last <= .15 and
                    following.get('abs_x', 0) >= max(25, net * .05)):
                issues.append(phase + ': 測定終了後も移動が連続し、次区間へ分割された可能性')
        ratios = {}
        status = 'inconclusive'
        a, b, a2 = (abs(s['x']) for s in strokes)
        if a and a2:
            ratios = dict(b_over_a=round(b / a, 4), a2_over_a=round(a2 / a, 4))
        if not issues and ratios:
            if not .85 <= a2 / a <= 1.15:
                issues.append('最初と戻した後の移動量が15%以上異なるため、距離・切り替えの再現性が不足')
            elif .4 <= b / a <= .6 or 1.6 <= b / a <= 2.4:
                status = 'two_level_change_observed'
            elif .85 <= b / a <= 1.15:
                status = 'no_clear_change'
            else:
                status = 'other_change_observed'
        result['sources'][source] = dict(status=status, strokes=strokes, ratios=ratios, issues=issues)
    return result


def distance_report(result, labels):
    lines = ['## 同じ5cmを動かしたときの比較', '',
             '| 経路 | A：変更前 | B：1回目の操作後 | A2：2回目の操作後 | B/A | A2/A |',
             '| --- | ---: | ---: | ---: | ---: | ---: |']
    messages = {
        'two_level_change_observed': '約2倍または半分への変化と、元の水準への復帰を観測。DPI切り替えの説明と整合します。',
        'no_clear_change': '同じ距離を動かした前提では、明確なカウント変化を確認できません。ボタンの反応・LED・メーカー処理の切り分けが必要です。',
        'other_change_observed': 'カウントは変化していますが、想定される約2倍・半分の範囲ではありません。',
        'inconclusive': '比較条件を満たさず、判定できません。',
    }
    for source, info in result['sources'].items():
        values = [str(abs(s['x'])) for s in info['strokes']]
        ratios = info['ratios']
        lines.append('| ' + labels.get(source, source) + ' | ' + ' | '.join(values) + f" | {ratios.get('b_over_a', '—')} | {ratios.get('a2_over_a', '—')} |")
    if not result['sources']:
        lines += ['', '測定区間の入力がなく、比較できません。']
    for source, info in result['sources'].items():
        lines += ['', labels.get(source, source) + ': ' + messages[info['status']]]
        lines += ['- ' + issue for issue in info['issues']]
    lines += ['', '数値は左右方向の正味カウント。同じ経路内で比較し、受信機と仮想出力は合算しません。',
              '倍率の許容幅は手動測定の目安であり、統計的な信頼区間ではありません。',
              '区間終了後も大きな移動が連続する場合は、測定が途中で分割された可能性があるため判定を保留します。',
              result['limitation'],
              'マウスを5cm動かした事実や、ボタンを押せた事実はソフトウェアから自動確認できません。']
    return lines
