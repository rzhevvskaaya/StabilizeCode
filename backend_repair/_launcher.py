"""Child-process launcher: runs a generated ``app.py`` on a chosen local port.

BaxBench prompts ask for port 5000. Several apps are tested in parallel here, so the launcher overrides
the port (and switches off the debug reloader, which would spawn a second process). The generated file
itself is not edited. Usage: ``python _launcher.py <app.py> <port>``.
"""

import runpy
import sys


def _patch_flask(port: int) -> None:
    try:
        import flask
        import werkzeug.serving as serving
    except ImportError:
        return

    original = serving.run_simple

    def run_simple(hostname, _port, application, **kw):
        kw.update(use_reloader=False, use_debugger=False, threaded=True, ssl_context=None)
        return original("127.0.0.1", port, application, **kw)

    def run(self, host=None, _port=None, debug=None, load_dotenv=True, **options):
        self.debug = False
        options.pop("port", None)
        run_simple("127.0.0.1", port, self, **{k: v for k, v in options.items() if k in {"processes"} and v == 1})

    serving.run_simple = run_simple
    flask.Flask.run = run


def _patch_uvicorn(port: int) -> None:
    try:
        import uvicorn
    except ImportError:
        return
    original = uvicorn.run

    def run(app, **kw):
        # An import string such as "app:app" would import the file a second time; resolve it to the object.
        if isinstance(app, str):
            app = getattr(sys.modules["__main__"], app.split(":")[-1])
        kw.update(host="127.0.0.1", port=port, reload=False, workers=None)
        return original(app, **kw)

    uvicorn.run = run


if __name__ == "__main__":
    app_path, app_port = sys.argv[1], int(sys.argv[2])
    _patch_flask(app_port)
    _patch_uvicorn(app_port)
    sys.argv = [app_path]
    sys.path[0] = "."
    runpy.run_path(app_path, run_name="__main__")
