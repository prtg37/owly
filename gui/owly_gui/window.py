"""The main window: turn AirDrop on, send to nearby receivers, answer
incoming requests, and see why the card might not cooperate."""

import os
import pwd
import re
import socket
from pathlib import Path

from PySide6.QtCore import QSettings, QStandardPaths, Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QFont, QIcon, QPainter
from PySide6.QtWidgets import (
    QApplication, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QFrame,
    QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMainWindow,
    QPlainTextEdit, QProgressBar, QPushButton, QTabWidget, QVBoxLayout, QWidget,
)

from .backend import Command, Doctor, Session

BROWSE_SECONDS = 15
UNSET_VENDORS = {'To Be Filled By O.E.M.', 'System manufacturer', 'System Manufacturer',
                 'Default string', 'OEM'}


def default_name():
    """"Jane Doe on LENOVO", as the owly CLI names us without --name: the
    account's full name and the machine's maker, else the host name."""
    try:
        full = pwd.getpwuid(os.getuid()).pw_gecos.split(',')[0].strip()
    except (KeyError, OSError):
        full = ''
    try:
        vendor = Path('/sys/class/dmi/id/sys_vendor').read_text().strip()
    except OSError:
        vendor = ''
    if full and vendor and vendor not in UNSET_VENDORS:
        return f'{full} on {vendor}'
    return socket.gethostname()


def human_size(n):
    for unit in ('B', 'KB', 'MB', 'GB'):
        if n < 1024 or unit == 'GB':
            return f'{n:.0f} {unit}' if unit == 'B' else f'{n:.1f} {unit}'
        n /= 1024


class RequestDialog(QDialog):
    """An incoming AirDrop request, with the receiver's approval window
    counting down. Silence declines."""

    def __init__(self, event, answer, parent=None):
        super().__init__(parent)
        self.request_id = event['id']
        self.answer = answer
        self.remaining = int(event.get('timeout', 15))
        self.setWindowTitle('AirDrop')
        layout = QVBoxLayout(self)
        title = QLabel(f'<b>{_escape(event.get("sender", "Someone"))}</b> wants to share:')
        title.setTextFormat(Qt.TextFormat.RichText)
        layout.addWidget(title)
        items = QListWidget()
        items.addItems(event.get('items', []))
        items.setMaximumHeight(140)
        layout.addWidget(items)
        self.countdown = QLabel()
        layout.addWidget(self.countdown)
        buttons = QDialogButtonBox()
        self.accept_button = buttons.addButton('Accept', QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.addButton('Decline', QDialogButtonBox.ButtonRole.RejectRole)
        buttons.accepted.connect(lambda: self._decide(True))
        buttons.rejected.connect(lambda: self._decide(False))
        layout.addWidget(buttons)
        self.timer = QTimer(self, interval=1000, timeout=self._tick)
        self.timer.start()
        self._tick(first=True)

    def _tick(self, first=False):
        if not first:
            self.remaining -= 1
        if self.remaining <= 0:
            self.withdraw()
            return
        self.countdown.setText(f'Declines on its own in {self.remaining} s.')

    def _decide(self, accept):
        self.timer.stop()
        self.answer(self.request_id, accept)
        self.done(QDialog.DialogCode.Accepted if accept else QDialog.DialogCode.Rejected)

    def withdraw(self):
        self.timer.stop()
        self.done(QDialog.DialogCode.Rejected)

    def closeEvent(self, event):
        if self.timer.isActive():
            self._decide(False)
        super().closeEvent(event)


def _escape(text):
    return text.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')


class FileDrop(QListWidget):
    """The files to send: drop them here or add them with the button."""

    def __init__(self):
        super().__init__()
        self.setAcceptDrops(True)
        self.setDragDropMode(QListWidget.DragDropMode.DropOnly)
        self.setSelectionMode(QListWidget.SelectionMode.ExtendedSelection)

    def paths(self):
        return [self.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.count())]

    def add(self, paths):
        have = set(self.paths())
        for path in paths:
            path = str(Path(path).resolve())
            if path in have or not Path(path).is_file():
                continue
            have.add(path)
            item = QListWidgetItem(f'{Path(path).name}  ({human_size(Path(path).stat().st_size)})')
            item.setData(Qt.ItemDataRole.UserRole, path)
            item.setToolTip(path)
            self.addItem(item)

    def remove_selected(self):
        for item in self.selectedItems():
            self.takeItem(self.row(item))

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dragMoveEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event):
        self.add(url.toLocalFile() for url in event.mimeData().urls() if url.isLocalFile())
        event.acceptProposedAction()

    def paintEvent(self, event):
        super().paintEvent(event)
        if self.count() == 0:
            painter = QPainter(self.viewport())
            painter.setPen(self.palette().placeholderText().color())
            painter.drawText(self.viewport().rect(), Qt.AlignmentFlag.AlignCenter,
                             'Drop files here')


