import signal
import sys

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from .window import MainWindow


def main():
    app = QApplication(sys.argv)
    app.setApplicationName('owly-gui')
    app.setApplicationDisplayName('Owly')
    app.setDesktopFileName('io.github.prtg37.OwlyGui')
    window = MainWindow()
    window.show()
    # Ctrl-C in a terminal closes the window, which gives the radio back.
    signal.signal(signal.SIGINT, lambda *_: window.close())
    signal.signal(signal.SIGTERM, lambda *_: window.close())
    pulse = QTimer(interval=200, timeout=lambda: None)
    pulse.start()
    return app.exec()


if __name__ == '__main__':
    sys.exit(main())
