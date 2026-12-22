"""Benchmark one fresh worker and repeated connections using cached weights."""
import argparse
from contextlib import closing
import json
import os
from pathlib import Path
import site
from statistics import median
import subprocess
import sys
import tempfile
from time import perf_counter
import wave

import numpy as np

from voice_to_clipboard.backends import resolve_backend
from voice_to_clipboard.core.model_compatibility import validate
from voice_to_clipboard.core.speech_gate import SAMPLE_RATE
from voice_to_clipboard.core.transcription import transcription_options
from voice_to_clipboard.platform.processes import spawn_background
from voice_to_clipboard.worker.client import RemoteModel, control


def read_audio(path):
    if path is None:
        return np.zeros(SAMPLE_RATE, dtype=np.float32)
    with wave.open(str(path), 'rb') as wav:
        if (wav.getnchannels(), wav.getsampwidth(), wav.getframerate()) != (1, 2, SAMPLE_RATE):
            raise ValueError('Expected a mono 16-bit PCM WAV at 16000 Hz')
        frames = wav.getnframes()
        if not 0 < frames <= 600 * SAMPLE_RATE:
            raise ValueError('Use a nonempty clip of at most 10 minutes')
        data = wav.readframes(frames)
        if len(data) != 2 * frames:
            raise ValueError('Truncated WAV data')
    return np.frombuffer(data, dtype='<i2').astype(np.float32) / 32768.0


def worker_environment(runtime):
    env = dict(os.environ, HF_HUB_OFFLINE='1', DICTATE_RUNTIME=str(runtime))
    # Keep optional pip-installed CUDA libraries local to the benchmark worker.
    libraries = [str(Path(base) / 'nvidia' / name / 'lib')
                 for base in site.getsitepackages()
                 for name in ('cublas', 'cuda_nvrtc', 'cudnn')
                 if (Path(base) / 'nvidia' / name / 'lib').is_dir()]
    if libraries:
        env['LD_LIBRARY_PATH'] = os.pathsep.join(filter(None, [*libraries, env.get('LD_LIBRARY_PATH')]))
    return env


def rss_mib(pid):
    try:
        import psutil
    except ImportError:
        return None
    try:
        return round(psutil.Process(pid).memory_info().rss / 1024**2, 2)
    except (OSError, psutil.Error):
        return None


def vram_mib(pid):
    try:
        rows = subprocess.check_output(
            ['nvidia-smi', '--query-compute-apps=pid,used_gpu_memory', '--format=csv,noheader,nounits'],
            stderr=subprocess.DEVNULL, text=True, timeout=2)
        values = []
        for row in rows.splitlines():
            if row.strip():
                process, size = row.split(',')
                if process.strip() == str(pid):
                    values.append(int(size))
        return sum(values) if values else None
    except (OSError, subprocess.SubprocessError, ValueError):
        return None


def shutdown(worker, runtime):
    if worker.poll() is not None:
        return
    try:
        control('shutdown', runtime)
        worker.wait(timeout=5)
    except (OSError, EOFError, ValueError, subprocess.TimeoutExpired):
        pass  # The worker may still be starting or stuck in inference.
    finally:
        if worker.poll() is None:
            worker.kill()
            worker.wait(timeout=5)


def benchmark(args, audio):
    options = transcription_options(args.lang, args.beam)
    duration = len(audio) / SAMPLE_RATE
    samples = []
    # Keep Unix socket paths short even on macOS.
    parent = None if sys.platform == 'win32' else '/tmp'
    with tempfile.TemporaryDirectory(prefix='vtc-bench-', dir=parent) as directory:
        runtime = Path(directory)
        env = worker_environment(runtime)
        start = perf_counter()
        worker = spawn_background([sys.executable, '-m', 'voice_to_clipboard.worker.service'],
                                  env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                  no_console=True)
        try:
            for index in range(args.warm_runs + 1):
                if index:
                    start = perf_counter()
                with closing(RemoteModel(args.model, args.compute, runtime, args.backend,
                                         args.inference_device, worker=worker)) as model:
                    ready = perf_counter()
                    segments, _ = model.transcribe(audio, **options)
                    elapsed = perf_counter() - ready
                samples.append({
                    'phase': 'warm' if index else 'cold',
                    'ready_s': ready - start,
                    'transcribe_s': elapsed,
                    'segments': len(segments),
                    'real_time_factor': elapsed / duration if args.audio else None,
                    'rss_mib': rss_mib(worker.pid),
                    'nvidia_vram_mib': vram_mib(worker.pid),
                })
        finally:
            shutdown(worker, runtime)

    return {
        'model': args.model, 'backend': resolve_backend(args.backend, args.inference_device),
        'requested_device': args.inference_device, 'requested_compute': args.compute,
        'language': args.lang, 'requested_beam': args.beam,
        'input': 'wav' if args.audio else 'synthetic_silence', 'audio_s': duration,
        'samples': samples,
        'warm_median': {key: median(row[key] for row in samples[1:])
                        for key in ('ready_s', 'transcribe_s')},
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--audio', type=Path, help='mono 16 kHz 16-bit PCM WAV (default: silence smoke test)')
    parser.add_argument('--warm-runs', type=int, default=3)
    parser.add_argument('--model', default='large-v3-turbo')
    parser.add_argument('--backend', choices=['auto', 'faster-whisper', 'mlx'], default='auto')
    parser.add_argument('--inference-device', choices=['auto', 'cpu', 'cuda', 'metal'], default='auto')
    parser.add_argument('--compute', default='auto')
    parser.add_argument('--lang', default='en')
    parser.add_argument('--beam', type=int, default=1)
    args = parser.parse_args(argv)
    if args.warm_runs < 1 or args.beam < 1:
        parser.error('--warm-runs and --beam must be positive')
    try:
        validate(args.lang, args.model)
    except ValueError as exc:
        parser.error(str(exc))
    try:
        audio = read_audio(args.audio)
    except (OSError, ValueError, EOFError, RuntimeError, wave.Error) as exc:
        # wave can raise a message-less RuntimeError when skipping a broken chunk.
        parser.error(f"Invalid WAV input ({str(exc) or 'malformed or truncated file'})")
    try:
        result = benchmark(args, audio)
    except (OSError, RuntimeError, EOFError) as exc:
        parser.exit(1, f'Worker benchmark failed. Check the installed backend and cached model. {exc}\n')
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
