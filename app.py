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
        from editor.brand import load as load_brand

        self.brand = load_brand()
        # The title bar already says what this is, so the window does not say
        # it again: a heading that repeats the title bar costs the most
        # valuable strip of the window and tells the reader nothing they have
        # not just read. The company name is gone from both, and the
        # white-label mechanism is left in place - see rules/brand.json.
        self.root.title(self.brand.product
                        + (f" - {self.brand.company}" if self.brand.company else ""))
        self.root.geometry("880x248")
        self.root.minsize(700, 248)

        style = ttk.Style()
        # One of these is the job and the other is occasional. Drawn
        # identically, the reader has to work out which is which every time.
        style.configure("Primary.TButton", font=("Segoe UI", 10, "bold"),
                        padding=(16, 9))
        style.configure("Secondary.TButton", padding=(12, 9))
        style.configure("Quiet.TButton", padding=(8, 3))

        head = ttk.Frame(self.root, padding=(20, 18, 20, 12))
        head.pack(fill="x")
        ttk.Label(head, foreground="#555", font=("Segoe UI", 10),
                  text="Read a shop drawing into a fabrication model, then "
                       "check it against the sheet it came from.").pack(anchor="w")

        bar = ttk.Frame(self.root, padding=(20, 0, 20, 4))
        bar.pack(fill="x")
        self.b_pdf = ttk.Button(bar, text="Open a drawing…",
                                style="Primary.TButton", command=self.pick_pdf)
        self.b_pdf.pack(side="left")
        self.b_ifc = ttk.Button(bar, text="Open a model…",
                                style="Secondary.TButton", command=self.pick_ifc)
        self.b_ifc.pack(side="left", padx=(10, 0))
        # Packed only while something is actually being served. A control
        # greyed out whenever you look at it is furniture: it cannot be used,
        # and it does not teach what would make it usable.
        self.b_stop = ttk.Button(bar, text="Stop the viewer",
                                 style="Quiet.TButton", command=self.stop_server)

        # Visible system status. A forty-second conversion that only greys
        # two buttons reads as a hang, and the first thing anyone does to a
        # window that looks hung is click it again.
        self.busy = ttk.Frame(self.root, padding=(20, 10, 20, 0))
        self.progress = ttk.Progressbar(self.busy, mode="indeterminate")
        self.progress.pack(fill="x")

        # The answer, above the detail, as things to press rather than paths
        # to find in a log and copy out. Hidden until there is an answer.
        self.result = ttk.Frame(self.root, padding=(20, 14, 20, 0))
        self.r_text = ttk.Label(self.result, font=("Segoe UI", 11, "bold"))
        self.r_text.pack(anchor="w")
        r_bar = ttk.Frame(self.result)
        r_bar.pack(anchor="w", pady=(9, 0))
        self.b_view = ttk.Button(r_bar, text="Open the viewer",
                                 style="Secondary.TButton",
                                 command=self._open_view)
        self.b_view.pack(side="left")
        self.b_folder = ttk.Button(r_bar, text="Open the folder",
                                   style="Secondary.TButton",
                                   command=self._open_folder)
        self.b_folder.pack(side="left", padx=(10, 0))
        self._url = None
        self._folder = None

        # Held on the instance because the progress bar and the result panel
        # are packed *before* it as they appear, which keeps them between the
        # actions and the detail rather than below everything.
        body = self.body = ttk.Frame(self.root, padding=(20, 16, 20, 10))
        body.pack(fill="both", expand=True)
        # A disclosure, not a permanent slab. At rest the log holds one line,
        # and a large empty box is the loudest thing on the window while
        # being the least use: it draws the eye away from the one action
        # there is to take. It opens itself when a job starts, because then
        # there is something to watch - unless the reader has said otherwise,
        # in which case their choice stands.
        self.open_details = False
        self.details_pinned = False
        self.b_details = ttk.Button(body, style="Quiet.TButton",
                                    text="\u25b8  Details",
                                    command=self._toggle_details)
        self.b_details.pack(anchor="w", pady=(0, 5))
        wrap = self.details = ttk.Frame(body)
        scroll = ttk.Scrollbar(wrap, orient="vertical")
        self.log = tk.Text(wrap, wrap="word", height=12, relief="flat",
                           background="#fafafb", borderwidth=0,
                           padx=10, pady=8, font=("Consolas", 9),
                           yscrollcommand=scroll.set)
        scroll.configure(command=self.log.yview)
        scroll.pack(side="right", fill="y")
        self.log.pack(side="left", fill="both", expand=True)
        self.log.configure(state="disabled")

        foot = ttk.Frame(self.root, padding=(20, 0, 20, 12))
        foot.pack(fill="x")
        self.status = ttk.Label(foot, anchor="w", foreground="#666",
                                text="Ready.")
        self.status.pack(side="left")
        # One-time setup, kept out of the way of the per-drawing actions
        # instead of sitting among them.
        #
        # Offered from inside the window rather than shipped as a .vbs beside
        # the executable: a loose script in a download is the kind of thing
        # antivirus quarantines, and a button nobody has to trust is simpler.
        self.b_link = ttk.Button(foot, text="Add desktop shortcut",
                                 style="Quiet.TButton",
                                 command=self.make_shortcut)
        self.b_link.pack(side="right")

        self.server = None
        self.root.after(120, self._drain)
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
                if payload:
                    # Hide the previous answer the moment a new job starts.
                    # Leaving it there invites a reader to press "Open the
                    # viewer" and be shown the drawing before this one.
                    self.result.pack_forget()
                    self.busy.pack(fill="x", before=self.body)
                    self.progress.start(12)
                    self._show_details()
                else:
                    self.progress.stop()
                    self.busy.pack_forget()
            elif kind == "serving":
                if payload:
                    self.b_stop.pack(side="right")
                else:
                    self.b_stop.pack_forget()
            elif kind == "result":
                headline, url, folder = payload
                self._url, self._folder = url, folder
                self.r_text.configure(text=headline)
                self.b_view.configure(
                    state="normal" if url else "disabled")
                self.b_folder.configure(
                    state="normal" if folder else "disabled")
                self.result.pack(fill="x", before=self.body)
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

    # -- showing and hiding the detail -------------------------------------
    def _toggle_details(self, pin: bool = True) -> None:
        """Open or close the log.

        ``pin`` records that the reader asked for this, so a later job does
        not quietly overrule them.
        """
        self.open_details = not self.open_details
        if pin:
            self.details_pinned = True
        if self.open_details:
            self.details.pack(fill="both", expand=True)
            self.b_details.configure(text="\u25be  Details")
            self.root.geometry("880x620")
        else:
            self.details.pack_forget()
            self.b_details.configure(text="\u25b8  Details")
            self.root.geometry("880x248")

    def _show_details(self) -> None:
        """Open the log for a job that is about to produce output."""
        if not self.open_details and not self.details_pinned:
            self._toggle_details(pin=False)

    # -- getting back to what was just made --------------------------------
    def _open_view(self) -> None:
        """Reopen the review page.

        The page is already opened once, automatically, when a drawing
        finishes. This is for the ordinary case of having closed the tab:
        without it the only route back is to find a URL in the log and retype
        it, which is a reader doing the window's job.
        """
        if self._url:
            webbrowser.open(self._url)

    def _open_folder(self) -> None:
        """Show the written files in Explorer.

        "Written to <path>" is a fact the reader then has to act on by hand.
        The files are the deliverable, so getting to them is a button.
        """
        import os
        import subprocess

        if not self._folder:
            return
        target = str(self._folder)
        try:
            os.startfile(target)                      # noqa: S606 - Windows
        except AttributeError:                        # not Windows
            subprocess.Popen(["xdg-open", target])    # noqa: S603,S607
        except OSError as exc:
            self.say(f"Could not open {target}: {exc}")

    # -- the two things it does ------------------------------------------
    def pick_pdf(self) -> None:
        from tkinter import filedialog

        path = filedialog.askopenfilename(
            title="Choose a shop drawing",
            filetypes=[("Drawings", "*.pdf *.dxf *.dwg *.png *.jpg *.jpeg *.tif *.tiff"),
                       ("PDF drawings", "*.pdf"),
                       ("CAD drawings", "*.dxf *.dwg"),
                       ("Scanned or exported images", "*.png *.jpg *.jpeg *.tif *.tiff"),
                       ("All files", "*.*")])
        if not path:
            return
        chosen = Path(path)
        if chosen.suffix.lower() in (".png", ".jpg", ".jpeg", ".tif", ".tiff"):
            # Accepted in the dialog because a scan is what people have. The
            # reading of one is written (src/raster_glyphs.py groups ink that
            # renders identically and has a reviewer name each group once)
            # but it is not wired into the pipeline and its dependency is not
            # installed, so saying so beats a file that vanishes.
            self.say("")
            for line in _wrap(
                    f"{chosen.name} is an image. A scan has no text layer, so "
                    f"every dimension has to come from ink - that reader is "
                    f"written but not yet connected, and it needs opencv, "
                    f"which this build does not carry. Resolution decides "
                    f"whether it is possible at all: these sheets plot at "
                    f"about 1.7 pixels per millimetre, and below roughly 150 "
                    f"dpi a dimension cannot be recovered at any effort. If "
                    f"you have the PDF the image was made from, open that."):
                self.say(line)
            self.q.put(("status", "Images are not read yet."))
            return
        if chosen.suffix.lower() in (".dxf", ".dwg"):
            # Offered in the dialog on purpose: a detailer has these to hand
            # and will try them, and a file type that is silently ignored is
            # worse than one that explains itself.
            self.say("")
            for line in _wrap(
                    f"{chosen.name} is a {chosen.suffix.lstrip('.').upper()} "
                    f"file. This reads PDF drawings today - the CAD formats "
                    f"are not wired up yet. DXF is the nearer of the two: it "
                    f"carries real coordinates, layers and arcs, so most of "
                    f"what the PDF reader has to infer would simply be read. "
                    f"DWG is a closed binary and needs converting to DXF "
                    f"first. Export or plot the sheet to PDF and open that."):
                self.say(line)
            self.q.put(("status", "DXF and DWG are not read yet."))
            return
        self.run_in_background(self.convert, chosen)

    def pick_ifc(self) -> None:
        from tkinter import filedialog

        path = filedialog.askopenfilename(
            title="Choose a model",
            filetypes=[("IFC models", "*.ifc"), ("All files", "*.*")])
        if path:
            self.run_in_background(self.serve, Path(path))

    def convert(self, pdf: Path) -> None:
        """Read a drawing with whichever reader suits it, then show it.

        This ran the Tekla pipeline on everything. A Polish SC34 sheet came
        back with no parts, the list was empty, and nothing said why - so the
        one thing the application is for appeared to do nothing at all.
        """
        from src.feature_evidence import write as write_evidence
        from src.ifc_fmv_writer import FmvWriter
        from src.read_drawing import read

        self.q.put(("status", f"Reading {pdf.name} …"))
        self.say("")
        self.say(f"Reading {pdf.name}")
        reading = read(pdf)
        self.say(f"   read by the {reading.reader} reader "
                 f"(tried: {', '.join(reading.tried)})")

        if reading.empty:
            # An empty list is not an answer. Say what happened, and do not
            # open a page that looks like the drawing had nothing on it.
            self.say("")
            for line in _wrap(reading.why_empty):
                self.say(line)
            for name, err in (reading.diag.get("errors") or {}).items():
                self.say(f"   {name}: {err}")
            self.q.put(("status", "Nothing could be read - see the log."))
            return

        self.say(f"   {reading.parts} part(s)")
        out = pdf.parent / f"{pdf.stem}_model"
        out.mkdir(parents=True, exist_ok=True)
        writer = FmvWriter(reading.project, author=self.brand.product)
        ifc = out / f"{pdf.stem}.ifc"
        writer.build()
        writer.write(ifc)
        side = write_evidence(reading.project, ifc)

        # What the parts actually came out as. "Written to <folder>" tells a
        # reviewer nothing about what they have got or what it is for.
        self.say("")
        self.say(f"Written to {out}")
        for path, what in ((ifc, "the model - open this in any IFC viewer"),
                           (side, "every feature, with the ink it was read "
                                  "from")):
            if path and Path(path).is_file():
                kb = Path(path).stat().st_size / 1024
                self.say(f"   {Path(path).name}")
                self.say(f"      {kb:,.0f} KB - {what}")

        self.say("")
        self.say("Parts read:")
        for sheet in reading.project.sheets:
            for asm in sheet.assemblies:
                for part in asm.parts:
                    f = part.features
                    bits = [f"{len(f.holes)} holes"] if f.holes else []
                    if f.corner_cuts:
                        bits.append(f"{len(f.corner_cuts)} clipped corners")
                    if f.notch_features:
                        bits.append(f"{len(f.notch_features)} notches")
                    if f.end_cuts:
                        bits.append(f"{len(f.end_cuts)} raked ends")
                    prof = part.profile.designation if part.profile else "?"
                    if part.profile and not part.profile.resolved:
                        bits.append("section not catalogued")
                    qty = part.quantity_per_assembly or 1
                    length = (f"{part.manufacturing_length_mm:g} mm"
                              if part.manufacturing_length_mm else "length not read")
                    self.say(f"   {part.part_mark:<14} {prof:<16} x{qty:<3} "
                             f"{length:<16} {', '.join(bits) or 'no features read'}")

        # Said once, plainly. A part written without a solid looks like a
        # fault in an IFC viewer, and it is not one: the section was read,
        # named and measured, and only its cross-section is missing.
        unknown = sorted({p.profile.designation for s_ in reading.project.sheets
                          for a in s_.assemblies for p in a.parts
                          if p.profile and not p.profile.resolved
                          and p.profile.designation})
        if unknown:
            self.say("")
            for line in _wrap(
                    f"No solid was built for "
                    f"{', '.join(unknown)}: the section is named on the sheet "
                    f"and its length is read, but its cross-section is not in "
                    f"the profile catalogue, so the depth, width, web and "
                    f"flange thicknesses are unknown. The catalogue holds "
                    f"IPE, HEA, HEB and the AISC shapes; the British UB, UC, "
                    f"PFC, RSA, SHS and CHS tables are not loaded yet. The "
                    f"part, its mark, grade, length and quantity are all in "
                    f"the model."):
                self.say(line)

        self.say("")
        self.say("DSTV/NC1 is not written here: it cuts steel, so it is only "
                 "produced for parts that pass the release gate. Run "
                 "tools/nc1.py to see the gate's verdict on each part.")
        self.serve(ifc)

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
        self.server, port = _serve(page)
        url = f"http://127.0.0.1:{port}/"
        if port != PORT:
            self.say(f"   port {PORT} was already in use, so this is on "
                     f"{port} instead")
        self.q.put(("serving", True))
        self.q.put(("status", f"Showing {ifc.name} at {url}"))
        self.say(f"Open in your browser: {url}")
        # The headline is what was read, not where it was put. A reader
        # wants to know whether the drawing came out whole before they want
        # to know which folder it is in.
        parts = len(sheet.parts)
        self.q.put(("result", (
            f"{parts} part{'' if parts == 1 else 's'} read "
            f"from {sheet.sheet_id}",
            url, ifc.parent,
        )))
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
        link = desktop / f"{self.brand.product}.lnk"
        try:
            import win32com.client  # type: ignore

            shell = win32com.client.Dispatch("WScript.Shell")
            sc = shell.CreateShortCut(str(link))
            sc.Targetpath = str(target)
            sc.WorkingDirectory = str(target.parent)
            sc.Description = self.brand.product
            sc.save()
        except Exception:
            # No pywin32 in the bundle, so fall back to a .url, which Windows
            # opens the same way and needs nothing extra.
            link = desktop / f"{self.brand.product}.url"
            link.write_text(
                "[InternetShortcut]\n"
                f"URL=file:///{str(target).replace(chr(92), '/')}\n"
                f"IconFile={target}\nIconIndex=0\n", encoding="utf-8")
        self.say(f"Shortcut created: {link}")
        self.q.put(("status", "Shortcut created on the desktop."))

    def stop_server(self) -> None:
        if self.server is not None:
            # Both, and in this order. shutdown() only stops the serving
            # loop: the listening socket stays bound. Without the close the
            # next drawing bound a second socket to the same port, the old
            # one went on answering, and the browser was shown the previous
            # drawing - the new one was read correctly and never displayed.
            try:
                self.server.shutdown()
            except Exception:
                pass
            try:
                self.server.server_close()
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


