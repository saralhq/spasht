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
| [comtypes](https://github.com/enthought/comtypes) | talks to the Windows speech API | MIT |
| PyInstaller | makes the .exe | GPL with a bootloader exception that allows distributing built apps |

## Text to speech

The Listen feature has pluggable engines.  The shipped default is the speech
engine that is already part of Windows (SAPI).  Nothing is downloaded for it and
nothing is redistributed.

Optional engines, none of them bundled:

| Engine | Licence of the weights | Notes |
| --- | --- | --- |
| Windows SAPI voices | part of Windows | Hindi needs the Hindi voice installed in Windows settings; the app lists the voices it finds |
| [Phonon](https://github.com/gradium-ai/xn-ptts) `phonon-40m-hi` | runtime MIT OR Apache-2.0; **Hindi weights CC BY-NC 4.0** (non-commercial) | gated on Hugging Face: the user must accept the terms and be signed in, so the app can never fetch it by itself.  Point the app at a local model folder. |
| Piper Hindi voices | **non-commercial** voice licences | not bundled, for the same reason |

None of these weights ship with the installer.

## What the MIT licence covers

The MIT licence in LICENSE covers only this app's own code. It does not cover
the Indra OCR model weights, which the app downloads separately and which keep
their own licence (above).
