"""One-time setup for the optional ML music analysis (audio_ml.py).

Run it once before the first start, from the repo root:

    python setup_ml.py            # check packages, download the model weights
    python setup_ml.py --install  # also pip install requirements-ml.txt first

It downloads the PANNs weights (327 MB) with a progress bar, from a fast
mirror first and Zenodo as fallback, and checks the file against the
official MD5. After that the app starts the sound tagger straight from disk
instead of downloading in the background on first use. Running it again is
safe: finished downloads are skipped and interrupted ones resume.
"""

from __future__ import annotations

import argparse
import importlib.util
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

import audio_ml  # noqa: E402

# (label, modules it needs, what it is for)
PARTS = [
    ("BeatNet beat tracker", ("BeatNet", "madmom", "torch", "librosa"), "beats"),
    ("madmom beat tracker", ("madmom",), "beats"),
    ("PANNs sound tagger", ("torch", "panns_inference"), "tags"),
    ("YAMNet sound tagger", ("tensorflow", "tensorflow_hub"), "tags"),
]


def missing(modules: tuple[str, ...]) -> list[str]:
    out = []
    for name in modules:
        try:
            if importlib.util.find_spec(name) is None:
                out.append(name)
        except (ImportError, ValueError):
            out.append(name)
    return out


def report_packages() -> dict[str, bool]:
    print("Packages:")
    ready: dict[str, bool] = {}
    for label, modules, _kind in PARTS:
        gone = missing(modules)
        ready[label] = not gone
        status = "ok" if not gone else "missing " + ", ".join(gone)
        print(f"  {label:<22} {status}")
    return ready


def pip(*args: str) -> bool:
    cmd = [sys.executable, "-m", "pip", "install", *args]
    print("\n$ " + " ".join(cmd))
    return subprocess.call(cmd) == 0


def install() -> None:
    if sys.version_info >= (3, 13):
        print(
            f"Note: Python {sys.version_info.major}.{sys.version_info.minor} is newer than some ML "
            "packages support yet. If torch has no wheel for it, use Python 3.12 in a venv."
        )
    pip("cython", "numpy")
    if pip("-r", str(ROOT / "requirements-ml.txt")):
        return
    print(
        "\npip stopped on one of the packages. Common fixes (see README, Music analysis):\n"
        "  madmom build fails:  python -m pip install --no-build-isolation "
        "git+https://github.com/CPJKU/madmom.git\n"
        "  BeatNet pins refused: python -m pip install --no-deps BeatNet\n"
        "Then run python setup_ml.py again."
    )


class Bar:
    """One-line terminal progress bar: [#####-----] 45%  148/327 MB  6.2 MB/s  ETA 0:29"""

    def __init__(self) -> None:
        self.last = 0.0

    def __call__(self, have: int, total: int | None, rate: float) -> None:
        now = time.monotonic()
        if now - self.last < 0.2 and (total is None or have < total):
            return
        self.last = now
        mb = 1_000_000
        if total:
            frac = min(1.0, have / total)
            filled = int(30 * frac)
            line = f"  [{'#' * filled}{'-' * (30 - filled)}] {int(100 * frac):3d}%  {have // mb}/{total // mb} MB"
        else:
            line = f"  {have // mb} MB"
        if rate > 0:
            line += f"  {rate / mb:.1f} MB/s"
            if total:
                eta = int((total - have) / rate)
                line += f"  ETA {eta // 60}:{eta % 60:02d}"
        sys.stdout.write("\r" + line.ljust(78))
        sys.stdout.flush()


def fetch_panns() -> bool:
    print("\nPANNs weights:")
    if audio_ml.panns_ready():
        print(f"  already in {audio_ml.PANNS_DATA_DIR}")
        return True

    def source(url: str) -> None:
        host = url.split("/")[2]
        print(f"  from {host} -> {audio_ml.PANNS_CHECKPOINT}")

    try:
        audio_ml.fetch_panns(on_bytes=Bar(), on_source=source)
    except KeyboardInterrupt:
        print("\n  Paused. Run python setup_ml.py again to resume.")
        return False
    except RuntimeError as exc:
        print(f"\n  Download failed: {exc}")
        print(
            "  You can also download Cnn14_mAP=0.431.pth in a browser from\n"
            f"  {audio_ml.PANNS_CHECKPOINT_URL}\n"
            f"  and put it in {audio_ml.PANNS_DATA_DIR}"
        )
        return False
    print("\n  done, checksum ok")
    return True


def fetch_yamnet() -> bool:
    print("\nYAMNet model:")
    cache = audio_ml.use_project_tfhub_cache()
    try:
        import tensorflow_hub as hub

        hub.load(audio_ml.YAMNET_URL)
    except Exception as exc:  # noqa: BLE001
        print(f"  failed: {type(exc).__name__}: {exc}")
        return False
    print(f"  cached in {cache}")
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--install", action="store_true", help="pip install requirements-ml.txt first")
    parser.add_argument("--no-models", action="store_true", help="skip the model downloads")
    args = parser.parse_args()

    if args.install:
        install()
        print()
    ready = report_packages()
    ok = True
    if not args.no_models:
        # The PANNs weights are plain files, so they are fetched even before
        # torch is installed; the app finds them once it is.
        ok = fetch_panns()
        if ready["YAMNet sound tagger"]:
            ok = fetch_yamnet() and ok
    if not any(ready.values()):
        print("\nNo ML packages yet. Install them with: python setup_ml.py --install")
    print("\nStart the app with: python run.py" if ok else "")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
