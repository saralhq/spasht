# Spasht

Spasht (स्पष्ट) turns a PDF into a Word file a screen reader can navigate: real headings, real tables, real lists, in the order the document reads.

It runs on Windows, on your own machine, offline. The PDF is read here and the Word file is written here. Nothing is uploaded, there is no account and no cloud step. The only time the app uses the internet is the one-time download of the OCR models, about 89 MB, which it asks you about first.

It is built for people who use a screen reader, and for anyone who needs a Word copy they can move around in rather than a picture of a page.

## Hindi and Devanagari

Hindi PDFs are where most converters give up, in three specific places. Spasht is built around them.

- **Scanned Hindi pages.** A scanned page has no text to copy. Spasht runs OCR on it (Indra OCR, on the CPU, locally) and rebuilds the document from what it reads.
- **Legacy fonts.** A PDF typeset in Kruti Dev or DevLys has a text layer, but it is ASCII bytes that only look like Devanagari while that font is installed. Copy the text and you get nonsense. Spasht reads those pages with OCR instead of trusting the layer.
- **Devanagari section numbering.** Headings numbered `१.`, `१.१`, `२.३.४` are recognised as numbering, so they become a real heading hierarchy in Word instead of a run of plain paragraphs. ASCII numbering (`1.`, `1.1`) works the same way.

Hindi OCR also mixes up shapes that are real words, so the cleanup pass is deliberately narrow. `ज्ञ` is sometimes misread as `जा`, but `ज्ञान` is a word, and `प्रेम`, `शास्त्र` and `पश्चिम` are all correct. A blanket replace would quietly wreck them. Spasht repairs only sequences no correct Devanagari word can contain: Unicode NFC, a vowel sign sitting on a halant (`श्ि` becomes `शि`), a word starting with a vowel sign (`िक` becomes `कि`), a doubled halant, a zero-width joiner inside a conjunct, a nukta written as a separate mark, and the spaces around a danda. A zero-width non-joiner straight after a halant is real Devanagari and is kept. Turn the whole pass off with `--no-normalize`.

## What it produces

- Headings become Word's own `Heading 1` to `Heading 3` styles, so the navigation pane and a screen reader's heading list both work. The level comes from the document itself: its bookmarks, its section numbering, its type sizes or its measured line heights. When none of those gives a hierarchy the headings stay flat rather than inventing one.
- Tables become real Word tables, with the first row marked as a header row, and a caption on the table.
- Lists become real Word lists, numbered or bulleted, using Word's own numbering.
- The document gets a title and a language. The language is detected and set on the text runs, so a screen reader switches voice instead of reading Hindi in an English one.
- A summary after each conversion says what was found: how many headings, how many tables, and which pages could not be read.
- **Listen** reads the converted document aloud with a voice that is already part of Windows, and **Save audio** writes it to a WAV file.
- Keyboard first: every control is reachable from the keyboard, every button carries its shortcut in its own label, and `F1` lists them all. Progress is a list of steps that can be re-read at any time.

## Requirements

- Windows 10 or 11, 64-bit.
- About 1 GB of RAM is enough. Conversion uses one worker and one thread, one page at a time, because that is what a low-end laptop has.
- The OCR models, about 89 MB, are downloaded once, on your say-so, and kept.
- Python 3.12 or newer if you run it from source.

Every dependency is pinned in `requirements.txt`. The exact package list each build used is attached to its release as `requirements-freeze.txt`, so you can see what actually shipped.

## Install

Two downloads. Pick one.

**The installer**, which adds a Start menu entry:

    https://github.com/saralhq/spasht/releases/download/v1.0.0/Spasht-Setup-1.0.0.exe

**The portable zip**, which needs no installation:

    https://github.com/saralhq/spasht/releases/download/v1.0.0/Spasht-Portable-Windows.zip

All releases: https://github.com/saralhq/spasht/releases

The installer is not signed, so Windows will ask before running it. Choose More info, then Run anyway.

### The portable copy

Unzip it and run `Spasht.exe` from the folder. A file named `portable.flag` sits next to the exe, and that file is the whole difference: while it is there, the app keeps its settings and the OCR models in a `data` folder inside that same folder instead of `%APPDATA%` and the user's Hugging Face cache. So the whole folder can be moved to another PC, or carried on a pen drive, with the models already in it and no second download.

The folder has to be writable. If it is not, a read-only share or a write-protected card, the app says so in one sentence and closes instead of pretending it saved something.

The path is worked out from where the exe really sits, not from the current working directory, so a shortcut or the Start menu cannot send the data folder somewhere else. Without the marker file the app behaves exactly like the installed one.

## How to use it

1. Run the installer, or run `Spasht.exe` in the portable folder.
2. The home page says in its status line which models are missing. There is no
   first-run popup: press **Download Models** (`Alt+3`) when you want them. The
   OCR models are about 89 MB and the speech model about 400 MB, each downloaded
   once, and after that no internet is needed.
3. Press **Convert PDF** (`Alt+1`). It opens a window of its own, the way
   Accessible YouTube Downloader Pro opens its download box, and the main window
   stays open and usable behind it. Press **Open a PDF to convert** (`Ctrl+O`).
4. Press **Convert** (`Ctrl+Enter`). The window you chose the PDF in goes away
   and a progress window takes its place: the percentage, the steps such as
   "Read page 4 of 20", and **Stop**. The main window is still usable while it
   runs.
