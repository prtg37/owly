"""Owly's CLI as Qt objects. Each command is a child process that speaks
JSON Lines on stdout (docs/cli-json.md) and diagnostics on stderr."""

import json
import os
import shutil
from pathlib import Path

from PySide6.QtCore import QObject, QProcess, QTimer, Signal


def owly_binary():
    """$OWLY_BIN, else this checkout's release build, else `owly` on PATH.
    The checkout's build comes first because it has `send --json`."""
    if os.environ.get('OWLY_BIN'):
        return os.environ['OWLY_BIN']
    built = Path(__file__).resolve().parents[2] / 'target' / 'release' / 'owly'
    if built.is_file():
        return str(built)
    return shutil.which('owly') or 'owly'


class Command(QObject):
    """One `owly` invocation. Emits each JSON event and each stderr line, then
    `exited` with the exit code (-1 if it never ran or crashed) and its last
    diagnostic line."""

    event = Signal(dict)
    log = Signal(str)
    exited = Signal(int, str)

    def __init__(self, args, parent=None, keep_stdin=False, program=None):
        super().__init__(parent)
        self.args = list(args)
        self.keep_stdin = keep_stdin
        self.program = program or owly_binary()
        self.stdout = b''
        self.last_error = ''
        self._out = b''
        self._err = b''
        self._done = False
        self.proc = QProcess(self)
        self.proc.readyReadStandardOutput.connect(self._read_stdout)
        self.proc.readyReadStandardError.connect(self._read_stderr)
        self.proc.finished.connect(self._finished)
        self.proc.errorOccurred.connect(self._error)

    def start(self):
        self.log.emit(f'$ owly {" ".join(self.args)}')
        self.proc.start(self.program, self.args)
        if not self.keep_stdin:
            self.proc.closeWriteChannel()

    def running(self):
        return self.proc.state() != QProcess.ProcessState.NotRunning

    def write(self, obj):
        self.proc.write((json.dumps(obj, separators=(',', ':')) + '\n').encode())

    def close_input(self):
        self.proc.closeWriteChannel()

    def terminate(self):
        if self.running():
            self.proc.terminate()

    def _read_stdout(self):
        data = bytes(self.proc.readAllStandardOutput())
        self.stdout += data
        self._out += data
        *lines, self._out = self._out.split(b'\n')
        for line in lines:
            self._line(line)

    def _line(self, raw):
        text = raw.decode('utf-8', 'replace').strip()
        if not text:
            return
        try:
            value = json.loads(text)
        except ValueError:
            # Multi-line JSON (doctor) is parsed whole from self.stdout instead.
            return
        if isinstance(value, dict) and isinstance(value.get('event'), str):
            self.event.emit(value)

    def _read_stderr(self):
        self._err += bytes(self.proc.readAllStandardError())
        *lines, self._err = self._err.split(b'\n')
        for line in lines:
            self._diagnostic(line)

    def _diagnostic(self, raw):
        # Progress lines rewrite themselves with \r; keep the latest.
        text = raw.decode('utf-8', 'replace').split('\r')[-1].strip()
        if not text:
            return
        self.last_error = text.removeprefix('owly: ')
        self.log.emit(text)

    def _finished(self, code, status):
        self._read_stdout()
        self._read_stderr()
        if self._out:
            self._line(self._out)
            self._out = b''
        if self._err:
            self._diagnostic(self._err)
            self._err = b''
        if status != QProcess.ExitStatus.NormalExit:
            code = -1
        self._exit(code)

    def _error(self, error):
        if error == QProcess.ProcessError.FailedToStart:
            self.last_error = f"couldn't run {self.program}: {self.proc.errorString()}"
            self.log.emit(self.last_error)
            self._exit(-1)

    def _exit(self, code):
        if not self._done:
            self._done = True
            self.exited.emit(code, self.last_error)