def _wrap(text: str, width: int = 74):
    """Break a sentence over lines, so the log reads rather than scrolls."""
    words, line, out = text.split(), "", []
    for w in words:
        if line and len(line) + 1 + len(w) > width:
            out.append(line)
            line = w
        else:
            line = f"{line} {w}".strip()
    if line:
        out.append(line)
    return out


def _serve(page_html: str, port: int = PORT):
    """Serve one page on the loopback interface, in a thread.

    Loopback only, deliberately: this holds a customer's drawing and has no
    business being reachable from the rest of the network.

    Returns the server and the port it actually got, which is not always the
    one asked for.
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

    class Server(socketserver.TCPServer):
        # Deliberately NOT allow_reuse_address, and deliberately not set on
        # socketserver.TCPServer itself, which changed the class for every
        # server in the process. On Windows that flag lets a socket bind a
        # port another socket is already listening on: the bind succeeds,
        # the older server keeps answering, and the page just built is never
        # served. A refusal can be handled; a silent wrong page cannot.
        allow_reuse_address = False
        daemon_threads = True

    # A second instance of the application, or a viewer left running from
    # earlier, legitimately holds the usual port. Taking the next free one
    # and saying so beats failing, and beats hijacking it.
    last, first = None, port
    for port in range(first, first + 20):
        try:
            srv = Server(("127.0.0.1", port), Handler)
        except OSError as exc:
            last = exc
            continue
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        return srv, port
    raise OSError(f"no free port between {first} and {first + 19}: {last}")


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

        steps.append("import what the application reaches for")
        # Every module the two buttons touch. A bundle can start, pass a
        # geometry check and then fail the moment somebody opens a drawing,
        # because the module that picks the reader was never collected - the
        # import is inside a function and a static scan does not see it.
        import importlib

        wanted = ("src.read_drawing", "src.materials", "src.cli",
                  "src.pipeline", "src.eltel_sheet", "src.feature_evidence",
                  "src.ifc_fmv_writer", "src.review_answers",
                  "src.part_detail", "src.stated_list",
                  "src.member_bevels", "src.member_holes",
                  "src.member_outline", "src.dstv_faces",
                  "editor.model_load", "editor.viewer", "editor.faces",
                  "editor.brand")
        for name in wanted:
            importlib.import_module(name)
        # Counted, not asserted. This printed a hard-coded 12 whatever it
        # had actually imported, so adding a module to the list left the
        # report saying 12 and the number meant nothing.
        out(f"   {len(wanted)} application modules import")

        steps.append("read a drawing the selftest draws itself")
        # No customer drawing travels with this bundle, so the readers were
        # never exercised in a frozen build - only imported. A module that
        # imports and then fails on its first page is exactly the failure a
        # selftest exists to catch, so one page is drawn here, in memory,
        # carrying the cutting list a Tekla sheet prints, and read back.
        import pymupdf

        from src.stated_list import read as read_stated

        doc = pymupdf.open()
        page = doc.new_page(width=842, height=595)
        page.insert_text((60, 300), "SELFTEST", fontsize=7)
        page.insert_text((140, 300), "UB178*102*19", fontsize=7)
        page.insert_text((260, 300), "S355-JR", fontsize=7)
        page.insert_text((340, 300), "1", fontsize=7)
        page.insert_text((390, 300), "5313.6", fontsize=7)
        page.insert_text((450, 300), "3.93", fontsize=7)
        page.insert_text((510, 300), "99.4", fontsize=7)
        for x, word in ((60, "Mark"), (140, "Profile"), (260, "Grade"),
                        (340, "QTY"), (390, "Length"), (450, "Area"),
                        (510, "Weight")):
            page.insert_text((x, 316), word, fontsize=7)
        page.insert_text((60, 360), "STEEL GRADE: S355-JR", fontsize=7)
        page.insert_text((60, 374), "ALL HOLES: 22.0 Dia. UNO", fontsize=7)
        stated = read_stated(pymupdf.open("pdf", doc.tobytes())[0])
        if len(stated.rows) != 1:
            raise RuntimeError(
                f"the cutting-list reader found {len(stated.rows)} parts on a "
                f"page drawn with exactly one")
        row = stated.rows[0]
        if (row.designation != "UB178*102*19" or row.dstv_code != "I"
                or abs((row.length_mm or 0) - 5313.6) > 0.05
                or stated.hole_diameter_mm != 22.0):
            raise RuntimeError(
                f"the cutting list read back wrong: {row.mark} "
                f"{row.designation} {row.grade} {row.length_mm} "
                f"holes {stated.hole_diameter_mm}")
        out(f"   a printed cutting list reads back: {row.designation}, "
            f"{row.grade}, {row.length_mm:g} mm")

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

        steps.append("do the whole job on a drawing, in a worker thread")
        # Everything the button does, from the drawing to the page a
        # reviewer looks at, and on the thread the button does it on.
        #
        # Importing a module is not the same as running it. This bundle
        # imported ifcopenshell, built a box, reported ok - and then failed
        # the moment somebody pressed Convert, because the writer reaches
        # for parts of the library the box never touches and one of them
        # wanted a data file that had not been collected. The selftest has
        # to go all the way through or it is testing the wrong thing.
        import queue
        import threading

        answer: "queue.Queue" = queue.Queue()

        def whole_job():
            try:
                answer.put(("ok", _end_to_end(doc)))
            except Exception as exc:                      # noqa: BLE001
                answer.put(("failed", traceback.format_exc()))

        worker = threading.Thread(target=whole_job, daemon=True)
        worker.start()
        worker.join(180)
        if worker.is_alive():
            raise RuntimeError("the conversion did not finish in 180 seconds")
        how, what = answer.get()
        if how != "ok":
            raise RuntimeError("the conversion failed on the worker thread:\n"
                               + what)
        out(f"   a drawing converts end to end: {what}")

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


def _end_to_end(doc, folder=None, name: str = "selftest", source=None) -> str:
    """Drawing in, model and review page out - the whole of what the app does.

    Given a pymupdf document rather than a path so the selftest can run it on
    the page it drew itself, with no customer drawing in the bundle.

    ``source`` is the file the user handed in, when there is one. The drawing
    is staged in the output folder either way, but the bytes staged must be
    **the user's own**: ``doc.tobytes()`` re-serialises the page, and the model
    then records the hash of that re-serialisation. A SourceHash exists for one
    purpose - so a reviewer can hash the PDF they sent and find it in the model
    - and a hash of a file nobody else has fails that silently, on a model
    whose geometry is perfectly correct. The selftest has no source file: it
    draws its own page, so there ``doc`` is the only thing to hash.
    """
    import tempfile
    from pathlib import Path

    from editor.model_load import load
    from editor.viewer import build as build_page
    from src.feature_evidence import write as write_evidence
    from src.ifc_fmv_writer import FmvWriter
    from src.read_drawing import read

    folder = Path(folder) if folder else Path(tempfile.mkdtemp())
    folder.mkdir(parents=True, exist_ok=True)
    pdf = folder / f"{name}.pdf"
    if source is not None and Path(source).resolve() == pdf.resolve():
        pass                   # it is already the user's file; writing would
    else:                      # truncate the drawing we were asked to read
        pdf.write_bytes(Path(source).read_bytes() if source is not None
                        else doc.tobytes())
    reading = read(pdf)
    if reading.empty:
        raise RuntimeError(f"nothing was read: {reading.why_empty}")
    ifc = folder / f"{name}.ifc"
    writer = FmvWriter(reading.project, author="Part Creator")
    writer.build()
    writer.write(ifc)
    write_evidence(reading.project, ifc)
    if not ifc.is_file() or ifc.stat().st_size < 1000:
        raise RuntimeError("the model was not written")
    page = build_page(load(ifc), None, live=False)
    if "<svg" not in page:
        raise RuntimeError("the review page has no drawing on it")
    return (f"{reading.parts} part(s) by the {reading.reader} reader, "
            f"{ifc.stat().st_size // 1024} kB of IFC, "
            f"{len(page) // 1024} kB of review page")


def convert_one(path: str) -> int:
    """Convert one drawing from the command line, the way the button does.

    Beside the drawing, in a folder named after it, which is where the button
    puts it - so this is the same job and not a rehearsal of it.
    """
    from pathlib import Path

    import pymupdf

    pdf = Path(path)
    try:
        out = pdf.parent / f"{pdf.stem}_model"
        print(_end_to_end(pymupdf.open(pdf), out, pdf.stem, source=pdf))
        print(f"written to {out}")
    except Exception:                                      # noqa: BLE001
        traceback.print_exc()
        return 1
    return 0


def main() -> int:
    # Windows gives a redirected stdout the ANSI codepage, so printing a path
    # with a character cp1252 has no room for raises - and this corpus is
    # Polish. "Słup SC34 PNL - Człon I" converted all twenty of its parts and
    # then died reporting where it had put them, returning 1 for a job that
    # had succeeded. A diagnostic that fails on the drawings it exists to
    # diagnose is worse than none.
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:                                  # noqa: BLE001
            pass                                           # windowed: no console

    args = sys.argv[1:]
    if "--selftest" in args:
        return selftest()
    if "--convert" in args:
        at = args.index("--convert")
        if at + 1 >= len(args):
            print("--convert needs a drawing to convert")
            return 2
        return convert_one(args[at + 1])
    return App().main()


if __name__ == "__main__":
    raise SystemExit(main())
