"""
MADE BY CLAUDE (AI assistant), built on top of the code in ../made_by_me

Building blocks for the EMG dashboard.

Signal chain:
    Arduino (analogRead A0, ~100 Hz)  ->  serial line per sample
    -> remove DC offset  ->  moving RMS (the "envelope")
    -> normalise between the calibrated rest and peak levels (activation 0..1)
    -> hysteresis trigger (a "flex" event)

Reading the Arduino uses connect() and read_value() from
made_by_me/sensor_reading.py. This file runs them in a background thread so
the plots never wait for the port, and reconnects if the USB connection drops.
"""
from __future__ import annotations

import json
import math
import random
import sys
import threading
import time
from collections import deque
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "made_by_me"))
import sensor_reading  # noqa: E402  (code from made_by_me/)

FS = 100                # Hz, rate of the Arduino sketch (one sample every 10 ms)
DEFAULT_PORT = sensor_reading.port
DEFAULT_BAUD = sensor_reading.baud
WINDOW_MS = 150         # moving-RMS window: longer = smoother but slower to react
ON_THRESHOLD = 0.40     # activation needed to count as a flex
OFF_THRESHOLD = 0.25    # activation must fall below this before the next flex

CALIB_FILE = ROOT / "calibration.json"


# --------------------------------------------------------------------------
# Input: real Arduino or a simulated muscle
# --------------------------------------------------------------------------
def find_port(default: str = DEFAULT_PORT) -> str:
    """Return the first port that looks like an Arduino, else the default."""
    try:
        from serial.tools import list_ports
    except ImportError:
        return default
    for p in list_ports.comports():
        desc = f"{p.description} {p.manufacturer or ''}".lower()
        if any(k in desc for k in ("arduino", "ch340", "usb serial", "usb-serial", "cp210")):
            return p.device
    return default


class SerialStream:
    """
    Reads one integer per line from the Arduino in a background thread.
    If the USB connection drops, it keeps retrying and resumes on its own.
    """

    def __init__(self, port: str | None = None, baud: int = DEFAULT_BAUD):
        self.fixed_port = port           # None = auto-detect again on reconnect
        self.baud = baud
        self.port = port or find_port()
        self.error: str | None = None
        self.reconnecting = False
        self.reconnects = 0
        self._queue: deque[int] = deque()
        self.ser = None
        self._open()                     # raises if the port can't be opened at start
        self._running = True
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    @property
    def description(self) -> str:
        return f"{self.port} @ {self.baud} baud"

    def _open(self) -> None:
        self.ser = sensor_reading.connect(self.port, self.baud)
        self.ser.reset_input_buffer()    # drop values sent before we were ready

    def _close_port(self) -> None:
        try:
            if self.ser is not None:
                self.ser.close()
        except Exception:
            pass
        self.ser = None

    def _run(self) -> None:
        while self._running:
            if self.ser is None:         # connection lost: try again every second
                try:
                    self.port = self.fixed_port or find_port()
                    self._open()
                    self.reconnecting, self.error = False, None
                    self.reconnects += 1
                except Exception as exc:
                    self.error = str(exc)
                    self._close_port()
                    time.sleep(1)
                continue
            try:
                value = sensor_reading.read_value(self.ser)
            except UnicodeDecodeError:   # half a line, e.g. just after connecting
                continue
            except Exception as exc:     # cable pulled, Arduino reset...
                self.error = str(exc)
                self.reconnecting = True
                self._close_port()
                continue
            if value is not None:
                self._queue.append(value)

    def read(self) -> list[int]:
        """Return every sample received since the last call."""
        out = []
        while self._queue:
            out.append(self._queue.popleft())
        return out

    def close(self) -> None:
        self._running = False
        self._close_port()


class FakeStream:
    """
    Simulated sensor for testing without hardware. Imitates the recorded
    dataset: exactly 0 at rest, bursts of rectified spikes when flexing.
    Call set_flex(0..1) (the apps bind this to the SPACE key).
    """

    def __init__(self, fs: int = FS):
        self.fs = fs
        self.description = "simulated sensor (hold SPACE to flex)"
        self.error = None
        self.target = 0.0
        self.level = 0.0
        self._t = time.perf_counter()

    def set_flex(self, level: float) -> None:
        self.target = level

    def read(self) -> list[int]:
        now = time.perf_counter()
        n = int((now - self._t) * self.fs)
        if n <= 0:
            return []
        self._t += n / self.fs
        out = []
        for _ in range(min(n, self.fs)):           # cap catch-up after a stall
            self.level += (self.target - self.level) * 0.15
            if self.level > 0.02 and random.random() < 0.6:
                v = abs(random.gauss(0, 380 * self.level))
            else:
                v = 0
            out.append(int(min(1023, v)))
        return out

    def close(self) -> None:
        pass


def add_stream_args(parser) -> None:
    parser.add_argument("--port", default=None,
                        help=f"serial port (default: auto-detect, else {DEFAULT_PORT})")
    parser.add_argument("--baud", type=int, default=DEFAULT_BAUD)
    parser.add_argument("--fake", action="store_true",
                        help="use a simulated sensor instead of the Arduino")


def open_stream(args):
    return FakeStream() if args.fake else SerialStream(args.port, args.baud)


# --------------------------------------------------------------------------
# Processing
# --------------------------------------------------------------------------
def window_len(fs: float = FS, window_ms: float = WINDOW_MS) -> int:
    return max(1, round(fs * window_ms / 1000))


