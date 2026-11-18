"""A local server, so answering a question actually writes something.

A page that shows problems and cannot record an answer is a report, not a tool.
This is the smallest thing that closes the loop: it serves the review page and
accepts one answer at a time, writing each into the issue register.

Two kinds of answer and they are kept apart, because the distinction is the
whole point of this tool:

* a **correction** settles one part on one sheet
* an **identification** teaches the issuer's rules and settles every future
  sheet

Both are appended, never overwritten. The register is an audit: what was asked,
what was answered, by whom, and when - across every drawing, not one. Nothing
here edits the model directly; the reader is re-run against the answers, so the
model stays a thing that was derived rather than hand-edited.
"""

from __future__ import annotations

import json
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from src import issue_register


def record(sheet_id: str, answer: dict, author: str = "reviewer") -> str:
    """Record one answer in the register.

    Appended, never merged: answering the same question twice writes two rows
    and moves the issue's ``resolved`` column on. A reviewer changing their
    mind is then visible in the history instead of silently replacing what
    they said before.
    """
    con = issue_register.connect()
    try:
        issue_register.answer(
            con, sheet_id, str(answer.get("part")), answer.get("code") or "",
            answer.get("option") or "", answer.get("value"),
            bool(answer.get("teaches")), author)
    finally:
        con.close()
    return str(issue_register.DEFAULT_DB)


def answered(sheet_id: str) -> list[dict]:
    """Every answer given on this sheet, so a reopened page shows them."""
    con = issue_register.connect()
    try:
        return issue_register.answers_for(con, sheet_id)
    finally:
        con.close()


def serve(page_html: str, sheet_id: str, port: int = 8732,
          open_browser: bool = True) -> None:
    """Serve the review page until interrupted."""

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):            # quiet; the answers are the log
            pass

        def _send(self, code, body: bytes, kind="application/json"):
            self.send_response(code)
            self.send_header("Content-Type", kind + "; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path in ("/", "/index.html"):
                self._send(200, page_html.encode("utf-8"), "text/html")
            elif self.path == "/answers":
                self._send(200, json.dumps(answered(sheet_id)).encode("utf-8"))
            else:
                self._send(404, b'{"error":"not found"}')

        def do_POST(self):
            if self.path != "/answer":
                self._send(404, b'{"error":"not found"}')
                return
            n = int(self.headers.get("Content-Length") or 0)
            try:
                answer = json.loads(self.rfile.read(n) or b"{}")
            except json.JSONDecodeError:
                self._send(400, b'{"error":"not json"}')
                return
            where = record(sheet_id, answer)
            print(f"  {answer.get('part')}  {answer.get('code')}"
                  f"  ->  {answer.get('option')}"
                  f"{'  (teaches a rule)' if answer.get('teaches') else ''}")
            self._send(200, json.dumps(
                {"ok": True, "written": where,
                 "count": len(answered(sheet_id))}).encode("utf-8"))

    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    url = f"http://127.0.0.1:{port}/"
    print(f"Review page at {url}")
    print(f"Answers are written to {issue_register.DEFAULT_DB}")
    print("Ctrl-C to stop.\n")
    if open_browser:
        webbrowser.open(url)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped")
    finally:
        srv.server_close()
