"""Send a PCM WAV to an emulator microphone using its authenticated local gRPC API.

This does not call a model API or write vehicle properties. Recognition and action
success must be observed separately. Dependencies: grpcio and grpcio-tools.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import wave

ROOT = Path(__file__).resolve().parents[1]


def discover(directory: Path, serial: str) -> dict:
    matches = []
    for path in directory.glob('*.ini'):
        values = dict(line.split('=', 1) for line in path.read_text().splitlines()
                      if '=' in line and not line.startswith('#'))
        if 'emulator-' + values.get('port.serial', '') == serial:
            matches.append(values)
    if len(matches) != 1:
        raise ValueError(f'Expected one running discovery record for {serial}; found {len(matches)}')
    return matches[0]


def read_wav(path: Path):
    with wave.open(str(path), 'rb') as wav:
        channels, width, rate = wav.getnchannels(), wav.getsampwidth(), wav.getframerate()
        if wav.getcomptype() != 'NONE' or width != 2 or channels not in (1, 2):
            raise ValueError('Use uncompressed signed 16-bit PCM WAV, mono or stereo')
        seconds = wav.getnframes() / rate
        if not 8000 <= rate <= 48000 or not 0 < seconds <= 60:
            raise ValueError('WAV must be 8–48 kHz and no longer than 60 seconds')
        return channels, rate, seconds, wav.readframes(wav.getnframes())


def load_proto(sdk: Path):
    import grpc_tools
    from grpc_tools import protoc
    source = sdk / 'emulator/lib/emulator_controller.proto'
    digest = hashlib.sha256(source.read_bytes()).hexdigest()[:12]
    output = ROOT / 'logs' / ('grpc_generated_' + digest)
    output.mkdir(parents=True, exist_ok=True)
    if not (output / 'emulator_controller_pb2_grpc.py').exists():
        result = protoc.main(['protoc', '-I' + str(source.parent),
                              '-I' + str(Path(grpc_tools.__file__).parent / '_proto'),
                              '--python_out=' + str(output), '--grpc_python_out=' + str(output), str(source)])
        if result:
            raise RuntimeError('Could not compile installed emulator protocol')
    sys.path.insert(0, str(output))
    return importlib.import_module('emulator_controller_pb2'), importlib.import_module('emulator_controller_pb2_grpc')


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('wav', type=Path, nargs='?')
    p.add_argument('--serial', required=True)
    p.add_argument('--sdk', type=Path, default=Path.home() / 'AppData/Local/Android/Sdk')
    p.add_argument('--discovery-dir', type=Path, default=Path(os.environ.get('TEMP', '')) / 'avd/running')
    p.add_argument('--activate-assistant', action='store_true')
    p.add_argument('--status', action='store_true')
    a = p.parse_args()
    if not a.status and not a.wav:
        p.error('Supply a WAV file or --status')
    audio = read_wav(a.wav) if a.wav else None
    discovery = discover(a.discovery_dir, a.serial)
    pb, rpc = load_proto(a.sdk)
    import grpc
    from google.protobuf.empty_pb2 import Empty
    token = discovery.get('grpc.token')
    if not token:
        raise RuntimeError('No local bearer token available; authenticated connection required')
    metadata = [('authorization', 'Bearer ' + token)]
    channel = grpc.insecure_channel('127.0.0.1:' + str(int(discovery['grpc.port'])))
    client = rpc.EmulatorControllerStub(channel)
    record = {'serial': a.serial, 'avd': discovery.get('avd.id'), 'started': time.time(),
              'transport': 'local authenticated emulator gRPC', 'direct_vehicle_writes': False}
    original = None
    try:
        status = client.getStatus(Empty(), metadata=metadata, timeout=10)
        original = client.getMicrophoneState(Empty(), metadata=metadata, timeout=10)
        record.update({'emulator_version': status.version, 'host_microphone_original': original.realAudioEnabled})
        if a.status:
            print(json.dumps(record))
            return
        channels, rate, seconds, samples = audio
        record.update({'wav': str(a.wav.resolve()), 'sha256': hashlib.sha256(a.wav.read_bytes()).hexdigest(),
                       'sample_rate': rate, 'channels': channels, 'speech_seconds': seconds})
        client.setMicrophoneState(pb.MicrophoneState(realAudioEnabled=False), metadata=metadata, timeout=10)
        if a.activate_assistant:
            adb = str(a.sdk / 'platform-tools/adb.exe')
            subprocess.run([adb, '-s', a.serial, 'shell', 'am', 'start', '--user', 'current', '-n',
                            'com.google.android.carassistant/com.google.android.libraries.assistant.auto.tng.assistant.ui.activity.GoogleAssistantActivity'],
                           check=True, timeout=15, capture_output=True)
            time.sleep(1.5)
        fmt = pb.AudioFormat(samplingRate=rate, channels=pb.AudioFormat.Mono if channels == 1 else pb.AudioFormat.Stereo,
                             format=pb.AudioFormat.AUD_FMT_S16, mode=pb.AudioFormat.MODE_UNSPECIFIED)
        # Small packets fit the emulator buffer; default delivery applies backpressure.
        samples = bytes(int(rate * .3) * channels * 2) + samples + bytes(rate * channels * 2)
        chunk = (rate // 50) * channels * 2
        def packets():
            for offset in range(0, len(samples), chunk):
                yield pb.AudioPacket(format=fmt, timestamp=int(time.time() * 1_000_000), audio=samples[offset:offset+chunk])
        client.injectAudio(packets(), metadata=metadata, timeout=seconds + 20)
        record['audio_delivery'] = 'completed'
        record['recognition'] = 'not_verified_by_this_script'
    except Exception as exc:
        record['error'] = f'{type(exc).__name__}: {exc}'
        raise
    finally:
        if original is not None and not a.status:
            try:
                client.setMicrophoneState(original, metadata=metadata, timeout=10)
                record['microphone_restored'] = True
            except Exception as exc:
                record['microphone_restored'] = False
                record['restoration_error'] = str(exc)
        channel.close()
        if not a.status:
            record['finished'] = time.time()
            log = ROOT / 'logs/emulator_audio.jsonl'
            log.parent.mkdir(parents=True, exist_ok=True)
            with log.open('a', encoding='utf-8') as f:
                f.write(json.dumps(record) + '\n')
            print(json.dumps(record))
    if record.get('microphone_restored') is False:
        raise RuntimeError('Host microphone restoration failed; see log')


if __name__ == '__main__':
    main()
