from __future__ import annotations

from dataclasses import replace

from PySide6.QtWidgets import (QAbstractSpinBox, QFrame, QScrollArea, QCheckBox, QComboBox, QDoubleSpinBox, QGridLayout, QHBoxLayout, QLineEdit,
                               QMessageBox, QPushButton, QSpinBox, QVBoxLayout, QWidget)

from podbridge.localization.i18n import tr
from podbridge.rockbox import eq_files
from podbridge.rockbox import equalizer as eq
from podbridge.ui.controller import Controller
from podbridge.ui.widgets.basic import card, label
from podbridge.ui.widgets.eqcurve import EqCurve

_BAND_NAMES = ("eq.band_low", "eq.band_peak1", "eq.band_peak2", "eq.band_peak3", "eq.band_high")


class EqualizerPage(QWidget):
    """5-band Rockbox equalizer editor (Experimental: not yet verified on hardware)."""

    def __init__(self, controller: Controller) -> None:
        super().__init__()
        self.controller = controller
        self._preset = eq.Preset()
        self._busy = False
        inner = QWidget()
        inner.setObjectName("eqInner")
        root = QVBoxLayout(inner)
        root.setContentsMargins(28, 24, 28, 24)
        root.setSpacing(12)
        title = QHBoxLayout()
        title.addWidget(label(tr("nav.equalizer"), "title"))
        title.addWidget(label(tr("eq.experimental"), "muted"))
        title.addStretch()
        root.addLayout(title)
        root.addWidget(label(tr("eq.note"), "muted", wrap=True))

        panel = card()
        col = QVBoxLayout(panel)
        col.setContentsMargins(18, 16, 18, 16)
        col.setSpacing(10)

        top = QHBoxLayout()
        self.presets = QComboBox()
        self.presets.currentIndexChanged.connect(self._preset_chosen)
        self.btn_current = QPushButton(tr("eq.load_current"))
        self.btn_current.clicked.connect(self._load_current)
        self.enabled = QCheckBox(tr("eq.enabled"))
        self.enabled.setChecked(True)
        self.enabled.toggled.connect(lambda on: self._set(replace(self._preset, enabled=bool(on)), redraw=False))
        top.addWidget(label(tr("eq.preset"), "muted"))
        top.addWidget(self.presets, 1)
        top.addWidget(self.btn_current)
        top.addWidget(self.enabled)
        col.addLayout(top)

        self.curve = EqCurve()
        self.curve.changed.connect(lambda p: self._set(p, from_curve=True))
        col.addWidget(self.curve)

        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        for c, key in enumerate(("eq.col_band", "eq.col_cutoff", "eq.col_q", "eq.col_gain")):
            grid.addWidget(label(tr(key), "muted"), 0, c)
        self.cutoff: list[QSpinBox] = []
        self.q: list[QDoubleSpinBox] = []
        self.gain: list[QDoubleSpinBox] = []
        for i, name in enumerate(_BAND_NAMES):
            c = QSpinBox()
            c.setRange(*eq.CUTOFF_RANGE)
            c.setSuffix(" Hz")
            q = QDoubleSpinBox()
            q.setRange(eq.Q_RANGE[0] / 10, eq.Q_RANGE[1] / 10)
            q.setSingleStep(0.1)
            q.setDecimals(1)
            g = QDoubleSpinBox()
            g.setRange(-eq.GAIN_LIMIT / 10, eq.GAIN_LIMIT / 10)
            g.setSingleStep(0.1)
            g.setDecimals(1)
            g.setSuffix(" dB")
            for w in (c, q, g):
                w.valueChanged.connect(self._spin_changed)
            self.cutoff.append(c)
            self.q.append(q)
            self.gain.append(g)
            grid.addWidget(label(f"{i + 1}. {tr(name)}"), i + 1, 0)
            grid.addWidget(c, i + 1, 1)
            grid.addWidget(q, i + 1, 2)
            grid.addWidget(g, i + 1, 3)
        col.addLayout(grid)

        pre = QHBoxLayout()
        self.auto = QCheckBox(tr("eq.auto_precut"))
        self.auto.setChecked(True)
        self.auto.toggled.connect(lambda _on: self._set(self._preset))
        self.precut = QDoubleSpinBox()
        self.precut.setRange(0, eq.PRECUT_LIMIT / 10)
        self.precut.setDecimals(1)
        self.precut.setSingleStep(0.1)
        self.precut.setPrefix("-")
        self.precut.setSuffix(" dB")
        self.precut.valueChanged.connect(self._spin_changed)
        self.boost = label("", "muted")
        pre.addWidget(label(tr("eq.precut"), "muted"))
        pre.addWidget(self.precut)
        pre.addWidget(self.auto)
        pre.addWidget(self.boost, 1)
        col.addLayout(pre)

        save = QHBoxLayout()
        self.name = QLineEdit()
        self.name.setPlaceholderText(tr("eq.name_placeholder"))
        self.btn_save = QPushButton(tr("eq.save"))
        self.btn_save.setProperty("primary", True)
        self.btn_save.clicked.connect(self._save)
        save.addWidget(self.name, 1)
        save.addWidget(self.btn_save)
        col.addLayout(save)
        self.status = label("", "muted", wrap=True)
        col.addWidget(self.status)
        root.addWidget(panel)
        root.addStretch()

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidget(inner)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(scroll)
        for box in (*self.cutoff, *self.q, *self.gain, self.precut):
            box.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)

        controller.active_device_changed.connect(lambda _d: self._reload_presets())
        self._reload_presets()
        self._set(eq.Preset())

    # ---- state
    def preset(self) -> eq.Preset:
        return self._preset

    def _set(self, preset: eq.Preset, *, from_curve: bool = False, redraw: bool = True) -> None:
        if self.auto.isChecked():
            preset = replace(preset, precut=eq.auto_precut(preset))
        self._preset = preset
        self._busy = True
        try:
            for i, b in enumerate(preset.bands):
                self.cutoff[i].setValue(b.cutoff)
                self.q[i].setValue(b.q / 10)
                self.gain[i].setValue(b.gain / 10)
            self.precut.setValue(preset.precut / 10)
            self.precut.setEnabled(not self.auto.isChecked())
            self.enabled.setChecked(preset.enabled)
        finally:
            self._busy = False
        if redraw and not from_curve:
            self.curve.set_preset(preset)
        elif from_curve:
            self.curve.set_preset(preset)
        peak = max(eq.response_db(preset, eq.log_grid(240)))
        self.boost.setText(tr("eq.boost", boost=f"{max(peak, 0):.1f}", precut=f"{preset.precut / 10:.1f}"))

    def _spin_changed(self, _v: float) -> None:
        if self._busy:
            return
        bands = tuple(eq.Band(self.cutoff[i].value(), round(self.q[i].value() * 10), round(self.gain[i].value() * 10)).clamped()
                      for i in range(5))
        precut = round(self.precut.value() * 10)
        self._set(eq.Preset(self.enabled.isChecked(), precut, bands))

    # ---- presets
    def _reload_presets(self) -> None:
        self.presets.blockSignals(True)
        self.presets.clear()
        self.presets.addItem(tr("eq.choose"), None)
        for name, p in eq.BUILTIN.items():
            self.presets.addItem(f"{tr('eq.builtin')}: {name}", ("builtin", name))
        device = self.controller.active_device()
        if device is not None:
            for name, path in eq_files.list_presets(device).items():
                self.presets.addItem(f"{tr('eq.on_ipod')}: {name}", ("file", str(path)))
        self.presets.blockSignals(False)

    def _preset_chosen(self, _i: int) -> None:
        data = self.presets.currentData()
        if not data:
            return
        kind, ref = data
        try:
            if kind == "builtin":
                self._set(eq.BUILTIN[ref])
                self.name.setText(ref)
            else:
                from pathlib import Path
                self._set(eq_files.read_preset(Path(ref)))
                self.name.setText(Path(ref).stem)
        except OSError as exc:
            self.status.setText(tr("eq.read_failed", error=str(exc)))

    def _load_current(self) -> None:
        device = self.controller.active_device()
        preset = eq_files.read_current(device) if device else None
        if preset is None:
            self.status.setText(tr("eq.no_device"))
            return
        self._set(preset)
        self.status.setText(tr("eq.loaded_current"))

    def _save(self) -> None:
        device = self.controller.active_device()
        if device is None:
            self.status.setText(tr("eq.no_device"))
            return
        name = self.name.text().strip() or "PodBridge"
        try:
            path = eq_files.write_preset(device, name, self._preset)
        except (OSError, ValueError) as exc:
            self.status.setText(tr("eq.save_failed", error=str(exc)))
            return
        self.status.setText(tr("eq.saved", name=path.stem))
        self._reload_presets()

    def apply_tokens(self, t) -> None:
        self.curve.set_colors(t.surface, t.border, t.muted, t.accent)
