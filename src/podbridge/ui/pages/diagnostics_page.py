from __future__ import annotations

import html
from pathlib import Path

from PySide6.QtWidgets import (QFileDialog, QFrame, QHBoxLayout, QMessageBox, QPushButton, QTextBrowser, QVBoxLayout, QWidget)

from podbridge.core.tasks import TaskState
from podbridge.diagnostics.checks import Finding, run_checks
from podbridge.localization.i18n import tr
from podbridge.ui.controller import Controller
from podbridge.ui.widgets.basic import fit_button, label

_ICON = {"ok": "●", "info": "●", "warn": "▲", "error": "✖"}
_COLOR = {"ok": "#3fbf6f", "info": "#6aa6ff", "warn": "#f5b83d", "error": "#ff5a5f"}
_ORDER = {"error": 0, "warn": 1, "info": 2, "ok": 3}


def finding_text(f: Finding) -> str:
    return tr(f"diag.f.{f.code}", **f.params)


class DiagnosticsPage(QWidget):
    """Read-only health check of the connected iPod."""

    def __init__(self, controller: Controller) -> None:
        super().__init__()
        self.controller = controller
        self.findings: list[Finding] = []
        self._busy = False
        self._waiting_for_scan = False
        root = QVBoxLayout(self)
        root.setContentsMargins(28, 24, 28, 24)
        head = QHBoxLayout()
        head.addWidget(label(tr("nav.diagnostics"), "title"))
        head.addStretch()
        self.status = label("", "muted")
        head.addWidget(self.status)
        root.addLayout(head)
        root.addWidget(label(tr("diag.intro"), "muted", wrap=True))
        bar = QHBoxLayout()
        self.run_btn = QPushButton(tr("diag.run"))
        self.run_btn.setProperty("primary", True)
        self.export_btn = QPushButton(tr("diag.export"))
        self.repair_btn = QPushButton(tr("diag.repair"))
        for b in (self.run_btn, self.repair_btn, self.export_btn):
            fit_button(b)
            bar.addWidget(b)
        bar.addStretch()
        root.addLayout(bar)
        self.summary = label("", None, wrap=True)
        root.addWidget(self.summary)
        self.view = QTextBrowser()
        self.view.setFrameShape(QFrame.Shape.NoFrame)
        self.view.setStyleSheet("QTextBrowser { background: transparent; }")
        root.addWidget(self.view, 1)

        self.run_btn.clicked.connect(self.run)
        self.export_btn.clicked.connect(self._export)
        self.repair_btn.clicked.connect(self._repair)
        controller.device_library_scanning.connect(self._scan_state)
        controller.active_device_changed.connect(lambda _d: self._reset())
        self._reset()

    def _reset(self) -> None:
        self.findings = []
        self._render()
        device = self.controller.active_device() is not None
        self.summary.setText("" if device else tr("diag.no_device"))
        self._update_buttons()

    def _update_buttons(self) -> None:
        self.run_btn.setEnabled(self.controller.active_device() is not None and not self._busy)
        self.export_btn.setEnabled(bool(self.findings))
        self.repair_btn.setEnabled(any(f.code == "playlists_broken" for f in self.findings) and not self._busy)

    # ------------------------------------------------------------------
    def run(self) -> None:
        device = self.controller.active_device()
        if device is None or self._busy:
            return
        if self.controller.device_tracks(device.uid) is None:  # the file checks need a scan first
            self._waiting_for_scan = True
            self._busy = True
            self.status.setText(tr("diag.running"))
            self._update_buttons()
            self.controller.scan_device_library()
            return
        self._start(device)

    def _scan_state(self, scanning: bool) -> None:
        if scanning or not self._waiting_for_scan:
            return
        self._waiting_for_scan = False
        device = self.controller.active_device()
        self._busy = False
        if device is not None:
            self._start(device)

    def _start(self, device) -> None:
        self._busy = True
        self.status.setText(tr("diag.running"))
        self._update_buttons()
        tracks = self.controller.device_tracks(device.uid)

        def done(info) -> None:
            self._busy = False
            self.status.setText("")
            if info.state is TaskState.SUCCEEDED:
                self.findings = sorted(info.result, key=lambda f: _ORDER.get(f.severity, 9))
            else:
                self.findings = []
                self.controller.message.emit(tr("diag.failed", error=info.error or "?"))
            self._render()
            self._update_buttons()

        self.controller.run_job(tr("diag.task"), lambda t: run_checks(device, tracks, t.token), done)

    def _render(self) -> None:
        errors = sum(1 for f in self.findings if f.severity == "error")
        warns = sum(1 for f in self.findings if f.severity == "warn")
        if self.findings:
            self.summary.setText(tr("diag.summary", errors=errors, warnings=warns)
                                 + (" " + tr("diag.all_good") if not errors and not warns else ""))
        rows = "".join(
            f'<p style="margin: 0 0 12px 0;"><span style="color:{_COLOR[f.severity]}; font-size:16px;">'
            f'{_ICON[f.severity]}</span>&nbsp;&nbsp;{html.escape(finding_text(f))}</p>' for f in self.findings)
        self.view.setHtml(f'<div style="font-size:14px;">{rows}</div>')

    def confirm(self, text: str) -> bool:
        """Ask the user. Overridable in tests."""
        return QMessageBox.question(self, tr("diag.repair"), text) == QMessageBox.StandardButton.Yes

    def _repair(self) -> None:
        if self._busy or not self.confirm(tr("diag.repair_confirm")):
            return
        self._busy = True
        self._update_buttons()

        def done(info) -> None:
            self._busy = False
            if info.state is TaskState.SUCCEEDED:
                fixed, left = info.result
                self.controller.message.emit(tr("diag.repaired", fixed=fixed, left=left))
            else:
                self.controller.message.emit(tr("diag.failed", error=info.error or "?"))
            self.run()

        self.controller.repair_playlists(done)

    def report_text(self) -> str:
        device = self.controller.active_device()
        lines = [f"PodBridge diagnostics - {device.name if device else '?'}", ""]
        for f in self.findings:
            lines.append(f"[{tr('diag.sev.' + f.severity)}] {finding_text(f)}")
        return "\n".join(lines) + "\n"

    def choose_path(self) -> Path | None:
        """Where to save the report. Overridable in tests."""
        name, _ = QFileDialog.getSaveFileName(self, tr("diag.export"), "podbridge-diagnostics.txt", "Text (*.txt)")
        return Path(name) if name else None

    def _export(self) -> None:
        path = self.choose_path()
        if path is None:
            return
        try:
            path.write_text(self.report_text(), encoding="utf-8")
            self.controller.message.emit(tr("diag.exported", path=str(path)))
        except OSError as exc:
            self.controller.message.emit(tr("diag.failed", error=str(exc)))
