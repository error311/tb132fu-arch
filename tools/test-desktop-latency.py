#!/usr/bin/python3
"""Exercise actual policy admission/inverse with isolated scheduler suppliers."""
import copy
import errno
import importlib.machinery
import importlib.util
from pathlib import Path
import unittest

source = Path(__file__).resolve().parents[1] / 'root-overlay/usr/lib/tb132fu/desktop-latency'
loader = importlib.machinery.SourceFileLoader('desktop_latency', str(source))
spec = importlib.util.spec_from_loader(loader.name, loader)
policy = importlib.util.module_from_spec(spec)
loader.exec_module(policy)


class Scheduler:
    def __init__(self):
        self.identity = dict(pid=100, uid=1000, start=1, exe_device=1, exe_inode=2)
        self.entries = {
            100: dict(start=2, comm='gnome-shell'),
            101: dict(start=3, comm='gnome-she:zfq0'),
            102: dict(start=4, comm='disk worker'),
        }
        self.values = {tid: dict(policy=0, flags=0, nice=0, priority=0,
                                util_min=0, util_max=1024) for tid in self.entries}
        self.values[102].update(policy=3, nice=19)
        self.writes = []
        self.fail = {}
        self.snapshots = []
        self.gone = False

    def attrs(self, tid):
        return copy.deepcopy(self.values[tid])

    def tasks(self, _pid):
        return list(self.entries)

    def task(self, _pid, tid):
        return copy.deepcopy(self.entries[tid])

    def process(self, _pid):
        if self.gone:
            raise FileNotFoundError(errno.ENOENT, 'process exited')
        return copy.deepcopy(self.identity)

    def minimum(self, tid, value):
        self.writes.append((tid, value))
        error = self.fail.pop((tid, value), None)
        if error:
            raise error
        self.values[tid]['util_min'] = value

    def publish(self, data):
        self.snapshots.append(copy.deepcopy(data))


class PolicyTests(unittest.TestCase):
    def setUp(self):
        self.io = Scheduler()
        self.state = dict(stage='waiting', lease=None, first_error=None)

    def acquire(self):
        policy.acquire(self.io, self.state, copy.deepcopy(self.io.identity))

    def test_only_render_tasks_and_exact_inverse(self):
        original = copy.deepcopy(self.io.values)
        self.acquire()
        self.assertEqual(self.state['lease']['applied'], [100, 101])
        self.assertEqual(self.state['minimum'], 704)
        self.assertEqual(self.io.values[100]['util_min'], policy.MINIMUM)
        self.assertEqual(self.io.values[101]['util_min'], policy.MINIMUM)
        self.assertEqual(self.io.values[102], original[102])
        policy.restore(self.io, self.state)
        self.assertEqual(self.io.values, original)
        policy.restore(self.io, self.state)
        self.assertIsNone(self.state['lease'])

    def test_partial_admission_failure_retires_first_task(self):
        self.io.fail[(101, policy.MINIMUM)] = OSError(errno.EIO, 'admission failed')
        with self.assertRaises(OSError):
            self.acquire()
        self.assertTrue(all(v['util_min'] == 0 for v in self.io.values.values()))
        self.assertIn('admission failed', self.state['first_error'])
        self.assertIsNone(self.state['lease'])

    def test_inverse_failure_keeps_first_error_and_lease(self):
        self.io.fail[(101, policy.MINIMUM)] = OSError(errno.EIO, 'first admission error')
        self.io.fail[(100, 0)] = OSError(errno.EPERM, 'inverse error')
        with self.assertRaises(OSError):
            self.acquire()
        self.assertIn('first admission error', self.state['first_error'])
        self.assertIn('inverse error', self.state['inverse_error'])
        self.assertIsNotNone(self.state['lease'])
        self.assertIn('first admission error', self.io.snapshots[-1]['first_error'])
        policy.restore(self.io, self.state)
        self.assertEqual(self.io.values[100]['util_min'], 0)

    def test_pid_reuse_does_not_mutate_replacement(self):
        self.acquire()
        self.io.identity['start'] = 99
        self.io.writes.clear()
        policy.restore(self.io, self.state)
        self.assertEqual(self.io.writes, [])

    def test_process_exit_retires_without_a_syscall(self):
        self.acquire()
        self.io.gone = True
        self.io.writes.clear()
        policy.restore(self.io, self.state)
        self.assertEqual(self.io.writes, [])

    def test_foreign_update_is_preserved(self):
        self.acquire()
        self.io.values[101]['util_min'] = 832
        policy.restore(self.io, self.state)
        self.assertEqual(self.io.values[100]['util_min'], 0)
        self.assertEqual(self.io.values[101]['util_min'], 832)
        self.assertEqual(self.state['foreign_updates'], [101])

    def test_inherited_hint_returns_to_original_main_minimum(self):
        self.io.values[100]['util_min'] = 128
        self.acquire()
        self.io.entries[103] = dict(start=self.state['lease']['started_ticks'] + 1, comm='new worker')
        self.io.values[103] = dict(self.io.values[100])
        policy.restore(self.io, self.state)
        self.assertEqual(self.io.values[103]['util_min'], 128)

    def test_restore_older_owner_after_package_update(self):
        self.acquire()
        self.state['minimum'] = 512
        self.io.values[100]['util_min'] = 512
        self.io.values[101]['util_min'] = 512
        self.io.entries[103] = dict(start=self.state['lease']['started_ticks'] + 1, comm='new worker')
        self.io.values[103] = dict(self.io.values[100])
        policy.restore(self.io, self.state)
        self.assertTrue(all(v['util_min'] == 0 for v in self.io.values.values()))

    def test_unowned_existing_high_hint_and_new_thread_untouched(self):
        self.io.values[100]['util_min'] = 832
        self.acquire()
        self.io.entries[103] = dict(start=self.state['lease']['started_ticks'] + 1, comm='other worker')
        self.io.values[103] = dict(self.io.values[100], util_min=policy.MINIMUM)
        policy.restore(self.io, self.state)
        self.assertEqual(self.io.values[100]['util_min'], 832)
        self.assertEqual(self.io.values[103]['util_min'], policy.MINIMUM)

    def test_lower_native_maximum_is_not_overridden(self):
        self.io.values[100]['util_max'] = 256
        self.acquire()
        self.assertNotIn(100, self.state['lease']['applied'])
        policy.restore(self.io, self.state)
        self.assertEqual(self.io.values[100]['util_max'], 256)


if __name__ == '__main__':
    unittest.main()
