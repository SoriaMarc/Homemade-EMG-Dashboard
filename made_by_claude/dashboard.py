"""
MADE BY CLAUDE (AI assistant)

Real-time EMG dashboard.

    python made_by_claude/dashboard.py              # Arduino (auto-detects the port, else COM3)
    python made_by_claude/dashboard.py --port COM5
    python made_by_claude/dashboard.py --fake       # no hardware: hold SPACE to flex

Keys: C = calibrate, R = start/stop recording, SPACE = flex (simulated sensor only)
"""
from __future__ import annotations

import argparse
import csv
import sys
import time
from collections import deque
from pathlib import Path

import numpy as np
import pyqtgraph as pg
from pyqtgraph.Qt import QtCore, QtWidgets

from emg_core import (FS, ROOT, OFF_THRESHOLD, ON_THRESHOLD, Calibration, Calibrator,
                      FakeStream, Pipeline, add_stream_args, open_stream)

WINDOW_S = 6                    # seconds of history shown
N = WINDOW_S * FS
REC_DIR = ROOT / "recordings"

BG, PANEL, TEXT, MUTED = "#0f1115", "#171a21", "#e6e8eb", "#8b93a1"
RAW_C, ENV_C, ACCENT = "#5b8def", "#3ddc97", "#f5b942"


