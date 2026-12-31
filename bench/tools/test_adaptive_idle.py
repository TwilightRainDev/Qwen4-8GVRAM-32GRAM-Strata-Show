r"""从模型目录运行 bench\venv-win\Scripts\python.exe -B bench/tools/test_adaptive_idle.py。"""
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'strata-terminal'))
from serve import server, telemetry


class IdleTests(unittest.TestCase):
    def setUp(self):
        s = self.s = server.Service.__new__(server.Service)
        s.engine = Mock()
        s.engine.alive.return_value = True
        s.vision = None
        s.last_request_at = time.time() - 310
        s.status_lock = threading.Lock()
        s.fifo = threading.Lock()
        s.status = {'busy': False, 'queued': 0}
        s.idle_unload_s = 300

    def ticks(self, available, adaptive=True):
        readings = [v if isinstance(v, Exception) else (None, None) if v is None
                    else ((32000 - v) << 20, 32000 << 20) for v in available]
        with patch.object(telemetry._CpuRamFallback, 'ram', side_effect=readings), \
             patch.object(server.threading, 'Thread') as thread, \
             patch.object(server.time, 'sleep', side_effect=[None] * len(readings) + [StopIteration]), \
             patch('builtins.print'):
            self.s.adaptive_idle = adaptive
            self.s.start_idle_unload()
            thread.return_value.start.assert_called_once()
            with self.assertRaises(StopIteration):
                thread.call_args.kwargs['target']()
        return self.s.engine.unload.call_count

    def test_high_memory_retains_but_has_limit(self):
        self.assertEqual(self.ticks([4096]*4), 0)
        self.s.last_request_at -= 600
        self.assertEqual(self.ticks([4096]), 1)

    def test_short_dip_and_recovery(self):
        self.assertEqual(self.ticks([5000, 1800, 1800, 1800, 4200]), 0)
        self.assertEqual(self.ticks([5000, 3200, 3200, 3200, 3200]), 1)

    def test_thresholds(self):
        for mib, seconds in [(4095, 300), (3072, 300), (3071, 120), (2048, 120), (2047, 60)]:
            with self.subTest(mib=mib):
                self.s.engine.unload.reset_mock()
                self.s.last_request_at = time.time() - seconds + 5
                self.assertEqual(self.ticks([mib]*4), 0)
                self.s.last_request_at -= 10
                self.assertEqual(self.ticks([mib]*4), 1)

    def test_no_interrupt(self):
        for flag in ('busy', 'queued'):
            self.s.status[flag] = 1
            self.assertEqual(self.ticks([100]*5), 0)
            self.s.status[flag] = 0
        with self.s.fifo:
            self.assertEqual(self.ticks([100]*5), 0)
        self.s.engine.alive.return_value = False
        self.assertEqual(self.ticks([100]*5), 0)

    def test_failed_read_uses_original_timer(self):
        self.assertEqual(self.ticks([None]), 1)
        self.s.engine.unload.reset_mock()
        self.assertEqual(self.ticks([OSError('read failed')]), 1)

    def reader(self, idle=45):
        self.s.vision = Mock(elastic=True, elastic_idle_s=120)
        self.s.vision.alive.return_value = True
        self.s.vision_held = False
        self.s.last_image_at = time.time() - idle
        self.s.last_request_at = time.time() - idle
        return self.s.vision

    def test_release_reader_first_then_recheck_memory(self):
        v = self.reader(idle=75)
        self.assertEqual(self.ticks([1800]*4 + [3500]), 0)
        v.unload.assert_called_once()

    def test_reader_pressure_and_recovery(self):
        v = self.reader()
        for readings in ([3072]*4, [2900]*3 + [3100], [2100, None, 2100, 2100]):
            self.ticks(readings)
        self.ticks([1700]*4, adaptive=False)
        v.unload.assert_not_called()
        self.ticks([3071]*4)
        v.unload.assert_called_once()

    def test_reader_survives_recent_images_and_active_requests(self):
        v = self.reader(idle=25)
        self.ticks([1500]*4)
        self.s.last_image_at -= 10
        for flag in ('busy', 'queued'):
            self.s.status[flag] = 1
            self.ticks([1500]*4)
            self.s.status[flag] = 0
        with self.s.fifo:
            self.ticks([1500]*4)
        v.unload.assert_not_called()
        self.ticks([1500]*4)
        v.unload.assert_called_once()

    def test_regular_vision_timeout(self):
        v = self.reader(idle=115)
        self.assertEqual(self.s._vision_idle_down(), 'busy')
        self.s.last_image_at -= 10
        with patch('builtins.print'):
            self.assertEqual(self.s._vision_idle_down(), 'down')
        v.unload.assert_called_once()

    def test_no_reader_or_not_elastic(self):
        v = self.reader()
        v.alive.return_value = False
        self.ticks([1500]*4)
        v.alive.return_value = True
        v.elastic = False
        self.ticks([1500]*4)
        v.unload.assert_not_called()

    def test_original_timer_and_disabled_timer(self):
        self.assertEqual(self.ticks([9000], adaptive=False), 1)
        self.s.idle_unload_s = 0
        with patch.object(server.threading, 'Thread') as thread:
            self.s.adaptive_idle = True
            self.s.start_idle_unload()
            thread.assert_not_called()


if __name__ == '__main__':
    unittest.main(verbosity=2)
