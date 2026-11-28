import json
import queue
import struct
import tempfile
import unittest
from pathlib import Path

from observer_data import SessionLog, classify_source, control_observation, decode_payload, report_diff
from observer_capture import Observer


class ObserverTests(unittest.TestCase):
    def test_receiver_and_virtual_routes_exclude_other_mice_and_keyboards(self):
        receiver = r'\\?\HID#VID_056E&PID_013D&Col01#example'
        virtual = r'\\?\HID#ELCVIRTUALBUS#2&example&0&0000'
        self.assertEqual(classify_source(receiver, 0), 'receiver')
        self.assertEqual(classify_source(virtual, 0), 'elecom_virtual')
        self.assertEqual(classify_source(virtual, 2), 'elecom_virtual')
        self.assertIsNone(classify_source(virtual, 1))
        self.assertIsNone(classify_source(r'\\?\HID#VID_046D&PID_1234#example', 0))
        self.assertIsNone(classify_source('', 0))

    def test_zero_control_and_cross_route_counts(self):
        # Regression: 257 zero packets must not pass the movement/wheel control.
        self.assertEqual(control_observation({'control': {'mouse': 257}})['status'], 'unverified')
        with tempfile.TemporaryDirectory() as folder:
            log = SessionLog(folder)
            log.phase = 'control'
            empty, = decode_payload(0, bytes(24))
            log.record(dict(empty, path=r'\\?\HID#VID_056E&PID_013D&Col01#test'))
            self.assertEqual(log.summary()['control_observation']['status'], 'unverified')
            move, = decode_payload(0, struct.pack('<H2xHHIiiI', 0, 0, 0, 0, -9, 4, 0))
            wheel, = decode_payload(0, struct.pack('<H2xHHIiiI', 0, 0x400, 120, 0, 0, 0, 0))
            log.record(dict(move, path=r'\\?\HID#ELCVIRTUALBUS#test'))
            self.assertEqual(log.summary()['control_observation']['status'], 'partial')
            log.record(dict(wheel, path=r'\\?\HID#ELCVIRTUALBUS#test'))
            summary = log.summary()
            self.assertEqual(summary['control_observation']['status'], 'motion_and_wheel_observed')
            self.assertEqual(summary['phase_sources']['control']['receiver']['zero_payload'], 1)
            self.assertNotIn('motion', summary['phase_sources']['control']['receiver'])
            self.assertEqual(summary['phase_sources']['control']['elecom_virtual']['wheel'], 1)
            log.phase = 'baseline'
            log.record(dict(kind='phase'))
            log.close('test')
            text = (log.folder/'analysis.md').read_text(encoding='utf-8')
            self.assertIn('| baseline | 0 |', text)
            self.assertIn('ELECOM仮想出力', text)

    def test_signed_motion_and_horizontal_wheel(self):
        payload = struct.pack('<H2xHHIiiI', 0, 0x800, 65536-120, 0, -23, 14, 9)
        row, = decode_payload(0, payload)
        self.assertEqual((row['x'], row['y']), (-23, 14))
        self.assertIn('横ホイール -120', row['detail'])
        self.assertEqual(bytes.fromhex(row['payload_hex']), payload)

    def test_batched_hid_reports_keep_boundaries(self):
        payload = struct.pack('<II', 3, 2) + b'\x07\x01\x00\x07\x00\x00'
        rows = decode_payload(2, payload)
        self.assertEqual([r['report_hex'] for r in rows], ['070100', '070000'])
        self.assertEqual(report_diff(rows[0]['report_hex'], rows[1]['report_hex']), '1: 01→00')

    def test_bad_lengths_rejected_and_keyboard_ignored(self):
        for kind, payload in ((0, b'\0'*23), (2, b'\0'*7), (2, struct.pack('<II', 5, 2)+b'\0'*9)):
            with self.assertRaises(ValueError):
                decode_payload(kind, payload)
        self.assertEqual(decode_payload(1, b'keyboard data'), [])

    def test_phase_logs_and_no_unearned_dpi_conclusion(self):
        with tempfile.TemporaryDirectory() as folder:
            log = SessionLog(folder)
            log.phase = 'control'
            row, = decode_payload(0, struct.pack('<H2xHHIiiI', 0, 1, 0, 0, 0, 0, 0))
            log.record(dict(row, path='target'))
            log.phase = 'dpi'
            log.record(dict(kind='marker', detail='操作したときの目印'))
            log.close('test')
            summary = json.loads((log.folder/'summary.json').read_text(encoding='utf-8'))
            self.assertEqual(summary['phases']['control']['button_transitions'], 1)
            self.assertFalse(summary['physical_dpi_action_verified'])
            events = [json.loads(line) for line in (log.folder/'events.jsonl').read_text(encoding='utf-8').splitlines()]
            self.assertEqual(events[-2]['phase'], 'dpi')
            self.assertTrue((log.folder/'analysis.md').is_file())

    def test_real_observer_can_stop_and_register_again(self):
        with tempfile.TemporaryDirectory() as folder:
            for _ in range(2):
                messages = queue.Queue(maxsize=2000)
                worker = Observer(messages, folder, duration=10)
                worker.start()
                ready = False
                while worker.is_alive():
                    row = messages.get(timeout=10)
                    if row['kind'] == 'error':
                        self.fail(row['detail'])
                    if row['kind'] == 'ready':
                        ready = True
                        worker.stop_requested.set()
                    if row['kind'] == 'finished':
                        break
                worker.join(timeout=5)
                self.assertTrue(ready)
                self.assertFalse(worker.is_alive())
                self.assertTrue((worker.folder/'summary.json').exists())


if __name__ == '__main__':
    unittest.main()
