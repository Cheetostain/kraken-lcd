# Kraken LCD

A desktop app for the NZXT Kraken Elite LCD: upload images and GIFs, design a custom
display, and switch presets, without the NZXT CAM software running in the background. It talks
to the cooler through [liquidctl](https://github.com/liquidctl/liquidctl), so it is light and
does not need an account or a service.

Built as a personal tool for a Kraken Elite 360. Windows-focused; the display is treated as a
640px circular LCD.

## Features

- **Upload images and animated GIFs** straight to the LCD.
- **Custom display editor** — a canvas that matches the round screen, with a snapping grid
  (fine / normal / coarse), layering, and undo/redo, so you can place text and images exactly.
- **Presets** — save a display and recall it in one click.
- **Rotation aware** — corrects for the Elite 360's 90 degree mounting offset.
- **System tray** — runs quietly in the tray (optional, needs `pystray`).

## Requirements

- Python 3.10+
- An NZXT Kraken with an LCD (developed against the Kraken Elite 360)
- `liquidctl` set up and able to see the cooler: `python -m liquidctl --match Kraken status`

## Install and run

```bash
pip install -r requirements.txt
python kraken_lcd.py
```

If `liquidctl` cannot find the device on Windows, install the driver with Zadig as described in
the [liquidctl docs](https://github.com/liquidctl/liquidctl/blob/main/docs/windows.md).

## Build a standalone .exe

`build.bat` packages the app with PyInstaller (one file, windowed, custom icon). liquidctl is
still called as `python -m liquidctl` at runtime, so a system Python with liquidctl installed
needs to be on PATH even when running the built .exe.

## Notes

- Files named `.kraken_lcd_*` are per-machine runtime state (history, prefs, layout, temp
  images) and are intentionally git-ignored.
- Not affiliated with NZXT. "Kraken" is NZXT's trademark; this is an independent tool.

## License

MIT. See [LICENSE](LICENSE).
