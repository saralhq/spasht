"""Small helpers the window needs that do not need a window to be tested."""

from __future__ import annotations


def step_dialog(dialog, text, fraction=None):
    """Tell the progress window, unless the user has already closed it.

    After a cancel the window can be gone while the worker is still finishing a
    page.  A bare CallAfter would then raise inside the main loop, and that ends
    the whole app mid-conversion.
    """
    try:
        dialog.step(text, fraction)
    except Exception:
        pass


def model_prompt(megabytes):
    """The first-run question about the OCR models, in English and in Hindi.

    Five paragraphs, then the question on its own line.  The download cannot be
    interrupted once it starts, and a student on metered data deserves to know
    that before pressing the button rather than after.
    """
    return (
        "The OCR engine needs its models before it can read a PDF."
        "\n\n"
        "They are about %d megabytes, they are downloaded once, and they stay on this computer. "
        "Nothing is sent anywhere."
        "\n\n"
        "Once the download starts it cannot be interrupted, so press Not now if you are on "
        "metered data."
        "\n\n"
        "\u0913\u0938\u0940\u0906\u0930 \u092e\u0949\u0921\u0932 \u0932\u0917\u092d\u0917 %d "
        "\u092e\u0947\u0917\u093e\u092c\u093e\u0907\u091f \u0915\u0947 \u0939\u0948\u0902, "
        "\u090f\u0915 \u092c\u093e\u0930 \u0921\u093e\u0909\u0928\u0932\u094b\u0921 "
        "\u0939\u094b\u0915\u0930 \u0907\u0938\u0940 "
        "\u0915\u0902\u092a\u094d\u092f\u0942\u091f\u0930 \u092a\u0930 \u0930\u0939\u0924\u0947 "
        "\u0939\u0948\u0902\u0964"
        "\n\n"
        "\u0921\u093e\u0909\u0928\u0932\u094b\u0921 \u0936\u0941\u0930\u0942 "
        "\u0939\u094b\u0928\u0947 \u0915\u0947 \u092c\u093e\u0926 \u0930\u094b\u0915\u093e "
        "\u0928\u0939\u0940\u0902 \u091c\u093e \u0938\u0915\u0924\u093e, "
        "\u0907\u0938\u0932\u093f\u090f \u092e\u0940\u091f\u0930\u094d\u0921 "
        "\u0921\u0947\u091f\u093e \u092a\u0930 \u0939\u094b\u0902 \u0924\u094b Not now "
        "\u0926\u092c\u093e\u090f\u0902\u0964"
        "\n\n"
        "Download them now?" % (megabytes, megabytes)
    )


def bounded_answer(start, report, seconds=90, call_after=None, call_later=None):
    """Answer the user exactly once, even if the work never comes back.

    start(done) runs on a worker thread and calls done(message) when it has
    finished.  If nothing comes back within `seconds`, the user is told it is
    taking too long instead, because a Windows speech call on a machine with no
    audio device can block for minutes while the window says "please wait".

    call_after and call_later exist so this can be tested without a window;
    they default to calling straight through.
    """
    import threading

    state = {"answered": False, "finished": False}
    call_after = call_after or (lambda function, *args: function(*args))
    call_later = call_later or (lambda _ms, function, *args: function(*args))

    def answer(message):
        if state["answered"]:
            return
        state["answered"] = True
        report(message)

    def done(message):
        state["finished"] = True
        call_after(answer, message)

    def too_long():
        if state["finished"]:
            return
        answer("Still writing after %d seconds, so the audio file may not have been "
               "written. This machine may have no audio device; the Word file itself "
               "is fine." % seconds)

    threading.Thread(target=start, args=(done,), daemon=True).start()
    call_later(seconds * 1000, too_long)
