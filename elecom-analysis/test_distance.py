import unittest

from observer_distance import DISTANCE_GUIDE, distance_comparison


class DistanceTests(unittest.TestCase):
    def phases(self, counts):
        return {p: {'elecom_virtual': dict(sum_x=x, sum_y=0, abs_x=x, motion=30)}
                for p, x in zip(('distance_a', 'distance_b', 'distance_a2'), counts)}

    def result(self, counts):
        return distance_comparison(self.phases(counts))['sources']['elecom_virtual']

    def test_toggle_and_restore_and_no_change(self):
        self.assertEqual(sum(p[1] for p in DISTANCE_GUIDE), 75)
        for counts in ((3900, 1980, 3930), (1980, 3900, 1990)):
            self.assertEqual(self.result(counts)['status'], 'two_level_change_observed')
        self.assertEqual(self.result((3900, 3920, 3880))['status'], 'no_clear_change')

    def test_missing_input_and_inconsistent_restoration_are_inconclusive(self):
        for counts in ((0, 0, 0), (3900, 1900, 2000), (3900, 0, 3900)):
            self.assertEqual(self.result(counts)['status'], 'inconclusive')

    def test_returns_clicks_and_absolute_coordinates_are_rejected(self):
        for change in (dict(abs_x=12000), dict(button_transitions=1), dict(absolute_motion=10), dict(sum_y=2000)):
            phases = self.phases((3900, 1900, 3900))
            phases['distance_b']['elecom_virtual'].update(change)
            self.assertEqual(distance_comparison(phases)['sources']['elecom_virtual']['status'], 'inconclusive')

    def test_zero_receiver_does_not_hide_virtual_change(self):
        phases = self.phases((3900, 1950, 3900))
        for source in phases.values():
            source['receiver'] = dict(sum_x=0, sum_y=0, abs_x=0, motion=0)
        result = distance_comparison(phases)
        self.assertEqual(result['sources']['receiver']['status'], 'inconclusive')
        self.assertEqual(result['sources']['elecom_virtual']['status'], 'two_level_change_observed')
        self.assertFalse(result['physical_distance_verified'])

    def test_stroke_cut_by_phase_boundary_is_inconclusive(self):
        phases = self.phases((1866, 543, 1811))
        phases['distance_b']['elecom_virtual']['motion_last_seconds'] = 45.004260
        phases['toggle_a'] = {'elecom_virtual': dict(sum_x=1218, abs_x=1218, motion=282,
                                                   motion_first_seconds=45.010633)}
        result = distance_comparison(phases)['sources']['elecom_virtual']
        self.assertEqual(result['status'], 'inconclusive')
        self.assertTrue(any('分割' in issue for issue in result['issues']))
        # Tiny settling movements after an otherwise finished stroke are insufficient.
        phases = self.phases((3900, 1950, 3900))
        phases['distance_a2']['elecom_virtual']['motion_last_seconds'] = 69.994198
        phases['after'] = {'elecom_virtual': dict(abs_x=3, motion_first_seconds=70.007347)}
        self.assertEqual(distance_comparison(phases)['sources']['elecom_virtual']['status'], 'two_level_change_observed')


if __name__ == '__main__':
    unittest.main()
