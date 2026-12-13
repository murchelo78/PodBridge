from __future__ import annotations

import sys

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from podbridge import APP_NAME
from podbridge.app import AppContext
from podbridge.ui.controller import Controller
from podbridge.ui.main_window import MainWindow


def build_window(ctx: AppContext) -> tuple[MainWindow, Controller]:
    controller = Controller(ctx)
    window = MainWindow(ctx, controller)
    return window, controller


def run_gui(ctx: AppContext) -> int:
    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    app = QApplication.instance() or QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    window, controller = build_window(ctx)
    window.show()
    controller.start()
    return app.exec()
