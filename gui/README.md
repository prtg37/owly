# Owly GUI

A Qt desktop frontend for Owly. It runs the `owly` CLI and talks to it over the
[JSON Lines interface](../docs/cli-json.md); it doesn't need root, the same as
the CLI.

- **Turn on** holds the radio (`owly radio up --json`) and receives on it
  (`owly receive --json`). Each incoming request opens a prompt that counts
  down the receiver's approval window; silence declines.
- **Send** looks for nearby receivers (`owly browse --json`), then sends the
  chosen files (`owly send --json`), with progress.
- **Wi-Fi card** shows `owly doctor`: what the card can do and what stands in
  the way. A card Owly knows doesn't work shows a banner.
- **Log** has every command's diagnostics, for bug reports.

## Running

Needs Python 3.10+ and PySide6 (`pacman -S pyside6`, `apt install python3-pyside6`,
or `pip install PySide6`), and owlyd installed and running (see the main README).

```sh
cargo build --release --locked -p owlyd -p owly-cli   # the GUI uses this build first
gui/owly-gui
```

The GUI runs `$OWLY_BIN` if set, else `target/release/owly` from this checkout,
else `owly` on `PATH`. `send --json` is in this fork's CLI only, so an `owly`
from a distro package can't send from the GUI yet.

Quitting closes the receiver and gives the radio back, which restores Wi-Fi,
before the window goes away.

## Tests

Headless, against a fake `owly` (`tests/fake_owly.py`):

```sh
python3 -m unittest discover -s gui/tests
```
