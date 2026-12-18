# What's new in 1.1

Draft for the 1.1 release. Each release gets three parts, in this order: what
is new, which bugs were fixed, and which options were added. Edit this file as
you like; the app reads it and shows it word for word.

## What's new

Convert PDF and Text to voice now work the way Accessible YouTube Downloader Pro
does, because that is the flow he asked for. Each opens in a window of its own.
The main window stays open and usable behind it. When you press Convert or
Generate, the window you started from goes away and a progress window takes its
place: the percentage, the steps as they happen, and Stop. When the work ends
the progress window closes, a dialog says what was made, and the window you
started from comes back with its field focused and empty, ready for the next
file or the next text. Nothing moves the keyboard by itself, and nothing is
spoken over you.

Home, Download Models, Settings and What's New are still pages in the main
window, so nothing is left behind and Alt+Tab is never needed to find them. The
window title says which page you are on.

Escape asks before it throws work away: in an input window when there is a PDF
chosen or a text typed, and in the progress window before a running job stops.
Backspace does nothing anywhere in the app. Closing the main window while a job
is running asks first.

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

The app says nothing out loud any more. Every message is text on the page or in
a window, for the screen reader to read when the user chooses: no status
narration, no "Downloading", no "Playing", no progress sentences. The only
audio the app makes is the speech asked for on the Text to voice page. The
"speak status" setting went with the narration it controlled.

The Application menu works again: the page's own menu items were bound to the
menu item object, which never raises a command event, so none of them ran. They
are bound to their ids now.

Enter on a model in the Download Models list downloads it, and on a model that
is already downloaded it says so in a window.

Text to audio no longer goes quiet: a run that fails says why in a window, a
page is never left thinking a run is still going, and a run that comes back
with no audio says so instead of offering Play.

Play plays the file that was written and says so, with the path, when nothing
starts.

Press Alt for the menu bar is written on the Home page again, and a page's
heading is no longer a Tab stop, so tabbing back to the top does not repeat the
whole page description.

A page's heading is plain text now, out of the Tab order, so tabbing back to
the top no longer reads the whole page description again. The description is
said once, when the page opens.

Play plays the file that was written, and the player stops the audio control
before loading the next file: a control that has just finished a file will not
play another one, which is why Play could do nothing at all. If nothing starts,
the app now says so and gives the path of the audio file to open.

The progress window is a window of its own that does not block the app: five
lines to arrow through (percentage, total size, downloaded, remaining, speed),
then what the job is doing, a progress bar, and Stop. Escape stops at once
without a question; closing the window while a job runs asks first. The
milestones are still spoken, and nothing is said on a tick.

A finished job ends in a window that says what was made, with Open the file,
Open the folder and Close, and Close is the default.

The speech model download shows its real progress now, counted the same way the
OCR download is, so it can be watched and cancelled like any other job.

With a screen reader running, the app now says its messages through NVDA's own
controller client instead of staying silent: "This model is already downloaded",
"Indra OCR is ready", a failure and its reason, and the result of a conversion
all reach the reader. A machine without the NVDA client falls back to the app's
own voice.

A running job now has a window of its own: the line it is on, a short list of
what has really changed, a progress bar and Cancel, with the main window left
where it is. It says six things and no more: that it started, a quarter, a half,
three quarters, that it finished, or that it failed. Nothing is said on every
tick, and the same sentence is never said twice. Focus opens on the list and
Escape cancels; the line is text, never an edit box.

The model download shows the real number of megabytes, counted by the
downloader itself. The old count was measured from the model's folder, which
only changes when a whole file has landed, so it sat at 21 of about 89 MB for
most of the download.

A finished model download now says so in a window, and OK puts focus straight
on that model's row in the list. Enter on a row downloads that model; on an
installed model it says it is already downloaded. The Application menu offers
Download Model, Delete Model and About for the row in the list.

No label shows or speaks an ampersand any more: a mnemonic marker is read aloud
as "and". Every button shows its shortcut beside its words instead, and every
control on every page has a name and a description a screen reader reads.

The status line on every page is text now, not a read-only edit box: it is not
a Tab stop, so it cannot be landed in by accident and it cannot sit between a
dialog and the list the user wants next.

There is no Back button on any page any more: Escape is the way back to the
home page from everywhere, and the shortcut list says so once.

Text to voice now reads top to bottom in the order the work happens: the text,
then Voice, then Language, then Generate, then Play. Each dropdown carries its
label as its own name, so Tab says it once instead of twice. A page's
description is read when the page opens and is on the heading when you go back
to it, instead of being repeated at every control.

Audio from the Text to voice page is written again. The speech model returns
its waveform as one channel wrapped in an extra dimension, and converting a
row of that to a number raised "only 0-dimensional arrays can be converted to
Python scalars" before a single word was written.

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
