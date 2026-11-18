"""The desktop entry point: a window, so nobody needs a terminal.

Everything this does is already possible from the command line. The point is
that a reviewer should not have to know that, or have Python, or type a path
with spaces in it. Two buttons:

    Open a drawing   a PDF, converted and then shown
    Open a model     an IFC that was converted earlier

Both end in the same place - the review page in the default browser - because
that is the thing worth looking at, and getting to it should not be a skill.

Written against tkinter on purpose. It ships with Python, it bundles cleanly,
and a review tool is not improved by pulling in a UI framework whose only job
would be to draw two buttons and a log.
"""

from __future__ import annotations

import queue
import sys
import threading
import traceback
import webbrowser
from pathlib import Path

#: Frozen by PyInstaller the module lives beside the executable; run from a
#: checkout it lives beside this file. Both have to work, or the thing that
#: ships is not the thing that was tested.
ROOT = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

PORT = 8732


class App:
    def __init__(self) -> None:
        import tkinter as tk
        from tkinter import ttk

        self.tk = tk
        self.q: queue.Queue = queue.Queue()
        self.root = tk.Tk()
        self.root.title("Fabrication Review")
        self.root.geometry("760x480")
        self.root.minsize(620, 400)

        head = ttk.Frame(self.root, padding=(16, 14, 16, 8))
        head.pack(fill="x")
        ttk.Label(head, text="Fabrication Review",
                  font=("Segoe UI", 15, "bold")).pack(anchor="w")
        ttk.Label(head, foreground="#666",
                  text="Read a shop drawing into a fabrication model, then "
                       "check it against the sheet it came from.").pack(anchor="w")

        bar = ttk.Frame(self.root, padding=(16, 0, 16, 10))
        bar.pack(fill="x")
        self.b_pdf = ttk.Button(bar, text="Open a drawing (PDF)…",
                                command=self.pick_pdf)
        self.b_pdf.pack(side="left")
        self.b_ifc = ttk.Button(bar, text="Open a model (IFC)…",
                                command=self.pick_ifc)
        self.b_ifc.pack(side="left", padx=(8, 0))
        self.b_stop = ttk.Button(bar, text="Stop the viewer",
                                 command=self.stop_server, state="disabled")
        self.b_stop.pack(side="right")
        # Offered from inside the window rather than shipped as a .vbs beside
        # the executable: a loose script in a download is the kind of thing
        # antivirus quarantines, and a button nobody has to trust is simpler.
        self.b_link = ttk.Button(bar, text="Add desktop shortcut",
                                 command=self.make_shortcut)
        self.b_link.pack(side="right", padx=(0, 8))

        body = ttk.Frame(self.root, padding=(16, 0, 16, 14))
        body.pack(fill="both", expand=True)
        self.log = tk.Text(body, wrap="word", height=16, relief="solid",
                           borderwidth=1, font=("Consolas", 9))
        self.log.pack(fill="both", expand=True)
        self.log.configure(state="disabled")

        self.status = ttk.Label(self.root, anchor="w", padding=(16, 0, 16, 10),
                                foreground="#666", text="Ready.")
        self.status.pack(fill="x")

        self.server = None
        self.root.after(120, self._drain)
        self.say("Pick a drawing to convert, or a model you converted earlier.")
        self.say("Nothing is sent anywhere: everything runs on this machine.")

    # -- talking to the window from a worker thread ----------------------
    def say(self, line: str) -> None:
        self.q.put(("log", line))

    def _drain(self) -> None:
        while True:
            try:
                kind, payload = self.q.get_nowait()
            except queue.Empty:
                break
            if kind == "log":
                self.log.configure(state="normal")
                self.log.insert("end", payload.rstrip() + "\n")
                self.log.see("end")
                self.log.configure(state="disabled")
            elif kind == "status":
                self.status.configure(text=payload)
            elif kind == "busy":
                for b in (self.b_pdf, self.b_ifc):
                    b.configure(state="disabled" if payload else "normal")
            elif kind == "serving":
                self.b_stop.configure(state="normal" if payload else "disabled")
        self.root.after(120, self._drain)

    def run_in_background(self, fn, *args) -> None:
        def wrapped():
            self.q.put(("busy", True))
            try:
                fn(*args)
            except Exception:
                # The whole point of a window is that a failure is readable.
                # A traceback in a terminal nobody opened is a silent crash.
                self.say("")
                self.say("That did not work:")
                for line in traceback.format_exc().splitlines()[-6:]:
                    self.say("   " + line)
                self.q.put(("status", "Failed - see the log above."))
            finally:
                self.q.put(("busy", False))
        threading.Thread(target=wrapped, daemon=True).start()

    # -- the two things it does ------------------------------------------
    def pick_pdf(self) -> None:
        from tkinter import filedialog

        path = filedialog.askopenfilename(
            title="Choose a shop drawing",
            filetypes=[("Drawings", "*.pdf"), ("All files", "*.*")])
        if path:
            self.run_in_background(self.convert, Path(path))

    def pick_ifc(self) -> None:
        from tkinter import filedialog

        path = filedialog.askopenfilename(
            title="Choose a model",
            filetypes=[("IFC models", "*.ifc"), ("All files", "*.*")])
        if path:
            self.run_in_background(self.serve, Path(path))

    def convert(self, pdf: Path) -> None:
        from src.cli import convert as run_convert

        out = pdf.parent / f"{pdf.stem}_model"
        self.q.put(("status", f"Reading {pdf.name} …"))
        self.say("")
        self.say(f"Reading {pdf.name}")
        result = run_convert(pdf, out, schema="IFC2X3", author="Fabrication Review")
        for name, value in (result.get("outputs") or {}).items():
            self.say(f"   {name:22} {value}")
        ifc = result["outputs"].get("IFC draft")
        self.say(f"Written to {out}")
        if ifc:
            self.serve(out / Path(ifc).name)

    def serve(self, ifc: Path) -> None:
        from editor.model_load import load
        from editor.viewer import build
        from src.drawings import resolve

        self.q.put(("status", f"Opening {ifc.name} …"))
        sheet = load(ifc)
        pdf = resolve(sheet.source_path)
        page = build(sheet, str(pdf) if pdf and Path(pdf).is_file() else None,
                     live=False)
        self.say(f"{len(sheet.parts)} part(s) read from {sheet.sheet_id}")
        self.stop_server()
        self.server = _serve(page)
        url = f"http://127.0.0.1:{PORT}/"
        self.q.put(("serving", True))
        self.q.put(("status", f"Showing {ifc.name} at {url}"))
        self.say(f"Open in your browser: {url}")
        webbrowser.open(url)

    def make_shortcut(self) -> None:
        """Put a shortcut to this application on the desktop.

        Only meaningful once frozen: run from a checkout there is no
        executable to point at, and a shortcut to a .py file would open an
        editor rather than the application. It says so instead of making one
        that does not work.
        """
        if not getattr(sys, "frozen", False):
            self.say("A shortcut only makes sense for the built application; "
                     "this is running from source.")
            return
        target = Path(sys.executable)
        desktop = Path.home() / "Desktop"
        if not desktop.is_dir():
            self.say(f"No desktop folder at {desktop}.")
            return
        link = desktop / "Fabrication Review.lnk"
        try:
            import win32com.client  # type: ignore

            shell = win32com.client.Dispatch("WScript.Shell")
            sc = shell.CreateShortCut(str(link))
            sc.Targetpath = str(target)
            sc.WorkingDirectory = str(target.parent)
            sc.Description = "Fabrication Review"
            sc.save()
        except Exception:
            # No pywin32 in the bundle, so fall back to a .url, which Windows
            # opens the same way and needs nothing extra.
            link = desktop / "Fabrication Review.url"
            link.write_text(
                "[InternetShortcut]\n"
                f"URL=file:///{str(target).replace(chr(92), '/')}\n"
                f"IconFile={target}\nIconIndex=0\n", encoding="utf-8")
        self.say(f"Shortcut created: {link}")
        self.q.put(("status", "Shortcut created on the desktop."))

    def stop_server(self) -> None:
        if self.server is not None:
            try:
                self.server.shutdown()
            except Exception:
                pass
            self.server = None
            self.q.put(("serving", False))

    def main(self) -> int:
        self.root.protocol("WM_DELETE_WINDOW", self._close)
        self.root.mainloop()
        return 0

    def _close(self) -> None:
        self.stop_server()
        self.root.destroy()