def moving_rms(x, n: int) -> np.ndarray:
    """Moving RMS of an array (same length as x, causal window of n samples)."""
    x = np.asarray(x, dtype=float)
    if x.size == 0:
        return x
    sq = np.concatenate([np.zeros(n - 1), x * x])
    csum = np.cumsum(sq)
    csum[n:] = csum[n:] - csum[:-n]
    counts = np.minimum(np.arange(1, x.size + 1), n)
    return np.sqrt(csum[n - 1:] / counts)


class Envelope:
    """Sample-by-sample moving RMS after removing the DC offset."""

    def __init__(self, fs: float = FS, window_ms: float = WINDOW_MS, offset: float = 0.0):
        self.offset = offset
        self._sq: deque[float] = deque(maxlen=window_len(fs, window_ms))

    def update(self, x: float) -> float:
        v = x - self.offset
        self._sq.append(v * v)
        return math.sqrt(sum(self._sq) / len(self._sq))


@dataclass
class Calibration:
    offset: float = 0.0   # DC level at rest (~0 for an envelope sensor, ~512 for a raw one)
    rest: float = 0.0     # envelope level when relaxed
    peak: float = 300.0   # envelope level during a strong contraction

    def activation(self, env: float) -> float:
        span = max(self.peak - self.rest, 1e-6)
        return min(max((env - self.rest) / span, 0.0), 1.0)

    def save(self, path: Path | None = None) -> None:
        path = path or CALIB_FILE
        path.write_text(json.dumps(asdict(self), indent=2))

    @classmethod
    def load(cls, path: Path | None = None) -> "Calibration | None":
        path = path or CALIB_FILE
        try:
            return cls(**json.loads(path.read_text()))
        except (OSError, ValueError, TypeError):
            return None


class Trigger:
    """Hysteresis: fires once when activation rises above `on`, re-arms below `off`."""

    def __init__(self, on: float = ON_THRESHOLD, off: float = OFF_THRESHOLD):
        self.on, self.off = on, off
        self.active = False

    def update(self, a: float) -> bool:
        if not self.active and a >= self.on:
            self.active = True
            return True
        if self.active and a <= self.off:
            self.active = False
        return False


class Pipeline:
    """Envelope + calibration + trigger, fed with batches of raw samples."""

    def __init__(self, calib: Calibration, fs: float = FS, window_ms: float = WINDOW_MS):
        self.calib = calib
        self.env = Envelope(fs, window_ms, calib.offset)
        self.trigger = Trigger()
        self.envelope = 0.0
        self.activation = 0.0

    def set_calibration(self, calib: Calibration) -> None:
        self.calib = calib
        self.env.offset = calib.offset

    @property
    def flexing(self) -> bool:
        return self.trigger.active

    def process(self, samples):
        """Return (envelopes, activations, flexing_flags, number_of_new_flexes)."""
        envs, acts, flags, flexes = [], [], [], 0
        for x in samples:
            self.envelope = self.env.update(x)
            self.activation = self.calib.activation(self.envelope)
            flexes += self.trigger.update(self.activation)
            envs.append(self.envelope)
            acts.append(self.activation)
            flags.append(self.trigger.active)
        return envs, acts, flags, flexes


class Calibrator:
    """
    Guided two-step calibration: relax, then squeeze as hard as you can.
    Feed it raw samples; when `done` is True, `result` holds the Calibration
    (or None and `error` explains why).
    """

    STEPS = [
        ("wait", "Get ready to RELAX", 2.0),
        ("rest", "RELAX your muscle", 3.0),
        ("wait", "Get ready to SQUEEZE", 2.0),
        ("peak", "SQUEEZE as hard as you can", 3.0),
    ]

    def __init__(self, fs: float = FS, window_ms: float = WINDOW_MS):
        self.fs, self.n = fs, window_len(fs, window_ms)
        self.step, self.count = 0, 0
        self.data = {"rest": [], "peak": []}
        self.done = False
        self.result: Calibration | None = None
        self.error: str | None = None

    @property
    def message(self) -> str:
        if self.done:
            return self.error or "Calibration saved"
        kind, text, dur = self.STEPS[self.step]
        return f"{text}  ({max(0.0, dur - self.count / self.fs):.1f} s)"

    @property
    def phase(self) -> str:
        return "done" if self.done else self.STEPS[self.step][0]

    @property
    def progress(self) -> float:
        if self.done:
            return 1.0
        total = sum(d for _, _, d in self.STEPS) * self.fs
        before = sum(d for _, _, d in self.STEPS[: self.step]) * self.fs
        return (before + self.count) / total

    def feed(self, samples) -> None:
        for x in samples:
            if self.done:
                return
            kind, _, dur = self.STEPS[self.step]
            if kind in self.data:
                self.data[kind].append(x)
            self.count += 1
            if self.count >= dur * self.fs:
                self.step, self.count = self.step + 1, 0
                if self.step == len(self.STEPS):
                    self._finish()

    def _finish(self) -> None:
        self.done = True
        rest = np.array(self.data["rest"], dtype=float)
        peak = np.array(self.data["peak"], dtype=float)
        offset = float(np.median(rest))
        rest_env = float(np.percentile(moving_rms(rest - offset, self.n), 90))
        peak_env = float(np.percentile(moving_rms(peak - offset, self.n), 90))
        if peak_env < rest_env * 1.5 + 5:
            self.error = "No clear contraction detected - check the electrodes and try again"
            return
        self.result = Calibration(offset=offset, rest=rest_env, peak=peak_env)
