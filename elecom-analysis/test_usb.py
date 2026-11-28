import json
from pathlib import Path
import struct
import tempfile
import unittest

from observer_usb import address_filter
from observer_usb_analysis import PACKET, analyze_usb, records, setup_request

GLOBAL = struct.pack('<IHHIIII', 0xa1b2c3d4, 2, 4, 0, 0, 65535, 249)


def frame(second, payload=b'', transfer=1, completion=True, endpoint=0x81, stage=None, device=6, status=0):
    header = PACKET.pack(28 if stage is not None else 27, 123, status, 9, int(completion), 2, device, endpoint, transfer, len(payload))
    data = header + (bytes([stage]) if stage is not None else b'') + payload
    return struct.pack('<IIII', 1000 + second, 0, len(data), len(data)) + data


class UsbTests(unittest.TestCase):
    def test_filter_never_selects_other_or_new_devices(self):
        for address in range(1, 128):
            packed = address_filter(address)
            self.assertEqual(len(packed), 17)
            self.assertEqual(int.from_bytes(packed[:16], 'little'), 1 << address)
            self.assertEqual(packed[16], 0)
        for address in (-1, 0, 128):
            with self.assertRaises(ValueError):
                address_filter(address)

    def test_known_header_and_payload(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'usb.pcap'
            path.write_bytes(GLOBAL + frame(12, b'\x01\x80\x00'))
            row, = records(path)
            self.assertEqual((row['bus'], row['device'], row['endpoint']), (2, 6, 0x81))
            self.assertEqual((row['epoch'], row['payload_hex']), (1012, '018000'))

    def test_truncated_capture_is_not_silence(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'usb.pcap'
            for data in (GLOBAL[:10], GLOBAL + b'x', (GLOBAL + frame(1, b'xx'))[:-1]):
                path.write_bytes(data)
                with self.assertRaises(ValueError):
                    list(records(path))

    def test_setup_feature_identification(self):
        result = setup_request('2109000300004000')
        self.assertEqual(result['hid_request'], 'SET_REPORT')
        self.assertEqual((result['report_type'], result['wLength']), (3, 64))
        with self.assertRaises(ValueError):
            setup_request('01')

    def session(self, path, packets):
        (path / 'usb.pcap').write_bytes(GLOBAL + packets)
        (path / 'usb-capture.json').write_text(json.dumps(dict(
            target=dict(bus=2, address=6, capture_device=r'\\.\USBPcap2'),
            epoch_minus_session_seconds=1000)), encoding='utf-8')
        (path / 'events.jsonl').write_text('\n'.join(json.dumps(dict(kind='phase', seconds=t, phase=p))
            for t, p in ((10, 'control'), (25, 'dpi'), (45, 'after'))), encoding='utf-8')

    def test_phase_and_request_completion_counts(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            self.session(path, frame(12, completion=False) + frame(12, b'\x01') +
                         frame(26, bytes.fromhex('a101000300004000'), 2, False, 0x80, 0) +
                         frame(26, b'\x10\x20', 2, True, 0x80, 3) + frame(27, b'\x02', status=1))
            result = analyze_usb(path)
            self.assertFalse(result['errors'])
            self.assertEqual(result['phases']['control']['interrupt_in_reports'], 1)
            self.assertEqual(result['phases']['dpi']['control_complete'], 1)
            self.assertNotIn('interrupt_in_reports', result['phases']['dpi'])
            self.assertEqual(result['control_examples'][-1]['setup']['hid_request'], 'GET_REPORT')

    def test_wrong_receiver_is_flagged_and_excluded(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            self.session(path, frame(26, b'\x01', device=5))
            result = analyze_usb(path)
            self.assertEqual(result['outside_target_records'], 1)
            self.assertTrue(result['errors'])
            self.assertEqual((path / 'usb-events.jsonl').read_text(), '')

    def test_incomplete_data_fails_analysis_without_destroying_original(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            self.session(path, frame(12, b'\x01') + frame(26, b'\x01')[:-1])
            original = (path / 'usb.pcap').read_bytes()
            result = analyze_usb(path)
            self.assertTrue(result['errors'])
            self.assertEqual((path / 'usb.pcap').read_bytes(), original)

    def test_zero_event_dpi_phase_is_retained(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            self.session(path, frame(12, b'\x01'))
            result = analyze_usb(path)
            self.assertIn('dpi', result['phases'])
            self.assertEqual(result['phases']['dpi'], {})
            self.assertEqual(result['phase_seconds']['dpi'], 20)
            self.assertIn('| dpi | 20 | 0 | 0 | 0 | 0 |', (path / 'usb-analysis.md').read_text(encoding='utf-8'))


if __name__ == '__main__':
    unittest.main()
