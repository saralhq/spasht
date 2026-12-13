# Repairing the words the OCR damages, and why it is not in the app yet

Written 13 December 2026, from a real 232-page Hindi textbook (class 8). The
defect: a handful of words come out of the OCR with the wrong conjunct, and a
reader has no way to know the word in front of them is wrong.

    शब्दार्थ    came out   शब्दार्य    7 times
    निम्नलिखित  came out   निस्लिखित  14 times
    शब्द-युग्म  came out   शब्द-युम्म  3 times
    वृन्द       came out   वून्द       4 times

28 occurrences in that book.

## Why a rule is not enough

The obvious rule, "replace `र्य` with `र्थ`", corrupts correct Hindi: `कार्य`
and `आश्चर्य` both end in the same letters. Any substitution applied without a
dictionary turns a wrong word into a different wrong word, or a right one into a
wrong one. That is worse than leaving it.

## What was measured

The test that works is: a word is repaired only when the form in the book is not
a word and exactly one form reachable by a known OCR confusion is a word.

Word list tried: the GNU Aspell Hindi word list (janabhaaratii team, 2005), the
same data the LibreOffice `hi_IN` dictionary repackages. 207,694 entries,
4.84 MB as plain text, 0.83 MB gzipped. **Licence: GPL v2 or later.** That is why
it is not shipped: this app is MIT, and a GPL word list inside it is a licence
question for ever, in exchange for 13 words in one book.

What the measurement showed:

* the list holds `शब्दार्थ`, `निम्नलिखित`, `वृन्द`, `वृन्दावन` and `कार्य`, and
  does not hold `शब्दार्य`, `निस्लिखित`, `वून्द` or `शब्द-युम्म`, so the test
  above is a real test on a real book;
* the list covers 40% of the distinct words in that book (59% of occurrences),
  because it holds stems and Hindi inflections are not in it. It cannot be used
  as a general spell checker, only as the "is this a word" side of the rule;
* with substitutions over the confusions `र्य`/`र्थ`, `म्म`/`ग्म`, `वू`/`वृ` and
  `स्ल`/`म्न`, **13 of the 28 occurrences repair and no correct word in the book
  is touched**. Those 13 are `शब्दार्य` -> `शब्दार्थ` (7), `युम्म` -> `युग्म`
  (2), `वून्द` -> `वृन्द` (1), and two the bug list did not have:
  `धैर्थ` -> `धैर्य` (2), `आश्चर्थ` -> `आश्चर्य` (1);
* the other 15 do not yield to substitution. `निम्नलिखित` has one character more
  than `निस्लिखित`, so the OCR dropped a nasal as well as misreading `म` as `स`.
  Those need insertion and deletion candidates too, which is where false
  corrections start, and each one has to be looked at by hand.

## If this is ever picked up

1. Choose a word list whose licence can live with the app's. Nothing permissive
   of a useful size was found; a Wiktionary extract (CC BY-SA) is the other
   route, and it carries its own attribution and share-alike terms.
2. Keep the rule narrow: only a word that is not in the list, and only when
   exactly one candidate is. Never "correct" a word that is already a word.
3. Measure on this book before and after: 13 repairs, 0 correct words touched is
   the number to beat, and the 15 insertion cases have to be listed one by one.
