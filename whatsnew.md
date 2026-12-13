# What's new in 1.1

Draft for the 1.1 release. Each release gets three parts, in this order: what
is new, which bugs were fixed, and which options were added. Edit this file as
you like; the app reads it and shows it word for word.

## What's new

The whole interface is one window with pages inside it. Home, Convert PDF, Text
to voice, Download Models, Settings and What's New open in the same window, so
nothing is left behind and Alt+Tab is never needed to find a page again. The
window title says which page you are on.

Settings is now a window of its own, laid out the way NVDA's own Settings is.
Focus lands on the list of categories, Up and Down change the category at once
without needing Enter, and Tab moves through that category's settings and then
OK, Cancel and Apply. Every setting is a single button whose name is one
sentence: what it is, what it is set to, and what changing it does.

The menu bar has three menus on every page: the page's own, then Tools, then
Help. Alt opens it on the page's own menu, and the same work is in the menu as
on the buttons, so a button and its menu item can never behave differently.

Text to voice makes audio with Supertonic 3, on this computer. It reads the text
one piece at a time and appends to a single file as it goes, so a whole book is
never held in memory: the first audio arrives in seconds, and stopping stops
within a piece rather than at the end of the book. The language is chosen next
to the voice, on the page itself, so changing it is not a trip into Settings.
The ten voice names are the same everywhere, in the same order.

Download Models shows each model with its state and its size, with Download
Model, Delete Model and About. Deleting a model that a job is using waits until
you have the result of that job; if the job does not finish, the model is kept
and the app says so.

Listen after a conversion opens the converted document's text in Text to voice.
It does not start playing on its own.

## Bugs fixed

The progress step that said "Checking the Hindi text" no longer names a
language from a string in the code. Where a language is named at all, the name
comes from the model, and when the model does not name it the step does not
either. No screen in the app carries a hand-written language name now.

The Windows speech engine is gone, and so is the code around it: the "no Hindi
voice installed" message, the Phonon folder button and the SAPI audio device
workarounds all went with it. There is one speech path, and it is Supertonic.

The first-run model question is gone. The home page's status line says which
models are missing, once, and nothing blocks the window.

## Options added

Settings has four categories: OCR settings, TTS, UI-related and Output. Each one
has Reset to defaults, and Reset only touches the category you are looking at.

Speech speed, generation steps, the language, the default voice, the render DPI,
the reading mode, the number of CPU threads, whether to check for updates at
startup, whether the app speaks when no screen reader is running, the output
folder, and whether page headers and footers are kept.

Save to MP3 is in the Text to voice menu. A book read aloud is about a gigabyte
as a WAV, so the audio can be written as a compressed file.
