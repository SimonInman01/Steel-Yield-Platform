"""Opening a second drawing must show the second drawing.

The application serves the page it builds on a loopback port. Stopping that
server called ``shutdown()``, which ends the serving loop and leaves the
listening socket bound - and the class-wide ``allow_reuse_address = True``
then let the next drawing bind a second socket to the same port.

On Windows that bind succeeds. Two sockets listen, the older one goes on
answering, and the browser is shown the previous drawing. The new one was
read correctly, written correctly, and never displayed: the application
looked like it could not open a second file at all.

A refusal can be handled. A silently wrong page cannot, which is why the
server now declines to share a port and takes the next free one instead.
"""

from __future__ import annotations

import socket
import sys
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import app  # noqa: E402


def _get(port: int) -> str:
    with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=5) as r:
        return r.read().decode("utf-8")


def _close(srv) -> None:
    srv.shutdown()
    srv.server_close()


def test_the_second_page_is_the_one_served():
    """The whole bug, in four lines: serve, stop, serve again, read it back."""
    first, p1 = app._serve("<h1>FIRST</h1>")
    try:
        assert "FIRST" in _get(p1)
    finally:
        _close(first)

    second, p2 = app._serve("<h1>SECOND</h1>")
    try:
        body = _get(p2)
    finally:
        _close(second)
    assert "SECOND" in body
    assert "FIRST" not in body


def test_a_port_someone_else_holds_is_stepped_past_not_hijacked():
    """Another instance, or a viewer left running, legitimately holds it."""
    squatter = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    squatter.bind(("127.0.0.1", 0))       # whatever is free; the app's own
    squatter.listen(1)                     # port may be held by a real run
    taken = squatter.getsockname()[1]
    try:
        srv, port = app._serve("<h1>MINE</h1>", port=taken)
        try:
            assert port != taken, "bound a port another socket was holding"
            assert "MINE" in _get(port)
        finally:
            _close(srv)
    finally:
        squatter.close()


def test_the_socket_is_released_so_the_usual_port_comes_back():
    """A clean stop returns the port; otherwise every drawing drifts upward."""
    srv, p1 = app._serve("<h1>A</h1>")
    _close(srv)
    srv, p2 = app._serve("<h1>B</h1>")
    try:
        assert p2 == p1
    finally:
        _close(srv)


def test_the_base_server_class_is_not_modified_for_the_whole_process():
    """``socketserver.TCPServer.allow_reuse_address = True`` changed it.

    Set on the base class it applies to every server in the process - the
    editor's own server included - so one convenience here quietly changed
    the binding behaviour of code that never asked for it.
    """
    import socketserver

    assert socketserver.TCPServer.allow_reuse_address is False
