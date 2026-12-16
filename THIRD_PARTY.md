# Third party parts, and what their licences allow

This app is a thin shell around other people's work.  Nothing is bundled except
the Python packages listed in `requirements.txt`, which are installed with the
app and keep their own licences.

| Part | What it does | Licence |
| --- | --- | --- |
| [Indra OCR](https://github.com/datalab-to/indra) (`indra-ocr` 1.2.0) | reads the pages: layout, text, tables | code Apache-2.0; **model weights** are on Hugging Face under a modified OpenRAIL-M (free for research, personal use, and companies under 5M USD) |
| [python-docx](https://python-docx.readthedocs.io/) | writes the .docx | MIT |
| [pypdfium2](https://github.com/pypdfium2-team/pypdfium2) | reads the PDF text layer and page count | Apache-2.0 / BSD-3 |
| [wxPython](https://wxpython.org/) | the window | wxWindows Library Licence (LGPL-based, allows shipping binaries) |
| [Supertonic](https://github.com/supertone-inc/supertonic-py) (`supertonic` 1.3.1) | turns text into speech on this machine | code MIT; **voice weights** BigScience OpenRAIL-M |
| [soundfile](https://github.com/bastibe/python-soundfile) | writes the WAV the speech model returns | BSD-3-Clause, with libsndfile under LGPL-2.1 |
| [lameenc](https://github.com/chrisstaite/lameenc) | writes the MP3 | LGPL-3.0-or-later (LAME) |
| PyInstaller | makes the .exe | GPL with a bootloader exception that allows distributing built apps |

## Text to speech

There is one speech engine: Supertonic 3, running on ONNX Runtime on this
computer.  The Windows speech engine (SAPI), Phonon and Piper are gone, and
there is no fallback behind them.

| Part | Licence of the weights | Notes |
| --- | --- | --- |
| [Supertonic 3](https://huggingface.co/Supertone/supertonic-3) | code MIT; **weights BigScience OpenRAIL-M** | 99M parameters, 31 languages in one model, ten voice presets, 44.1 kHz output, no GPU.  OpenRAIL-M allows a paid closed-source app as long as these terms travel with it, which is why this file lists it.  The weights are not in the installer: the app downloads them once, on the user's say-so, into its own folder. |
| libsndfile (through `soundfile`) | LGPL-2.1 | ships as its own DLL inside the bundle, so it stays replaceable |
| LAME (through `lameenc`) | LGPL-3.0-or-later | ships as its own compiled module inside the bundle rather than being linked into the executable, so a user can replace it with their own build.  The licence text is in `dist/Spasht/lameenc-LICENSE.txt` in a built copy. |

The MP3 encoder exists because a textbook read aloud is about a gigabyte as a
WAV.  It is only ever used to write a file the user asked for.

## What the MIT licence covers

The MIT licence in LICENSE covers only this app's own code. It does not cover
the Indra OCR model weights, which the app downloads separately and which keep
their own licence (above).
