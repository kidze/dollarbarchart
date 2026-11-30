"""The chart's settings dialog (static/settings.js): runs the cases of tests/settings_cases.js in a headless browser, on a
page with the chart library, the page's styles, ui.js and settings.js and a stand-in for the rest of the app, served by
the server of tests/test_scripts.py. Skipped when no Chromium-based browser is installed. Run with
`python tests/test_settings.py` or `pytest`."""
import http.server
import json
import threading

import test_scripts
from test_pine import browser, run_page

PAGE = ('<!doctype html><meta charset="utf-8"><link rel="stylesheet" href="/static/app.css">'
        '<div id="wrap" style="width:900px;height:500px;flex:none"><div id="chart"></div>'
        '<div id="legend"><div id="lgBar"></div><div id="lgInd"></div><div id="lgScr"></div></div></div><pre id="out"></pre>'
        '<script>window.onerror = function(m, s, l, c){ var o = document.getElementById("out");'
        ' if (!o.textContent) o.textContent = JSON.stringify({cases: [{name: "the page", ok: false, msg: m + " at " + s + ":" + l + ":" + c}]}); };</script>'
        '<script src="/lightweight-charts.js"></script><script src="/static/ui.js"></script><script src="/static/settings.js"></script>'
        '<script src="/tests/settings_cases.js"></script>')


class Handler(test_scripts.Handler):
    def do_GET(self):
        if self.path.split("?")[0] == "/test.html":
            body = PAGE.encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
            return
        super().do_GET()


def run_cases():
    """The results of tests/settings_cases.js: a list of {name, ok, msg}, or None when there is no browser to run them in."""
    if not browser():
        return None
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        text = run_page(f"http://127.0.0.1:{srv.server_address[1]}/test.html", "(document.getElementById('out') || {}).textContent || ''")
        return None if text is None else json.loads(text)["cases"]
    finally:
        srv.shutdown()
        srv.server_close()


def test_settings_cases():
    cases = run_cases()
    if cases is None:
        try:
            import pytest
            pytest.skip("no Chromium-based browser to run static/settings.js in")
        except ImportError:
            print("skipped: no Chromium-based browser")
            return
    failed = [c for c in cases if not c["ok"]]
    assert len(cases) >= 11, f"only {len(cases)} cases ran"
    assert not failed, "\n\n".join(f"{c['name']}:\n{c.get('msg', '')}" for c in failed)


if __name__ == "__main__":
    res = run_cases()
    if res is None:
        print("skipped: no Chromium-based browser")
    else:
        for c in res:
            print("ok  " if c["ok"] else "FAIL", c["name"])
            if not c["ok"]:
                print("    " + c.get("msg", "").replace("\n", "\n    "))
        print(f"{sum(c['ok'] for c in res)}/{len(res)} passed")
        raise SystemExit(0 if all(c["ok"] for c in res) else 1)
