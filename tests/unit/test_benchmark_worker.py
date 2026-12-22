"""Offline checks for the benchmark, including its failure paths."""
from contextlib import redirect_stderr, redirect_stdout
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch
import wave

import numpy as np
from voice_to_clipboard.worker import client

script = Path(__file__).resolve().parents[2] / 'scripts' / 'benchmark_worker.py'
spec = importlib.util.spec_from_file_location('benchmark_worker', script)
bench = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bench)


class BenchmarkTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.clip = Path(directory.name) / 'private.wav'

    def write_wav(self, samples, rate=16000):
        with wave.open(str(self.clip), 'wb') as wav:
            wav.setparams((1, 2, rate, 0, 'NONE', ''))
            wav.writeframes(np.asarray(samples, dtype='<i2').tobytes())

    def test_audio_validation_and_scaling(self):
        self.write_wav([-32768, 0, 16384])
        audio = bench.read_audio(self.clip)
        self.assertEqual(audio.dtype, np.float32)
        np.testing.assert_array_equal(audio, [-1, 0, .5])
        self.clip.write_bytes(self.clip.read_bytes()[:-2])
        with self.assertRaisesRegex(ValueError, 'Truncated'):
            bench.read_audio(self.clip)
        for data, rate in (([1], 8000), ([], 16000)):
            self.write_wav(data, rate)
            with self.assertRaises(ValueError):
                bench.read_audio(self.clip)
        np.testing.assert_array_equal(bench.read_audio(None), np.zeros(16000))

    def test_bad_wav_chunk_is_a_cli_input_error(self):
        # A metadata chunk that extends beyond the declared RIFF size.
        self.clip.write_bytes(b'RIFF\x0c\x00\x00\x00WAVEJUNK\x10\x00\x00\x00')
        errors = io.StringIO()
        with patch.object(bench, 'spawn_background') as spawn, redirect_stderr(errors):
            with self.assertRaises(SystemExit) as failure:
                bench.main(['--audio', str(self.clip)])
        self.assertEqual(failure.exception.code, 2)
        self.assertIn('Invalid WAV', errors.getvalue())
        spawn.assert_not_called()

    def test_cold_then_two_reconnections_with_same_worker(self):
        self.write_wav([1] * 8000)
        output = io.StringIO()
        models = [Mock() for _ in range(3)]
        for model in models:
            model.transcribe.return_value = (['private transcript'], None)
        worker = Mock(pid=73)
        worker.poll.side_effect = [None, 0]
        with patch.dict(os.environ, DICTATE_RUNTIME='user', HF_HUB_OFFLINE='0'), \
                patch.object(bench, 'spawn_background', return_value=worker) as spawn, \
                patch.object(bench, 'RemoteModel', side_effect=models) as connect, \
                patch.object(bench, 'control') as control, \
                patch.object(bench, 'rss_mib', return_value=100), \
                patch.object(bench, 'vram_mib', return_value=None), \
                patch.object(bench, 'perf_counter', side_effect=[0, 4, 5, 6, 6.5, 7, 8, 8.25, 8.5]), \
                redirect_stdout(output):
            bench.main(['--audio', str(self.clip), '--warm-runs', '2', '--beam', '5'])
            self.assertEqual(os.environ['DICTATE_RUNTIME'], 'user')
            self.assertEqual(os.environ['HF_HUB_OFFLINE'], '0')
        spawn.assert_called_once()
        env = spawn.call_args.kwargs['env']
        self.assertEqual(env['HF_HUB_OFFLINE'], '1')
        runtime = Path(env['DICTATE_RUNTIME'])
        self.assertNotEqual(runtime, Path('user'))
        self.assertFalse(runtime.exists())
        control.assert_called_once_with('shutdown', runtime)
        worker.wait.assert_called_once_with(timeout=5)
        worker.kill.assert_not_called()
        for call, model in zip(connect.call_args_list, models):
            self.assertIs(call.kwargs['worker'], worker)
            self.assertEqual(call.args[2], runtime)
            self.assertEqual(model.transcribe.call_args.kwargs['beam_size'], 5)
            model.close.assert_called_once()
        report = json.loads(output.getvalue())
        self.assertNotIn('private', output.getvalue())
        rows = report['samples']
        self.assertEqual([row['phase'] for row in rows], ['cold', 'warm', 'warm'])
        self.assertEqual([row['ready_s'] for row in rows], [4, .5, .25])
        self.assertEqual([row['real_time_factor'] for row in rows], [2, 1, .5])
        self.assertEqual(report['warm_median'], {'ready_s': .375, 'transcribe_s': .375})

    def test_interrupt_closes_client_and_reaps_unresponsive_child(self):
        worker = Mock()
        worker.poll.return_value = None
        model = Mock()
        model.transcribe.side_effect = KeyboardInterrupt
        with patch.object(bench, 'spawn_background', return_value=worker), \
                patch.object(bench, 'RemoteModel', return_value=model), \
                patch.object(bench, 'control', side_effect=TimeoutError) as control:
            with self.assertRaises(KeyboardInterrupt):
                bench.main([])
        model.close.assert_called_once()
        worker.kill.assert_called_once()
        worker.wait.assert_called_once_with(timeout=5)
        self.assertFalse(control.call_args.args[1].exists())

    def test_dead_worker_does_not_trigger_replacement(self):
        worker = Mock()
        worker.poll.return_value = 1
        with patch.object(client, 'spawn_background') as spawn, \
                patch.object(client, 'connect', side_effect=FileNotFoundError):
            with self.assertRaisesRegex(RuntimeError, 'worker exited'):
                client.RemoteModel('test', 'auto', self.clip.parent, worker=worker)
            spawn.assert_not_called()

    def test_memory_is_per_worker_and_optional(self):
        with patch.object(subprocess, 'check_output', side_effect=[
                '81, 200\n73, 100\n73, 120\n', '81, 20\n', '73, [N/A]\n',
                FileNotFoundError, subprocess.TimeoutExpired('nvidia-smi', 2)]):
            self.assertEqual(bench.vram_mib(73), 220)
            for _ in range(4):
                self.assertIsNone(bench.vram_mib(73))
        with patch.dict('sys.modules', psutil=None):
            self.assertIsNone(bench.rss_mib(73))
