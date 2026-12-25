"""The windows. make_app gives the new one, or the first one when that cannot open."""


def make_app(kind, log, **parts):
    if kind != "classic":
        try:
            from .dashboard import App
        except (ImportError, OSError) as error:  # not installed yet, or Windows blocked a part of it
            log.warning("window: using the classic one, because: %s", error)
        else:
            return App(**parts)
    from .classic import App
    app = App(**parts)
    if kind != "classic":
        app.say("The new window could not open, so this is the first one. Everything works here too. "
                "To install what is missing, close Backflip and open it once with start.bat.")
    return app