class Dashboard(QtWidgets.QMainWindow):
    def __init__(self, stream):
        super().__init__()
        self.stream = stream
        self.fake = isinstance(stream, FakeStream)
        self.calib = Calibration.load()
        self.pipe = Pipeline(self.calib or Calibration())
        self.calibrator: Calibrator | None = None
        self.flex_count = 0
        self.rate_times: deque[tuple[float, int]] = deque()
        self.rec_file = self.rec_writer = None
        self.rec_index = 0
        self.rec_t0 = 0.0

        self.raw = np.zeros(N)
        self.act = np.zeros(N)
        self.t = (np.arange(N) - N + 1) / FS

        self.setWindowTitle("EMG Live Dashboard")
        self.resize(1200, 700)
        self._build_ui()
        self._refresh_calib_label()

        self.timer = QtCore.QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(30)

    # ---------------------------------------------------------------- UI
    def _build_ui(self):
        central = QtWidgets.QWidget()
        central.setStyleSheet(f"background:{BG}; color:{TEXT};")
        root = QtWidgets.QHBoxLayout(central)
        root.setContentsMargins(16, 16, 16, 16)
        root.setSpacing(16)
        self.setCentralWidget(central)

        # left: banner + plots
        left = QtWidgets.QVBoxLayout()
        self.banner = QtWidgets.QLabel("")
        self.banner.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self.banner.setStyleSheet(f"font-size:22px; font-weight:600; color:{ACCENT};"
                                  f"background:{PANEL}; border-radius:8px; padding:10px;")
        self.banner.hide()
        left.addWidget(self.banner)

        pg.setConfigOptions(antialias=True, background=BG, foreground=MUTED)
        self.plots = pg.GraphicsLayoutWidget()
        self.plots.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)
        left.addWidget(self.plots, 1)
        root.addLayout(left, 1)

        p1 = self.plots.addPlot(row=0, col=0, title="Raw signal (ADC units)")
        p1.setYRange(0, 1023)
        p1.setXRange(self.t[0], 0, padding=0)
        p1.showGrid(x=True, y=True, alpha=0.15)
        p1.setMouseEnabled(False, False)
        p1.hideButtons()
        self.raw_curve = p1.plot(self.t, self.raw, pen=pg.mkPen(RAW_C, width=1.2))

        p2 = self.plots.addPlot(row=1, col=0, title="Muscle activation (RMS envelope, % of max)")
        p2.setYRange(0, 105, padding=0)
        p2.setXRange(self.t[0], 0, padding=0)
        p2.showGrid(x=True, y=True, alpha=0.15)
        p2.setMouseEnabled(False, False)
        p2.hideButtons()
        p2.setLabel("bottom", "time (s)")
        p2.setXLink(p1)
        for level, name in ((ON_THRESHOLD, "flex"), (OFF_THRESHOLD, "release")):
            p2.addItem(pg.InfiniteLine(pos=level * 100, angle=0,
                                       pen=pg.mkPen(ACCENT, width=1, style=QtCore.Qt.PenStyle.DashLine),
                                       label=name, labelOpts={"color": ACCENT, "position": 0.03}))
        fill = pg.mkBrush(61, 220, 151, 50)
        self.act_curve = p2.plot(self.t, self.act, pen=pg.mkPen(ENV_C, width=2),
                                 fillLevel=0, brush=fill)

        # right: big activation meter + info + buttons
        panel = QtWidgets.QFrame()
        panel.setFixedWidth(260)
        panel.setStyleSheet(f"QFrame{{background:{PANEL}; border-radius:12px;}}")
        side = QtWidgets.QVBoxLayout(panel)
        side.setContentsMargins(20, 20, 20, 20)
        side.setSpacing(12)
        root.addWidget(panel)

        title = QtWidgets.QLabel("ACTIVATION")
        title.setStyleSheet(f"color:{MUTED}; font-size:12px; letter-spacing:2px;")
        side.addWidget(title, alignment=QtCore.Qt.AlignmentFlag.AlignHCenter)

        self.pct = QtWidgets.QLabel("0%")
        self.pct.setStyleSheet("font-size:48px; font-weight:700;")
        side.addWidget(self.pct, alignment=QtCore.Qt.AlignmentFlag.AlignHCenter)

        self.meter = QtWidgets.QProgressBar()
        self.meter.setOrientation(QtCore.Qt.Orientation.Vertical)
        self.meter.setRange(0, 100)
        self.meter.setTextVisible(False)
        self.meter.setFixedWidth(70)
        self.meter.setMinimumHeight(220)
        self._meter_style(ENV_C)
        side.addWidget(self.meter, 1, alignment=QtCore.Qt.AlignmentFlag.AlignHCenter)

        self.flex_label = QtWidgets.QLabel("relaxed")
        self.flex_label.setStyleSheet(f"font-size:20px; font-weight:700; color:{MUTED};")
        side.addWidget(self.flex_label, alignment=QtCore.Qt.AlignmentFlag.AlignHCenter)

        self.info = QtWidgets.QLabel()
        self.info.setWordWrap(True)
        self.info.setStyleSheet(f"color:{MUTED}; font-size:12px;")
        side.addWidget(self.info)

        self.calib_btn = self._button("Calibrate  (C)", self.start_calibration)
        self.rec_btn = self._button("Record  (R)", self.toggle_recording)
        side.addWidget(self.calib_btn)
        side.addWidget(self.rec_btn)

    def _button(self, text, slot):
        b = QtWidgets.QPushButton(text)
        b.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)
        b.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        b.setStyleSheet(f"QPushButton{{background:#252a33; color:{TEXT}; border:none;"
                        f"border-radius:8px; padding:10px; font-size:14px;}}"
                        f"QPushButton:hover{{background:#2f3540;}}")
        b.clicked.connect(slot)
        return b

    def _meter_style(self, color):
        self.meter.setStyleSheet(
            f"QProgressBar{{background:#0f1115; border:none; border-radius:10px;}}"
            f"QProgressBar::chunk{{background:{color}; border-radius:10px;}}")

    def _refresh_calib_label(self):
        c = self.calib
        self.calib_text = f"rest {c.rest:.0f} · peak {c.peak:.0f}" if c else "press C to calibrate"

    # ----------------------------------------------------------- actions
    def start_calibration(self):
        self.calibrator = Calibrator()
        self.banner.show()

    def toggle_recording(self):
        if self.rec_file:
            self.rec_file.close()
            self.rec_file = self.rec_writer = None
            self.rec_btn.setText("Record  (R)")
            return
        REC_DIR.mkdir(exist_ok=True)
        path = REC_DIR / time.strftime("emg_%Y%m%d_%H%M%S.csv")
        self.rec_file = open(path, "w", newline="")
        self.rec_writer = csv.writer(self.rec_file)
        self.rec_writer.writerow(["sample", "t_wall_s", "raw", "envelope", "activation", "flexing"])
        self.rec_index, self.rec_t0 = 0, time.perf_counter()
        self.rec_btn.setText(f"■ Stop  ({path.name})")

    def keyPressEvent(self, e):
        if e.isAutoRepeat():
            return
        key = e.key()
        if key == QtCore.Qt.Key.Key_C:
            self.start_calibration()
        elif key == QtCore.Qt.Key.Key_R:
            self.toggle_recording()
        elif key == QtCore.Qt.Key.Key_Space and self.fake:
            self.stream.set_flex(1.0)

    def keyReleaseEvent(self, e):
        if not e.isAutoRepeat() and e.key() == QtCore.Qt.Key.Key_Space and self.fake:
            self.stream.set_flex(0.0)

    # -------------------------------------------------------------- loop
    def tick(self):
        samples = self.stream.read()
        now = time.perf_counter()

        if samples:
            envs, acts, flags, flexes = self.pipe.process(samples)
            self.flex_count += flexes
            k = min(len(samples), N)
            self.raw = np.concatenate([self.raw[k:], samples[-k:]])
            self.act = np.concatenate([self.act[k:], np.array(acts[-k:]) * 100])
            self.raw_curve.setData(self.t, self.raw)
            self.act_curve.setData(self.t, self.act)

            if self.rec_writer:
                t = now - self.rec_t0
                for x, e, a, f in zip(samples, envs, acts, flags):
                    self.rec_writer.writerow([self.rec_index, f"{t:.3f}", x, f"{e:.2f}", f"{a:.4f}", int(f)])
                    self.rec_index += 1

        if self.calibrator:
            self.calibrator.feed(samples)
            self.banner.setText(self.calibrator.message)
            if self.calibrator.done:
                if self.calibrator.result:
                    self.calib = self.calibrator.result
                    self.calib.save()
                    self.pipe.set_calibration(self.calib)
                    self._refresh_calib_label()
                QtCore.QTimer.singleShot(1500 if self.calibrator.result else 3000, self.banner.hide)
                self.calibrator = None

        # sample rate over the last second
        self.rate_times.append((now, len(samples)))
        while self.rate_times and now - self.rate_times[0][0] > 1.0:
            self.rate_times.popleft()
        span = now - self.rate_times[0][0] if len(self.rate_times) > 1 else 0
        rate = sum(n for _, n in list(self.rate_times)[1:]) / span if span else 0

        pct = round(self.pipe.activation * 100)
        self.pct.setText(f"{pct}%")
        self.meter.setValue(pct)
        flexing = self.pipe.flexing
        if flexing != getattr(self, "_shown_flexing", None):   # restyle only on change
            self._shown_flexing = flexing
            color = ACCENT if flexing else MUTED
            self.flex_label.setText("FLEX!" if flexing else "relaxed")
            self.flex_label.setStyleSheet(f"font-size:20px; font-weight:700; color:{color};")
            self._meter_style(ACCENT if flexing else ENV_C)

        source = self.stream.description
        if getattr(self.stream, "reconnecting", False):
            source += " · reconnecting…"
        self.info.setText(f"Source: {source}<br>Calibration: {self.calib_text}"
                          f"<br>Sample rate: {rate:.0f} Hz<br>Flexes: {self.flex_count}")

    def closeEvent(self, e):
        if self.rec_file:
            self.rec_file.close()
        self.stream.close()
        super().closeEvent(e)


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    add_stream_args(parser)
    args = parser.parse_args()

    app = QtWidgets.QApplication(sys.argv)
    try:
        stream = open_stream(args)
    except Exception as exc:
        QtWidgets.QMessageBox.critical(None, "EMG Dashboard",
                                       f"Could not open the serial port:\n{exc}\n\n"
                                       "Check the Arduino is plugged in and the Serial Monitor "
                                       "is closed, or run with --fake to try it without hardware.")
        return 1
    win = Dashboard(stream)
    win.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