5. When the work ends a dialog says what was made, with **Open the file** and
   **Open the folder**. Dismiss it and the window you started from comes back,
   empty, with the keyboard on **Open a PDF to convert**.
6. Press **Listen** (`Ctrl+L`) to open the document's text in **Text to voice**,
   a window of its own, where **Generate** (`Ctrl+Enter`) speaks it and
   **Save to MP3** (`Ctrl+S`) keeps it.

The window is laid out to be read rather than looked at. Focus opens on a label that says how to drive the window. Every button has its shortcut in its name, so it is announced as `Convert Tab Ctrl+Enter`. The chosen files are one flat list, read one per line. Progress is a list of steps such as "Read page 4 of 20", so any part of it can be re-read, and each change is also written to the status line and spoken.

Keys: `Alt` for the menu bar, `Tab` and `Shift+Tab` to move, `Delete` to remove the selected file, `F1` for the full list of shortcuts. `Escape` closes the window you are in, and asks before it throws work away: a chosen PDF, a typed text, or a job that is still running. `Backspace` does nothing anywhere in the app. Closing the main window while a job runs asks first.

### From the command line

    python -m pdf_to_accessible_docx in.pdf -o out.docx
    python -m pdf_to_accessible_docx in.pdf -o out.docx --lang hi-IN --verify-json out.json

The command line does the same conversion without a window, which is what the tests use.

## How it works

1. The PDF is opened with pypdfium2 and its text layer is checked page by page. Pages with a usable layer are read from it; pages without one, and pages whose layer is a legacy font, are rasterised at 200 dpi and OCR'd with [Indra OCR](https://github.com/datalab-to/indra) on the CPU through ONNX Runtime.
2. The layout is turned into blocks: headings, paragraphs, lists, tables, captions.
3. The Devanagari cleanup pass described above runs, unless `--no-normalize` is given.
4. A real `.docx` is written with python-docx: Word's own heading styles, tables with `w:tblHeader` on the first row, real list numbering, a document title and a document language.

No network call is made during a conversion. The only network use the app ever makes is the model download.

### Speech

There is one speech engine: [Supertonic 3](https://huggingface.co/Supertone/supertonic-3),
running on ONNX Runtime on this machine. It is one model that speaks 31
languages, and the voice is chosen separately from the language, so the same
voice speaks whichever language you pick.

The model is about 400 MB and is downloaded once, from the Download Models
page, into the app's own folder. It is not in the installer, so the installer
stays small. After that, speech needs no network at all.

Long text is made one piece at a time and appended to a single file as it goes,
so a whole textbook is never held in memory and never in one pass: the first
audio is heard in seconds, and stopping stops within a piece. **Save to MP3**
writes a compressed file, because a book read aloud is about a gigabyte as a
WAV.

## What is tested

Every push builds and tests on GitHub's `windows-latest` runners:

- `ruff` lint and the headless test suite, which converts real PDFs, including a scanned Hindi page, a legacy-font Hindi page, a Hindi cleanup fixture and a structured English document.
- The packaged app is built with PyInstaller and run through its self test.
- The installer is built with Inno Setup, and the portable zip is extracted somewhere fresh and made to convert a scanned page with its own models in its own folder.
- The window is driven on a real Windows desktop through UI Automation, the same accessibility tree a screen reader reads: every button and its shortcut, the tab stops, `F1`, `Ctrl+O`, `Ctrl+Enter`, the first-run dialog and the live status through a conversion.
- A model download guard starts the packaged exe with an empty cache and no console, and checks it fetches its own models and converts a page.

A release is published only when all of those pass.

## Known limits

- **Listen** brings its own Hindi voice, so it reads Hindi with nothing added to Windows. A screen reader reading the Word file aloud needs a voice of its own, and Windows ships without a Hindi one: add Hindi under Settings, Time and language, Language and region if you want Hindi read aloud by NVDA or Narrator.
- Tables with merged cells or multi-level headers can lose their structure when the page is read.
- A page the OCR engine cannot read is not lost: the document marks where it was and the summary says how many pages are missing, but that page's text is not in the Word file.
- Headings are only as good as the evidence in the PDF. A document with no bookmarks, no numbering and uniform type sizes comes out with flat headings, which is honest but not a hierarchy.
- Windows only. Nothing here is Windows-specific by design, but the packaging, the installer and the accessibility test are, and none of it has been run on Linux or macOS.

## Contributing

Bug reports are welcome, especially a PDF that converts badly. A sample file and a note on what came out is the most useful report there is. Feedback by email: kumawatabhishek755@gmail.com.

Pull requests should be small and do one thing. Before sending one:

    pip install -r requirements-build.txt
    python -m ruff check .
    pytest tests

The same two commands run on every push.

To build the Windows installer on a Windows machine:

```bat
pip install -r requirements-build.txt
pyinstaller packaging\spasht.spec
"C:\Program Files (x86)\Inno Setup 6\ISCC.exe" packaging\installer.iss
```

## Licence

The app's code is MIT (see `LICENSE`), (c) 2026 Abhishek Kumawat. Anyone can use it, copy it, change it and share it.

That licence covers this app's own code. The Indra OCR models are not covered by it, and neither are the optional speech models, which is why they are not bundled. See `THIRD_PARTY.md`.