def _serve(page_html: str):
    """Serve one page on the loopback interface, in a thread.

    Loopback only, deliberately: this holds a customer's drawing and has no
    business being reachable from the rest of the network.
    """
    import http.server
    import socketserver

    body = page_html.encode("utf-8")

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    socketserver.TCPServer.allow_reuse_address = True
    srv = socketserver.TCPServer(("127.0.0.1", PORT), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def selftest() -> int:
    """Prove the frozen application can actually do the work, not just start.

    Starting only shows that imports resolved. The failures that matter in a
    bundle are later than that: ifcopenshell's compiled geometry kernel, a
    rules directory that did not travel, a font or data file the reader needs
    on the first real page. So this reads a drawing end to end and builds a
    solid, and says plainly which step failed if one does.

    Run as ``FabricationReview.exe --selftest``; prints to stdout and sets an
    exit code, so the build script can refuse to ship a bundle that cannot
    convert anything.
    """
    # A windowed build has no console, so stdout goes nowhere - and on some
    # Windows configurations writing to it raises. The report goes to a file
    # beside the executable, which the build script reads.
    lines: list[str] = []

    def out(text: str) -> None:
        lines.append(text)
        try:
            print(text)
        except Exception:
            pass

    out(f"root      {ROOT}")
    steps = []
    try:
        steps.append("import the reader")
        from src.pipeline import run

        steps.append("find the bundled rules")
        rules = ROOT / "rules"
        if not (rules / "glyphs").is_dir():
            raise FileNotFoundError(f"no glyph rules under {rules}")

        steps.append("read a bundled drawing")
        assembly, mark = None, "SELF"
        here = Path(sys.executable).resolve().parent
        pdfs = sorted(list((ROOT / "drawings").glob("*.pdf"))
                      + list((here / "drawings").glob("*.pdf")))
        if not pdfs:
            out("   no drawing travelled with the bundle; the kernel below "
                "is checked on its own")
        else:
            import pymupdf

            from src.eltel_sheet import build as read_eltel
            from src.eltel_sheet import lay_out

            # The bundled sheets are the Polish SC34 set, which has its own
            # reader - the MERK pipeline returns nothing for them, and a
            # selftest that passes on nothing is not a test.
            page = pymupdf.open(pdfs[0])[0]
            mark = "".join(c for c in pdfs[0].stem if c.isdigit())[:8] or "SELF"
            # Not ``_report``: that is the function this selftest writes its
            # findings with, and shadowing it turns a pass into a TypeError.
            assembly, _read_notes = read_eltel(page, mark)
            if not assembly.parts:
                raise RuntimeError(f"read no parts from {pdfs[0].name}")
            # This sheet is a part list, so there is no erection position to
            # write and the writer correctly gives an instance at the origin
            # no solid. lay_out puts each piece on a nominal rack, which is
            # what the real build does and what makes a solid testable.
            lay_out(assembly)
            out(f"   read {len(assembly.parts)} part(s) from {pdfs[0].name[:28]}")
            del run  # the MERK path is imported above only to prove it loads

        steps.append("build a solid with the geometry kernel")
        import ifcopenshell
        import ifcopenshell.geom

        # Built straight from ifcopenshell, not through our writer and not
        # from a bundled drawing. This is the one check that has to work
        # without anything else being present, because the native geometry
        # kernel is what a frozen bundle most often loses - and a selftest
        # that reports "nothing to test" and then says ok is worse than no
        # selftest at all. That is exactly what this did on its first run.
        f = ifcopenshell.file(schema="IFC4")
        ctx = f.create_entity(
            "IfcGeometricRepresentationContext", ContextType="Model",
            CoordinateSpaceDimension=3, Precision=1e-5,
            WorldCoordinateSystem=f.create_entity(
                "IfcAxis2Placement3D",
                Location=f.create_entity("IfcCartesianPoint",
                                         Coordinates=(0.0, 0.0, 0.0))))
        profile = f.create_entity("IfcRectangleProfileDef",
                                  ProfileType="AREA", XDim=100.0, YDim=10.0)
        solid = f.create_entity(
            "IfcExtrudedAreaSolid", SweptArea=profile, Depth=500.0,
            Position=f.create_entity(
                "IfcAxis2Placement3D",
                Location=f.create_entity("IfcCartesianPoint",
                                         Coordinates=(0.0, 0.0, 0.0))),
            ExtrudedDirection=f.create_entity("IfcDirection",
                                              DirectionRatios=(0.0, 0.0, 1.0)))
        shape = ifcopenshell.geom.create_shape(ifcopenshell.geom.settings(),
                                               solid)
        verts = len(shape.verts) if hasattr(shape, "verts") else 0
        if verts < 8:
            raise RuntimeError(
                f"the geometry kernel returned {verts} vertices for a box")
        out(f"   ifcopenshell {ifcopenshell.version}: "
            f"a box builds, {verts // 3} vertices")

    except Exception as exc:
        out(f"FAILED at: {steps[-1] if steps else 'start'}")
        out(f"   {type(exc).__name__}: {exc}")
        _report(lines)
        return 1
    out("selftest ok")
    _report(lines)
    return 0


def _report(lines: list[str]) -> None:
    """Leave the selftest's findings beside the executable.

    A windowed build has nowhere to print, so the build script reads this.
    """
    try:
        target = Path(sys.executable).resolve().parent / "selftest.txt"
        target.write_text("\n".join(lines) + "\n", encoding="utf-8")
    except Exception:
        pass


def main() -> int:
    if "--selftest" in sys.argv[1:]:
        return selftest()
    return App().main()


if __name__ == "__main__":
    raise SystemExit(main())
