@echo off
cd /d "%~dp0"
python -m PyInstaller ^
  --onefile --windowed --noconfirm ^
  --name "Kraken LCD" --icon=icon.ico ^
  --optimize 2 ^
  --exclude-module numpy ^
  --exclude-module scipy ^
  --exclude-module pandas ^
  --exclude-module matplotlib ^
  --exclude-module pytest ^
  --exclude-module test ^
  --exclude-module unittest ^
  --exclude-module doctest ^
  --exclude-module pydoc ^
  --exclude-module lib2to3 ^
  --exclude-module distutils ^
  --exclude-module setuptools ^
  --exclude-module xmlrpc ^
  --exclude-module PIL.ImageQt ^
  --exclude-module PIL.ImageGrab ^
  --exclude-module PIL.ImageMorph ^
  --exclude-module PIL.ImageCms ^
  --exclude-module PIL.FpxImagePlugin ^
  --exclude-module PIL.MicImagePlugin ^
  --exclude-module PIL.McIdasImagePlugin ^
  --exclude-module PIL.PixarImagePlugin ^
  --exclude-module PIL.PcdImagePlugin ^
  --exclude-module PIL.SunImagePlugin ^
  --exclude-module PIL.XpmImagePlugin ^
  --exclude-module PIL.XbmImagePlugin ^
  --exclude-module PIL.XVThumbImagePlugin ^
  --exclude-module PIL.WalImageFile ^
  --exclude-module PIL.MspImagePlugin ^
  --exclude-module PIL.FitsImagePlugin ^
  --exclude-module PIL.Hdf5StubImagePlugin ^
  --exclude-module PIL.GribStubImagePlugin ^
  --exclude-module PIL.EpsImagePlugin ^
  --exclude-module PIL.DdsImagePlugin ^
  --exclude-module PIL.BlpImagePlugin ^
  --exclude-module PIL.FtexImagePlugin ^
  --exclude-module PIL.ImtImagePlugin ^
  --exclude-module PIL.IptcImagePlugin ^
  --exclude-module PIL.SpiderImagePlugin ^
  --exclude-module PIL.TiffImagePlugin ^
  --exclude-module PIL.SgiImagePlugin ^
  --exclude-module PIL.PsdImagePlugin ^
  --exclude-module PIL.PalmImagePlugin ^
  --exclude-module PIL.QoiImagePlugin ^
  kraken_lcd.py
move /y "dist\Kraken LCD.exe" .
rd /s /q build dist __pycache__ 2>nul
del "Kraken LCD.spec" 2>nul
echo Done — %~dp0Kraken LCD.exe
pause
