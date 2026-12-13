#!/usr/bin/env python3
"""Stands in for `owly` in the GUI's tests: the JSON Lines of docs/cli-json.md,
without a radio. FAKE_OWLY_MODE picks a failure to act out."""
import json
import os
import signal
import sys
import time

mode = os.environ.get('FAKE_OWLY_MODE', '')


def emit(**event):
    print(json.dumps(event), flush=True)


args = sys.argv[1:]
if args[:1] == ['doctor']:
    print(json.dumps({
        'station': 'wlan0', 'driver': 'ath12k_wifi7_pci', 'device': '17cb:1107', 'status': None,
        'mode': None, 'channel': None, 'card': None, 'hardware': True, 'issues': [],
        'missing': [{'id': 'hardware', 'say': 'Known not to work (https://example.org/40).'}],
    }, indent=2))
    sys.exit(1)
if args[:2] == ['radio', 'up']:
    if mode == 'radio-fails':
        print('owly: this card is known not to work', file=sys.stderr)
        sys.exit(4)
    print('bringing the radio up...', file=sys.stderr)
    signal.signal(signal.SIGTERM, lambda *_: (print('giving the radio back...', file=sys.stderr), sys.exit(0)))
    emit(event='ready')
    if mode == 'radio-drops':
        time.sleep(0.3)
        print('owly: the radio went down: link lost', file=sys.stderr)
        sys.exit(1)
    while True:
        time.sleep(1)
if args[:1] == ['receive']:
    assert '--dir' in args
    folder = args[args.index('--dir') + 1]
    emit(event='ready')
    emit(event='request', id=1, sender='Test iPhone', items=['photo.jpg'], timeout=15)
    for line in sys.stdin:
        decision = json.loads(line)
        if decision == {'id': 1, 'accept': True}:
            emit(event='received', id=1, paths=[os.path.join(folder, 'photo.jpg')])
        elif decision == {'id': 1, 'accept': False}:
            emit(event='failed', id=1, reason='declined')
    sys.exit(0)
if args[:1] == ['browse']:
    emit(event='receiver', id='0123456789ab', name='Test iPhone', address='[fe80::1%4]:8770')
    emit(event='receiver', id='0123456789ab', name='Test iPhone', address='[fe80::1%4]:8770')
    emit(event='receiver', id='ba9876543210', name="Jane's iPad", address='[fe80::2%4]:8770')
    sys.exit(0)
if args[:1] == ['send']:
    to = args[args.index('--to') + 1]
    if to != '0123456789ab':
        print(f'owly: no receiver {to!r} answered', file=sys.stderr)
        sys.exit(2)
    emit(event='sending', name='Test iPhone', address='[fe80::1%4]:8770')
    emit(event='accepted')
    for sent in (0, 500, 1000):
        emit(event='progress', sent=sent, total=1000)
    emit(event='done', outcome='delivered')
    sys.exit(0)
print(f'fake owly: unknown command {args}', file=sys.stderr)
sys.exit(2)