class MainWindow(QMainWindow):
    def __init__(self, session=None, doctor=None):
        super().__init__()
        self.settings = QSettings('owly', 'owly-gui')
        self.session = session or Session(self)
        self.doctor = doctor or Doctor(self)
        self.dialogs = {}
        self.senders = {}
        self.browse = None
        self.sending = None
        self.setWindowTitle('Owly')
        self.setWindowIcon(QIcon.fromTheme('network-wireless'))
        self.resize(640, 560)

        central = QWidget()
        root = QVBoxLayout(central)
        root.addLayout(self._header())
        self.banner = QLabel()
        self.banner.setWordWrap(True)
        self.banner.setTextFormat(Qt.TextFormat.RichText)
        self.banner.linkActivated.connect(self._banner_link)
        self.banner.setFrameShape(QFrame.Shape.StyledPanel)
        self.banner.setMargin(8)
        self.banner.hide()
        root.addWidget(self.banner)
        self.tabs = QTabWidget()
        self.tabs.addTab(self._send_tab(), 'Send')
        self.tabs.addTab(self._receive_tab(), 'Receive')
        self.tabs.addTab(self._card_tab(), 'Wi-Fi card')
        self.tabs.addTab(self._log_tab(), 'Log')
        root.addWidget(self.tabs)
        self.setCentralWidget(central)

        self.session.state_changed.connect(self._state_changed)
        self.session.request.connect(self._request)
        self.session.withdrawn.connect(self._withdrawn)
        self.session.received.connect(self._received)
        self.session.urls.connect(self._urls)
        self.session.failed.connect(self._failed)
        self.session.log.connect(self._log)
        self.doctor.report.connect(self._report)
        self._state_changed(self.session.state, '')
        self.doctor.run()

    # Layout

    def _header(self):
        row = QHBoxLayout()
        self.status_dot = QLabel('●')
        self.status_dot.setFont(QFont(self.font().family(), 16))
        row.addWidget(self.status_dot)
        column = QVBoxLayout()
        self.status = QLabel()
        bold = self.status.font()
        bold.setBold(True)
        bold.setPointSizeF(bold.pointSizeF() * 1.2)
        self.status.setFont(bold)
        self.detail = QLabel()
        self.detail.setWordWrap(True)
        column.addWidget(self.status)
        column.addWidget(self.detail)
        row.addLayout(column, 1)
        self.toggle = QPushButton()
        self.toggle.setMinimumWidth(140)
        self.toggle.clicked.connect(self._toggle)
        row.addWidget(self.toggle)
        return row

    def _send_tab(self):
        tab = QWidget()
        layout = QVBoxLayout(tab)
        row = QHBoxLayout()
        row.addWidget(QLabel('<b>Nearby</b>'))
        row.addStretch()
        self.browse_button = QPushButton(QIcon.fromTheme('view-refresh'), 'Look for devices')
        self.browse_button.clicked.connect(self._browse)
        row.addWidget(self.browse_button)
        layout.addLayout(row)
        self.devices = QListWidget()
        self.devices.setMaximumHeight(150)
        self.devices.itemSelectionChanged.connect(self._update_send)
        layout.addWidget(self.devices)
        self.devices_hint = QLabel('On the iPhone, set AirDrop to <i>Everyone for 10 Minutes</i>.')
        self.devices_hint.setWordWrap(True)
        layout.addWidget(self.devices_hint)

        row = QHBoxLayout()
        row.addWidget(QLabel('<b>Files</b>'))
        row.addStretch()
        add = QPushButton(QIcon.fromTheme('list-add'), 'Add files…')
        add.clicked.connect(self._add_files)
        remove = QPushButton(QIcon.fromTheme('list-remove'), 'Remove')
        row.addWidget(add)
        row.addWidget(remove)
        layout.addLayout(row)
        self.files = FileDrop()
        self.files.model().rowsInserted.connect(self._update_send)
        self.files.model().rowsRemoved.connect(self._update_send)
        remove.clicked.connect(self.files.remove_selected)
        layout.addWidget(self.files, 1)

        row = QHBoxLayout()
        self.progress = QProgressBar()
        self.progress.setTextVisible(True)
        self.progress.hide()
        self.send_status = QLabel()
        self.send_status.setWordWrap(True)
        row.addWidget(self.send_status, 1)
        row.addWidget(self.progress, 1)
        self.send_button = QPushButton(QIcon.fromTheme('document-send'), 'Send')
        self.send_button.setDefault(True)
        self.send_button.clicked.connect(self._send)
        row.addWidget(self.send_button)
        layout.addLayout(row)
        return tab

    def _receive_tab(self):
        tab = QWidget()
        layout = QVBoxLayout(tab)
        form = QFormLayout()
        saved = self.settings.value('name', '')
        # The host name was the old default rather than a choice.
        self.name = QLineEdit(saved if saved and saved != socket.gethostname() else default_name())
        self.name.setToolTip('The name iPhones show for this computer.')
        self.name.editingFinished.connect(lambda: self.settings.setValue('name', self.name.text()))
        form.addRow('Visible as', self.name)
        folder_row = QHBoxLayout()
        downloads = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DownloadLocation)
        self.folder = QLineEdit(self.settings.value('folder', downloads or str(Path.home())))
        self.folder.editingFinished.connect(lambda: self.settings.setValue('folder', self.folder.text()))
        pick = QPushButton(QIcon.fromTheme('folder-open'), '')
        pick.setToolTip('Choose a folder')
        pick.clicked.connect(self._pick_folder)
        folder_row.addWidget(self.folder, 1)
        folder_row.addWidget(pick)
        form.addRow('Save to', folder_row)
        layout.addLayout(form)
        layout.addWidget(QLabel('<b>Received</b>'))
        self.history = QListWidget()
        self.history.itemActivated.connect(self._open_item)
        layout.addWidget(self.history, 1)
        row = QHBoxLayout()
        row.addStretch()
        open_folder = QPushButton(QIcon.fromTheme('folder'), 'Open folder')
        open_folder.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(self.folder.text())))
        row.addWidget(open_folder)
        layout.addLayout(row)
        return tab

    def _card_tab(self):
        tab = QWidget()
        layout = QVBoxLayout(tab)
        self.card = QLabel('Checking the Wi-Fi card…')
        self.card.setWordWrap(True)
        self.card.setTextFormat(Qt.TextFormat.RichText)
        self.card.setOpenExternalLinks(True)
        self.card.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.card.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
        layout.addWidget(self.card, 1)
        row = QHBoxLayout()
        row.addStretch()
        again = QPushButton(QIcon.fromTheme('view-refresh'), 'Check again')
        again.clicked.connect(self.doctor.run)
        row.addWidget(again)
        layout.addLayout(row)
        return tab

    def _log_tab(self):
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(5000)
        self.log.setFont(QFont('monospace'))
        return self.log

    # Session

    def _toggle(self):
        if self.session.state == Session.OFF:
            folder = self.folder.text().strip()
            if not Path(folder).is_dir():
                self.detail.setText(f'The folder {folder!r} doesn’t exist.')
                return
            self.settings.setValue('folder', folder)
            self.settings.setValue('name', self.name.text())
            self.session.start(folder, self.name.text().strip())
        else:
            self.session.stop()

    def _state_changed(self, state, detail):
        colors = {Session.OFF: 'gray', Session.STARTING: 'orange',
                  Session.ON: '#2ea043', Session.STOPPING: 'orange'}
        self.status_dot.setStyleSheet(f'color: {colors[state]}')
        titles = {Session.OFF: 'AirDrop is off', Session.STARTING: 'Turning on…',
                  Session.ON: f'Visible as “{self.name.text().strip() or default_name()}”',
                  Session.STOPPING: 'Turning off…'}
        self.status.setText(titles[state])
        if state == Session.ON:
            detail = 'iPhones set to Everyone can see this computer.'
        elif state == Session.OFF and detail:
            detail = f'Stopped: {detail}'
        self.detail.setText(detail)
        self.toggle.setText('Turn off' if state in (Session.ON, Session.STARTING) else 'Turn on')
        self.toggle.setEnabled(state != Session.STOPPING)
        self.name.setEnabled(state == Session.OFF)
        self.folder.setEnabled(state == Session.OFF)
        if state != Session.ON:
            for dialog in list(self.dialogs.values()):
                dialog.withdraw()
            self.dialogs.clear()
        self._update_send()

    def _request(self, event):
        self.senders[event['id']] = event.get('sender', '')
        dialog = RequestDialog(event, self._answer, self)
        dialog.finished.connect(lambda _: self.dialogs.pop(event['id'], None))
        self.dialogs[event['id']] = dialog
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()
        QApplication.alert(self)

    def _answer(self, request_id, accept):
        self.session.answer(request_id, accept)
        self._log('gui', f'{"accepted" if accept else "declined"} request {request_id}')

    def _withdrawn(self, request_id):
        dialog = self.dialogs.pop(request_id, None)
        if dialog:
            dialog.withdraw()

    def _received(self, event):
        sender = self.senders.pop(event['id'], '') or 'Someone'
        for path in event.get('paths', []):
            item = QListWidgetItem(QIcon.fromTheme('document-save'), f'{Path(path).name} — from {sender}')
            item.setData(Qt.ItemDataRole.UserRole, path)
            item.setToolTip(path)
            self.history.insertItem(0, item)
        self.tabs.setCurrentIndex(1)

    def _urls(self, event):
        sender = self.senders.pop(event['id'], '') or 'Someone'
        for url in event.get('urls', []):
            # Shown, never opened on its own: double-click to open.
            item = QListWidgetItem(QIcon.fromTheme('internet-web-browser'), f'{url} — from {sender}')
            item.setData(Qt.ItemDataRole.UserRole, url)
            self.history.insertItem(0, item)
        self.tabs.setCurrentIndex(1)

    def _failed(self, event):
        sender = self.senders.pop(event['id'], '') or 'Someone'
        item = QListWidgetItem(QIcon.fromTheme('dialog-error'),
                               f'Failed from {sender}: {event.get("reason", "")}')
        self.history.insertItem(0, item)

    def _open_item(self, item):
        target = item.data(Qt.ItemDataRole.UserRole)
        if not target:
            return
        if '://' in target:
            QDesktopServices.openUrl(QUrl(target))
        else:
            QDesktopServices.openUrl(QUrl.fromLocalFile(target))

    def _pick_folder(self):
        folder = QFileDialog.getExistingDirectory(self, 'Save received files to', self.folder.text())
        if folder:
            self.folder.setText(folder)
            self.settings.setValue('folder', folder)

    # Sending

    def _browse(self):
        if self.browse and self.browse.running():
            return
        self.devices.clear()
        self.browse = Command(['browse', '--json', '--seconds', str(BROWSE_SECONDS)] + self._name_args(), self)
        self.browse.log.connect(lambda line: self._log('browse', line))
        self.browse.event.connect(self._found)
        self.browse.exited.connect(self._browse_done)
        self.browse.start()
        self.browse_button.setEnabled(False)
        self.browse_button.setText(f'Looking ({BROWSE_SECONDS} s)…')

    def _found(self, event):
        if event.get('event') != 'receiver':
            return
        for i in range(self.devices.count()):
            if self.devices.item(i).data(Qt.ItemDataRole.UserRole) == event['id']:
                return
        item = QListWidgetItem(QIcon.fromTheme('smartphone'), event.get('name') or event['id'])
        item.setData(Qt.ItemDataRole.UserRole, event['id'])
        item.setToolTip(event.get('address', ''))
        self.devices.addItem(item)
        if self.devices.count() == 1:
            self.devices.setCurrentRow(0)

    def _browse_done(self, code, error):
        self.browse_button.setText('Look for devices')
        self._update_send()
        if code != 0:
            self.devices_hint.setText(f'Couldn’t look for devices: {error}')
        elif self.devices.count() == 0:
            self.devices_hint.setText('Nobody answered. Unlock the iPhone, open AirDrop and set it to '
                                      '<i>Everyone for 10 Minutes</i>, then look again.')
        else:
            self.devices_hint.setText('Pick a device, add files, and press Send.')

    def _add_files(self):
        paths, _ = QFileDialog.getOpenFileNames(self, 'Files to send', str(Path.home()))
        self.files.add(paths)

    def _send(self):
        item = self.devices.currentItem()
        if not item or not self.files.count():
            return
        args = ['send', '--json', '--to', item.data(Qt.ItemDataRole.UserRole)] + self._name_args()
        args += ['--'] + self.files.paths()
        self.sending = Command(args, self)
        self.sending.log.connect(lambda line: self._log('send', line))
        self.sending.event.connect(self._send_event)
        self.sending.exited.connect(self._send_done)
        self.sending.start()
        self.send_status.setText(f'Asking {item.text()}…')
        self.progress.setRange(0, 0)
        self.progress.show()
        self._update_send()

    def _send_event(self, event):
        kind = event.get('event')
        if kind == 'sending':
            self.send_status.setText(f'Waiting for {event.get("name")} to accept…')
        elif kind == 'accepted':
            self.send_status.setText('Accepted, sending…')
            self.progress.setRange(0, 1000)
            self.progress.setValue(0)
        elif kind == 'progress':
            total = max(int(event.get('total', 0)), 1)
            self.progress.setRange(0, 1000)
            self.progress.setValue(int(1000 * int(event.get('sent', 0)) / total))
            self.progress.setFormat(f'{human_size(int(event.get("sent", 0)))} of {human_size(total)}')
        elif kind == 'done':
            words = {'delivered': 'Delivered.', 'declined': 'Declined.'}
            self.send_status.setText(words.get(event.get('outcome'),
                                               f'Failed: {event.get("reason", "")}'))

    def _send_done(self, code, error):
        self.progress.hide()
        self.progress.setFormat('%p%')
        if code == 0:
            self.files.clear()
        elif code not in (1, 2) or not self.send_status.text().endswith('.'):
            self.send_status.setText(f'Couldn’t send: {error}' if error else f'Couldn’t send ({code}).')
        self.sending = None
        self._update_send()

    def _name_args(self):
        name = self.name.text().strip()
        return ['--name', name] if name else []

    def _update_send(self, *_):
        on = self.session.state == Session.ON
        browsing = bool(self.browse and self.browse.running())
        sending = bool(self.sending and self.sending.running())
        self.browse_button.setEnabled(on and not browsing)
        self.send_button.setEnabled(on and not sending and self.devices.currentItem() is not None
                                    and self.files.count() > 0)
        if not on and not sending:
            self.send_status.setText('Turn AirDrop on to send.')
        elif on and self.send_status.text() == 'Turn AirDrop on to send.':
            self.send_status.setText('')

    # The card

    def _report(self, report):
        missing = [m for m in report.get('missing') or [] if isinstance(m, dict)]
        issues = report.get('issues') or []
        blocking = [m for m in missing if m.get('id') != 'backend']
        if blocking:
            self.banner.setText('⚠ ' + _linkify(blocking[0].get('say', '')) +
                                ' <a href="#card">More</a>')
            self.banner.show()
        else:
            self.banner.hide()
        rows = []
        if report.get('station'):
            card = report.get('driver') or '?'
            if report.get('device'):
                card += f', {report["device"]}'
            rows.append(('Wi-Fi', f'{report["station"]} ({card})' +
                         (f', {report["status"]}' if report.get('status') else '')))
        if report.get('mode'):
            rows.append(('Mode', report['mode'] + (f', channel {report["channel"]}' if report.get('channel') else '')))
        card = report.get('card')
        if isinstance(card, dict):
            yes = lambda key: 'yes' if card.get(key) else 'no'
            rows.append(('Can do', f'ad-hoc {yes("ibss")}, AP {yes("ap")}, active monitor '
                         f'{yes("active_monitor")}, monitor beside the station {yes("monitor_beside_station")}'))
            rows.append(('Regulatory', str(card.get('regdom', '?'))))
        html = ''.join(f'<tr><td><b>{k}</b>&nbsp;&nbsp;</td><td>{_escape(v)}</td></tr>' for k, v in rows)
        html = f'<table>{html}</table>' if html else ''
        if not missing:
            html += '<p style="color:#2ea043"><b>Ready.</b> Nothing stands in the way.</p>'
        for m in missing:
            html += f'<p><b>{_escape(m.get("id", ""))}</b>: {_linkify(m.get("say", ""))}</p>'
        for issue in issues:
            html += f'<p>Note: {_linkify(str(issue))}</p>'
        self.card.setText(html)

    def _banner_link(self, link):
        if link == '#card':
            self.tabs.setCurrentIndex(2)
        else:
            QDesktopServices.openUrl(QUrl(link))

    def _log(self, source, line):
        self.log.appendPlainText(f'[{source}] {line}')

    def closeEvent(self, event):
        for command in (self.browse, self.sending):
            if command:
                command.terminate()
        self.session.wait_stopped()
        super().closeEvent(event)


def _linkify(text):
    text = _escape(text)
    return re.sub(r'(https?://[^\s)<]+)', r'<a href="\1">\1</a>', text)
