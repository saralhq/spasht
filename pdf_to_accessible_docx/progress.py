"""What a running job says, and when it says it.

A blind user needs three things from a job: that it started, that it is still
moving, and how it ended.  Everything else is noise.  A line that repeats on
every tick is worse than silence: it holds the screen reader's voice hostage,
and the user cannot answer a message, open a menu or stop the job without
fighting it.

The rules live here, in one place, so the progress window and its tests cannot
disagree:

* one sentence when the job starts;
* one sentence at a quarter, a half and three quarters;
* one sentence when it ends, and one when it fails;
* the same sentence is never said twice, whatever the numbers do;
* a tick that jumps past several marks says the furthest mark only, and the
  marks it jumped over are never said afterwards;
* a tick with no number says nothing at all.
"""

from __future__ import annotations

# (fraction, the words for that mark).  In this order, and said once each.
MARKS = ((0.25, "a quarter done"), (0.5, "half done"), (0.75, "three quarters done"))


class ProgressSpeech:
    """The sentences one job is allowed to say, and nothing else."""

    def __init__(self, title: str):
        self.title = title
        self._said: set = set()
        self._marks_left = list(MARKS)
        self._started = False
        self._ended = False

    # -- what a job may say ------------------------------------------------
    def start(self):
        """The sentence for the moment the window opens, or None."""
        if self._started or self._ended:
            return None
        self._started = True
        return self._once("%s." % self.title)

    def tick(self, fraction):
        """The one sentence a progress tick earns, or None."""
        if self._ended or fraction is None:
            return None
        reached = None
        while self._marks_left and fraction >= self._marks_left[0][0]:
            reached = self._marks_left.pop(0)[1]
        if reached is None:
            return None
        return self._once("%s: %s." % (self.title, reached))

    def done(self, message=None):
        """The sentence for a job that finished, with the outcome if there is one."""
        if self._ended:
            return None
        self._ended = True
        sentence = "%s: finished." % self.title
        if message:
            sentence = "%s %s" % (sentence, message)
        return self._once(sentence)

    def failed(self, message=None):
        """The sentence for a job that stopped without a result."""
        if self._ended:
            return None
        self._ended = True
        sentence = "%s: failed." % self.title
        if message:
            sentence = "%s %s" % (sentence, message)
        return self._once(sentence)

    # -- the one rule, in one place ----------------------------------------
    def _once(self, sentence):
        if not sentence or sentence in self._said:
            return None
        self._said.add(sentence)
        return sentence
