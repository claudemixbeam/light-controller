"""Local performance checks. No playback, saved audio, model downloads or DMX."""
import argparse
import contextlib
import io
import json
import os
from pathlib import Path
import statistics
import sys
import tempfile
import threading
import time

ROOT = Path(__file__).resolve().parents[1]


def summary(samples):
    return dict(count=len(samples), median_ms=round(statistics.median(samples), 4),
                p95_ms=round(sorted(samples)[int(.95*len(samples))], 4),
                max_ms=round(max(samples), 4))


def capture(folder):
    import soundcard
    import overnight_soak
    app = overnight_soak.prepare(folder)
    sys.modules["soundcard"] = soundcard
    app.sc = soundcard
    audio = json.loads((ROOT/'config/config.json').read_text(encoding='utf-8-sig'))['audio']
    app.state.config["audio"].update(audio)
    app.state.sample_rate = int(audio.get("sample_rate", 48000))
    app.state.block_size = int(audio.get("block_size", 1024))
    speaker = app.pick_capture_speaker()
    endpoint = next(m for m in soundcard.all_microphones(include_loopback=True)
                    if m.isloopback and m.id == speaker.id)
    real_get = soundcard.get_microphone
    def verified(id, include_loopback):
        result = real_get(id=id, include_loopback=include_loopback)
        if not result.isloopback or result.id != endpoint.id:
            raise RuntimeError("Unverified loopback")
        return result
    stop = threading.Event()
    times, cpu, rates, counts = [], [], set(), []
    signal_seen = False
    feed = app.music.feed
    def measure(x, rate, now):
        nonlocal signal_seen
        if not signal_seen and (x.max() > .001 or x.min() < -.001):
            signal_seen = True
        times.append(now)
        cpu.append(time.thread_time())
        rates.add(rate)
        counts.append(len(x))
        feed(x, rate, now)
        if now-times[0] >= 12:
            stop.set()
    from unittest.mock import patch
    with (patch.object(app.music, "feed", measure),
          patch.object(soundcard, "get_microphone", verified),
          contextlib.redirect_stdout(io.StringIO())):
        worker = threading.Thread(target=app.audio_capture_thread,args=(stop,), daemon=True)
        worker.start()
        worker.join(20)
        stop.set()
        if worker.is_alive() or len(times)<2:
            raise RuntimeError("No complete loopback measurement")
    return dict(hop_gaps=summary([(b-a)*1000 for a,b in zip(times,times[1:])]),
                rates=list(rates), hop=counts[0], elapsed=round(times[-1]-times[0],3),
                cpu_ms_per_hop=round(1000*(cpu[-1]-cpu[0])/(len(cpu)-1),4),
                signal_seen=bool(signal_seen), stopped_cleanly=not worker.is_alive())


def models(folder):
    os.environ.update(NUMBA_CACHE_DIR=str(folder/'numba'), MPLCONFIGDIR=str(folder/'mpl'),
                      OPENBLAS_NUM_THREADS='1', OMP_NUM_THREADS='1', MKL_NUM_THREADS='1')
    sys.path.insert(0,str(ROOT))
    import audio_ml as ml
    import numpy as np
    report = {}
    for name,make,n,seconds in [('beatnet',lambda:ml.BeatNetBackend('cpu'),300,0),
                                ('madmom',ml.MadmomBackend,6,4),
                                ('panns',lambda:ml.PannsBackend('cpu',lambda _:None),10,2)]:
        if name=='panns' and not ml.panns_ready():
            report[name]='weights missing'
            continue
        try:
            model=make()
            run=getattr(model,{'beatnet':'step','madmom':'analyze','panns':'scores'}[name])
            x=np.zeros(seconds*model.rate if seconds else model.hop,dtype=np.float32)
            elapsed=[]
            for _ in range(n):
                start=time.perf_counter()
                result=run(x)
                elapsed.append((time.perf_counter()-start)*1000)
                if name=='panns' and (len(result)!=len(model.labels) or not np.isfinite(result).all()):
                    raise ValueError("Invalid scores")
            report[name]=summary(elapsed)
        except Exception as exc:
            report[name]=str(exc)[:250]
    return report


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('check',choices=['capture','models'])
    args=parser.parse_args()
    (ROOT/'build').mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=ROOT/'build',ignore_cleanup_errors=True) as tmp:
        with contextlib.redirect_stdout(io.StringIO()):
            report=(capture if args.check=='capture' else models)(Path(tmp))
        print(json.dumps(report))
