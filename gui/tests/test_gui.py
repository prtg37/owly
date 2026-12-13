"""The GUI against tests/fake_owly.py, headless: `python3 -m unittest discover -s gui/tests`."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
os.environ['OWLY_BIN'] = str(HERE / 'fake_owly.py')

from PySide6.QtCore import QCoreApplication, QElapsedTimer, QSettings  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from owly_gui.backend import Command, Session  # noqa: E402
from owly_gui.window import MainWindow  # noqa: E402

app = QApplication.instance() or QApplication([])


def wait_for(condition, ms=5000):
    timer = QElapsedTimer()
    timer.start()
    while not condition():
        if timer.elapsed() > ms:
            raise AssertionError('timed out')
        QCoreApplication.processEvents()
    return True


class Base(unittest.TestCase):
    def setUp(self):
        os.environ.pop('FAKE_OWLY_MODE', None)
        self.dir = tempfile.TemporaryDirectory()
        self.folder = Path(self.dir.name)
        QSettings.setDefaultFormat(QSettings.Format.IniFormat)
        QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, self.dir.name)

    def tearDown(self):
        self.dir.cleanup()


class CommandTests(Base):
    def test_events_and_exit(self):
        events, exits = [], []
        command = Command(['browse', '--json'])
        command.event.connect(events.append)
        command.exited.connect(lambda code, error: exits.append(code))
        command.start()
        wait_for(lambda: exits)
        self.assertEqual(exits, [0])
        self.assertEqual([e['name'] for e in events], ['Test iPhone', 'Test iPhone', "Jane's iPad"])

    def test_the_last_diagnostic_is_the_error(self):
        exits = []
        command = Command(['send', '--json', '--to', 'nobody', '--', '/etc/hostname'])
        command.exited.connect(lambda code, error: exits.append((code, error)))
        command.start()
        wait_for(lambda: exits)
        self.assertEqual(exits, [(2, "no receiver 'nobody' answered")])

    def test_a_missing_binary_is_reported(self):
        exits = []
        command = Command(['doctor'], program='/nonexistent/owly')
        command.exited.connect(lambda code, error: exits.append((code, error)))
        command.start()
        wait_for(lambda: exits)
        self.assertEqual(exits[0][0], -1)
        self.assertIn("couldn't run", exits[0][1])


class SessionTests(Base):
    def start(self):
        session = Session()
        states = []
        session.state_changed.connect(lambda state, detail: states.append((state, detail)))
        session.start(self.folder, 'Test PC')
        return session, states

    def test_up_request_accept_down(self):
        session, states = self.start()
        requests, received = [], []
        session.request.connect(requests.append)
        session.received.connect(received.append)
        wait_for(lambda: session.state == Session.ON)
        wait_for(lambda: requests)
        self.assertEqual(requests[0]['sender'], 'Test iPhone')
        session.answer(1, True)
        wait_for(lambda: received)
        self.assertEqual(received[0]['paths'], [str(self.folder / 'photo.jpg')])
        session.stop()
        wait_for(lambda: session.state == Session.OFF)
        self.assertEqual(states[-1], (Session.OFF, ''))

    def test_a_failing_radio_ends_off_with_its_reason(self):
        os.environ['FAKE_OWLY_MODE'] = 'radio-fails'
        session, states = self.start()
        wait_for(lambda: session.state == Session.OFF and len(states) > 1)
        self.assertEqual(states[-1], (Session.OFF, 'this card is known not to work'))

    def test_a_radio_that_drops_takes_the_receiver_down(self):
        os.environ['FAKE_OWLY_MODE'] = 'radio-drops'
        session, states = self.start()
        wait_for(lambda: session.state == Session.ON)
        wait_for(lambda: session.state == Session.OFF)
        self.assertEqual(states[-1], (Session.OFF, 'the radio went down: link lost'))

    def test_quitting_waits_for_both_children(self):
        session, _ = self.start()
        wait_for(lambda: session.state == Session.ON)
        radio, receiver = session.radio, session.receiver
        session.wait_stopped(5000)
        self.assertFalse(radio.running())
        self.assertFalse(receiver.running())
        self.assertEqual(session.state, Session.OFF)


class WindowTests(Base):
    def test_browse_dedupes_and_send_reports_delivery(self):
        window = MainWindow()
        window.folder.setText(str(self.folder))
        window._toggle()
        wait_for(lambda: window.session.state == Session.ON)
        wait_for(lambda: window.dialogs)
        window.dialogs[1]._decide(True)
        wait_for(lambda: window.history.count() == 1)
        self.assertIn('photo.jpg — from Test iPhone', window.history.item(0).text())

        window._browse()
        wait_for(lambda: window.browse_button.isEnabled())
        self.assertEqual([window.devices.item(i).text() for i in range(window.devices.count())],
                         ['Test iPhone', "Jane's iPad"])
        sample = self.folder / 'sample.txt'
        sample.write_text('hello')
        window.files.add([sample, sample])
        self.assertEqual(window.files.count(), 1)
        self.assertTrue(window.send_button.isEnabled())
        window._send()
        wait_for(lambda: window.sending is None)
        self.assertEqual(window.send_status.text(), 'Delivered.')
        self.assertEqual(window.files.count(), 0)
        window.close()
        self.assertEqual(window.session.state, Session.OFF)

    def test_the_card_report_shows_why(self):
        window = MainWindow()
        wait_for(lambda: 'Known not to work' in window.card.text())
        self.assertTrue(window.banner.isVisibleTo(window))
        self.assertIn('href="https://example.org/40"', window.card.text())
        window.close()


if __name__ == '__main__':
    unittest.main()