class Doctor(QObject):
    """`owly doctor --json`: what the card can do and what stands in the way."""

    report = Signal(dict)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.command = None

    def run(self):
        if self.command and self.command.running():
            return
        self.command = Command(['doctor', '--json'], self)
        self.command.exited.connect(self._done)
        self.command.start()

    def _done(self, code, error):
        try:
            report = json.loads(self.command.stdout or b'null')
        except ValueError:
            report = None
        if not isinstance(report, dict):
            report = {'missing': [{'id': 'owly', 'say': error or f'owly doctor exited with {code}'}]}
        self.report.emit(report)


class Session(QObject):
    """The radio and a receiver on it, held together as the docs' frontend
    lifecycle says: radio up, wait for ready, then receive; on the way down,
    close the receiver's input and give the radio back with SIGTERM."""

    OFF, STARTING, ON, STOPPING = 'off', 'starting', 'on', 'stopping'

    state_changed = Signal(str, str)
    request = Signal(dict)
    withdrawn = Signal(int)
    received = Signal(dict)
    urls = Signal(dict)
    failed = Signal(dict)
    log = Signal(str, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.state = self.OFF
        self.radio = None
        self.receiver = None
        self._error = ''

    def start(self, folder, name):
        if self.state != self.OFF:
            return
        self._error = ''
        self.folder, self.name = str(folder), name
        self._set(self.STARTING, 'Bringing the radio up…')
        self.radio = Command(['radio', 'up', '--json'], self)
        self.radio.log.connect(lambda line: self.log.emit('radio', line))
        self.radio.event.connect(self._radio_event)
        self.radio.exited.connect(self._radio_exited)
        self.radio.start()

    def _radio_event(self, event):
        if event['event'] == 'ready' and self.state == self.STARTING:
            self._set(self.STARTING, 'Starting the receiver…')
            args = ['receive', '--json', '--dir', self.folder]
            if self.name:
                args += ['--name', self.name]
            self.receiver = Command(args, self, keep_stdin=True)
            self.receiver.log.connect(lambda line: self.log.emit('receive', line))
            self.receiver.event.connect(self._receiver_event)
            self.receiver.exited.connect(self._receiver_exited)
            self.receiver.start()

    def _receiver_event(self, event):
        kind = event['event']
        if kind == 'ready':
            self._set(self.ON, '')
        elif kind == 'request':
            self.request.emit(event)
        elif kind == 'withdrawn':
            self.withdrawn.emit(event['id'])
        elif kind == 'received':
            self.received.emit(event)
        elif kind == 'urls':
            self.urls.emit(event)
        elif kind == 'failed':
            self.failed.emit(event)

    def _radio_exited(self, code, error):
        if self.state != self.STOPPING:
            self._error = error or f'the radio exited ({code})'
            self.stop()
        self._maybe_off()

    def _receiver_exited(self, code, error):
        if self.state != self.STOPPING:
            self._error = error or f'the receiver exited ({code})'
            self.stop()
        self._maybe_off()

    def answer(self, request_id, accept):
        if self.receiver and self.receiver.running():
            self.receiver.write({'id': request_id, 'accept': bool(accept)})

    def stop(self):
        if self.state in (self.OFF, self.STOPPING):
            return
        self._set(self.STOPPING, 'Giving the radio back…')
        if self.receiver and self.receiver.running():
            # EOF stops the receiver and declines what's unanswered.
            self.receiver.close_input()
            QTimer.singleShot(3000, self.receiver.terminate)
        if self.radio:
            self.radio.terminate()
        self._maybe_off()

    def wait_stopped(self, ms=15000):
        """Blocks until both children are gone, for quitting: the radio
        restores Wi-Fi on its way out, so it mustn't be orphaned."""
        self.stop()
        for command in (self.receiver, self.radio):
            if command and command.running() and not command.proc.waitForFinished(ms):
                command.proc.kill()
                command.proc.waitForFinished(1000)
        self._maybe_off()

    def _maybe_off(self):
        if self.state != self.STOPPING:
            return
        if any(c and c.running() for c in (self.radio, self.receiver)):
            return
        self.radio = self.receiver = None
        self._set(self.OFF, self._error)

    def _set(self, state, detail):
        self.state = state
        self.state_changed.emit(state, detail)
