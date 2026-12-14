#!/usr/bin/python3
"""Test the actual gen4m logging policy without starting or stopping a radio."""
import importlib.machinery
import importlib.util
import io
from pathlib import Path
import unittest
from unittest.mock import patch

source = Path(__file__).resolve().parents[1] / 'root-overlay/usr/lib/tb132fu/wifi-control'
loader = importlib.machinery.SourceFileLoader('wifi', str(source))
spec = importlib.util.spec_from_loader(loader.name, loader)
wifi = importlib.util.module_from_spec(spec)
loader.exec_module(wifi)


class Levels:
    def __init__(self):
        self.names = ('INIT HAL INTR REQ TX RX RFTEST EMU SW1 SW2 SW3 SW4 HEM AIS RLM MEM '
                      'CNM RSN BSS SCN SAA AAA P2P QM SEC BOW WAPI ROAMING TDLS PF OID NIC').split()
        self.levels = [0x2f] * len(self.names)
        self.writes = []
        self.partial = False
        self.concurrent = False

    def open(self, mode, buffering):
        assert mode == 'rb' and buffering == 0
        return io.BytesIO(''.join(f'DBG_{k}_IDX\t(0x{i:02x}):\t0x{self.levels[i]:02x}\n'
                               for i, k in enumerate(self.names)).encode())

    def write(self, fd, payload):
        assert fd == 123
        self.writes.append(payload)
        for pair in payload.decode().split(','):
            index, level = [int(x, 16) for x in pair.split(':')]
            self.levels[index] = level
            if self.partial:
                self.partial = False
                # proc reports the full input length even on parse failure.
                break
        if self.concurrent:
            self.levels[11] = 0x3f
        return len(payload)


class Logging(unittest.TestCase):
    def setUp(self):
        self.table = Levels()
        self.enterContext(patch.object(wifi, 'LOG_LEVELS', self.table))
        self.enterContext(patch.dict(wifi.os.environ, TB132FU_WIFI_VERBOSE='0'))
        self.enterContext(patch.object(wifi.os, 'open', return_value=123))
        self.enterContext(patch.object(wifi.os, 'write', side_effect=self.table.write))
        self.enterContext(patch.object(wifi.os, 'close'))

    def test_normal_and_resume(self):
        self.assertEqual(wifi.reduce_stats_logging(), 'reduced-statistics')
        self.assertEqual(self.table.writes, [b'0x01:0x0f,0x04:0x0f,0x05:0x0f,0x0b:0x0f,0x10:0x0f'])
        self.assertEqual(wifi.reduce_stats_logging(), 'unchanged')
        self.assertEqual(len(self.table.writes), 1)
        self.assertTrue(all(v & 0x0f == 0x0f for v in self.table.levels))
        self.assertEqual(self.table.levels.count(0x2f), 27)

    def test_operator_and_different_driver(self):
        self.table.levels[5] = 0x3f
        self.assertEqual(wifi.reduce_stats_logging(), 'unchanged')
        self.table.levels[5] = 0x2f
        self.table.names[1], self.table.names[2] = self.table.names[2], self.table.names[1]
        self.assertEqual(wifi.reduce_stats_logging(), 'unchanged')
        self.table.names.pop()
        with self.assertRaises(ValueError):
            wifi.reduce_stats_logging()
        wifi.os.environ['TB132FU_WIFI_VERBOSE'] = '1'
        self.assertEqual(wifi.reduce_stats_logging(), 'requested-verbose')
        self.assertFalse(self.table.writes)

    def test_partial_write(self):
        self.table.partial = True
        with self.assertRaisesRegex(OSError, 'readback'):
            wifi.reduce_stats_logging()
        self.assertEqual(self.table.levels, [0x2f] * 32)
        self.assertEqual(self.table.writes[-1], b'0x01:0x2f')

    def test_concurrent_selection(self):
        self.table.concurrent = True
        with self.assertRaisesRegex(OSError, 'readback'):
            wifi.reduce_stats_logging()
        self.assertEqual(self.table.levels[11], 0x3f)
        self.assertEqual(self.table.levels.count(0x2f), 31)

    def test_missing_diagnostics_leave_station_ready(self):
        self.enterContext(patch.object(wifi.os, 'geteuid', return_value=0))
        self.enterContext(patch.object(wifi.sys, 'argv', ['wifi-control', 'start']))
        self.enterContext(patch.object(wifi.subprocess, 'run'))
        self.enterContext(patch.object(wifi, 'CALIBRATION')).read_bytes.return_value = bytes(6144)
        stub = self.enterContext(patch.object(wifi, 'Path'))
        stub.side_effect = lambda name: unittest.mock.Mock(
            exists=lambda: name == '/sys/class/net/wlan0')
        control = self.enterContext(patch.object(wifi, 'write_control'))
        record = self.enterContext(patch.object(wifi, 'save'))
        self.enterContext(patch.object(wifi.sys, 'stderr', io.StringIO()))
        self.table.open = unittest.mock.Mock(side_effect=FileNotFoundError('missing'))
        wifi.main()
        self.assertEqual([c.args[0] for c in control.call_args_list],
                         [b'WR-BUF:NVRAM' + bytes(6144), b'1'])
        record.assert_called_with('station-ready', calibration_bytes=6144,
                                  statistics_logging='unverified')
        self.assertFalse(self.table.writes)


if __name__ == '__main__':
    unittest.main()
