"""Tkinter GUI. All heavy work runs on a worker thread; the UI thread only draws."""

from __future__ import annotations

import os
import queue
import subprocess
import sys
import threading
import tkinter as tk
import tkinter.font as tkfont
import traceback
from tkinter import filedialog, messagebox, scrolledtext, ttk

import numpy as np
from PIL import ImageTk

from . import __version__, analysis, bit_planes, external, lsb, report, stereogram
from .imaging import fit_for_display, has_alpha, load_image, save_image

# ── Neon theme ───────────────────────────────────────────────────────────────

BG, BG2, SURFACE, SURFACE2 = "#0a0a12", "#10101c", "#151520", "#1a1a2e"
FG, FG_DIM = "#e0e0ff", "#7a7a9a"
NEON_B, NEON_G, NEON_P, NEON_R, NEON_Y = "#00d4ff", "#00ff88", "#b040ff", "#ff3860", "#ffe040"
ENTRY_BG, BTN_BG, BORDER = "#16162a", "#1e1e3a", "#2a2a4a"

FONT = FONT_B = FONT_H = FONT_S = FONT_XS = ("TkFixedFont", 10)  # replaced by init_fonts()

IMAGE_TYPES = [("Images", "*.png *.jpg *.jpeg *.bmp *.tif *.tiff *.gif *.webp"), ("All files", "*.*")]


def init_fonts(root: tk.Misc) -> None:
    """Pick the best installed monospace font (Consolas on Windows, DejaVu on Linux...)."""
    global FONT, FONT_B, FONT_H, FONT_S, FONT_XS
    available = set(tkfont.families(root))
    family = next((f for f in ("Consolas", "DejaVu Sans Mono", "Liberation Mono", "Menlo",
                               "Courier New", "Courier") if f in available), "TkFixedFont")
    FONT = (family, 10)
    FONT_B = (family, 10, "bold")
    FONT_H = (family, 16, "bold")
    FONT_S = (family, 9)
    FONT_XS = (family, 8)


def neo_button(parent, text, command, width=18, color=NEON_B, pady=5):
    return tk.Button(parent, text=text, command=command, font=FONT_B, bg=BG2, fg=color,
                     activebackground=color, activeforeground=BG, relief=tk.FLAT,
                     cursor="hand2", width=width, pady=pady, bd=0,
                     highlightbackground=color, highlightthickness=1)


def neo_label(parent, text, font=None, fg=FG, bg=BG, **kw):
    return tk.Label(parent, text=text, font=font or FONT, fg=fg, bg=bg, **kw)


def neo_entry(parent, width=40, **kw):
    return tk.Entry(parent, font=FONT, bg=ENTRY_BG, fg=FG, insertbackground=NEON_B,
                    relief=tk.FLAT, width=width, highlightbackground=BORDER,
                    highlightthickness=1, **kw)


def neo_combo(parent, variable, values, width=6):
    return ttk.Combobox(parent, textvariable=variable, values=values, width=width,
                        state="readonly", font=FONT)


def neo_radio(parent, text, variable, value, **kw):
    return tk.Radiobutton(parent, text=text, variable=variable, value=value, font=FONT,
                          bg=BG, fg=FG, selectcolor=SURFACE, activebackground=BG,
                          activeforeground=NEON_B, **kw)


class ImagePanel(tk.Frame):
    """Image display with a thin neon border; accepts RGB / RGBA / grayscale arrays."""

    def __init__(self, parent, label="", size=400):
        super().__init__(parent, bg=BG)
        self.size = size
        glow = tk.Frame(self, bg=BORDER, padx=1, pady=1)
        glow.pack(padx=4, pady=(4, 0))
        self.canvas = tk.Canvas(glow, width=size, height=size, bg=SURFACE, highlightthickness=0)
        self.canvas.pack()
        self._ref = None
        self.array = None
        if label:
            tk.Label(self, text=label, font=FONT_XS, fg=FG_DIM, bg=BG).pack(pady=(2, 4))

    def show(self, array):
        self.canvas.delete("all")
        self.array = array
        if array is None:
            self._ref = None
            return
        self._ref = ImageTk.PhotoImage(fit_for_display(array, self.size))
        self.canvas.create_image(self.size // 2, self.size // 2, anchor=tk.CENTER, image=self._ref)

    def clear(self):
        self.show(None)


def _enable_dpi_awareness() -> None:
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            try:
                ctypes.windll.user32.SetProcessDPIAware()
            except Exception:
                pass


def open_folder(path) -> None:
    if sys.platform == "win32":
        os.startfile(str(path))  # noqa: S606 - opening a folder the user asked for
    else:
        subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(path)])


# ══════════════════════════════════════════════════════════════════════════════
#  Application
# ══════════════════════════════════════════════════════════════════════════════

class PlaneSightApp:
    def __init__(self, root: tk.Tk, initial_image: str | None = None):
        self.root = root
        init_fonts(root)
        root.title(f"PlaneSight {__version__}")
        root.configure(bg=BG)
        sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
        w, h = min(1320, sw - 60), min(880, sh - 90)
        root.geometry(f"{w}x{h}+{max(0, (sw - w) // 2)}+{max(0, (sh - h) // 3)}")
        root.minsize(960, 640)
        root.report_callback_exception = self._on_tk_exception

        self.image: np.ndarray | None = None
        self.image_path: str | None = None
        self._queue: queue.Queue = queue.Queue()
        self._busy = False

        self._build_header()
        self._build_statusbar()
        self._build_notebook()

        root.bind("<Control-o>", lambda _e: self._open_image())
        root.bind("<Left>", lambda _e: self._bp_key(-1))
        root.bind("<Right>", lambda _e: self._bp_key(1))
        root.after(40, self._poll)
        if initial_image:
            root.after(150, lambda: self._load_path(initial_image))

    # ── background work ──────────────────────────────────────────────────────

    def _bg(self, label, fn, on_done=None) -> bool:
        """Run ``fn`` on a worker thread; ``on_done(result)`` is called on the UI thread."""
        if self._busy:
            self.root.bell()
            self._set_status("Busy - wait for the current task to finish")
            return False
        self._busy = True
        self._set_status(label, busy=True)

        def worker():
            try:
                self._queue.put(("done", on_done, fn(), None, None))
            except BaseException as exc:  # report everything to the user, never die silently
                self._queue.put(("done", on_done, None, exc, traceback.format_exc()))

        threading.Thread(target=worker, daemon=True).start()
        return True

    def _emit(self, text, tag=None):
        """Thread-safe write to the analysis console."""
        self._queue.put(("out", text, tag))

    def _poll(self):
        try:
            while True:
                kind, *rest = self._queue.get_nowait()
                if kind == "out":
                    self._out(rest[0], rest[1])
                else:
                    self._finish(*rest)
        except queue.Empty:
            pass
        self.root.after(40, self._poll)

    def _finish(self, on_done, result, exc, tb):
        self._busy = False
        self._set_status("Ready")
        if exc is not None:
            if isinstance(exc, (ValueError, OSError)):
                messagebox.showerror("Error", str(exc))
            else:
                self._out(f"\n!! Unexpected error: {exc}\n{tb}\n", "error")
                messagebox.showerror("Unexpected error", f"{exc}\n\nDetails are in the Analyze console.")
            return
        if on_done:
            on_done(result)

    def _on_tk_exception(self, exc_type, exc, tb):
        text = "".join(traceback.format_exception(exc_type, exc, tb))
        self._out(f"\n!! Internal error:\n{text}\n", "error")
        messagebox.showerror("Internal error", f"{exc}\n\nDetails are in the Analyze console.")

    def _set_status(self, text, busy=False):
        self._status.config(text=text)
        if busy:
            self._progress.pack(side=tk.RIGHT, padx=10)
            self._progress.start(12)
        else:
            self._progress.stop()
            self._progress.pack_forget()

    # ── header / status bar / notebook ───────────────────────────────────────

    def _build_header(self):
        hdr = tk.Frame(self.root, bg=BG)
        hdr.pack(fill=tk.X, padx=14, pady=(10, 0))
        title = tk.Frame(hdr, bg=BG)
        title.pack(side=tk.LEFT)
        tk.Label(title, text=">>", font=(FONT_H[0], 18, "bold"), fg=NEON_G, bg=BG).pack(side=tk.LEFT)
        tk.Label(title, text=" PlaneSight", font=(FONT_H[0], 20, "bold"), fg=NEON_B, bg=BG).pack(side=tk.LEFT)
        tk.Label(title, text=" _", font=(FONT_H[0], 20, "bold"), fg=NEON_P, bg=BG).pack(side=tk.LEFT)
        neo_button(hdr, "[ OPEN IMAGE ]", self._open_image, width=16, color=NEON_G).pack(side=tk.RIGHT, padx=6)
        self.path_label = tk.Label(hdr, text="no file loaded  (Ctrl+O)", font=FONT_S, fg=FG_DIM, bg=BG)
        self.path_label.pack(side=tk.RIGHT, padx=10)
        tk.Frame(self.root, bg=BORDER, height=1).pack(fill=tk.X, padx=14, pady=(8, 0))

    def _build_statusbar(self):
        bar = tk.Frame(self.root, bg=SURFACE2)
        bar.pack(side=tk.BOTTOM, fill=tk.X)
        self._status = tk.Label(bar, text="Ready", font=FONT_XS, fg=FG_DIM, bg=SURFACE2, anchor="w")
        self._status.pack(side=tk.LEFT, padx=10, pady=2)
        style = ttk.Style()
        style.configure("Neon.Horizontal.TProgressbar", troughcolor=SURFACE2, background=NEON_B,
                        bordercolor=SURFACE2, lightcolor=NEON_B, darkcolor=NEON_B)
        self._progress = ttk.Progressbar(bar, mode="indeterminate", length=140,
                                         style="Neon.Horizontal.TProgressbar")

    def _build_notebook(self):
        style = ttk.Style()
        style.theme_use("default")
        style.configure("TNotebook", background=BG, borderwidth=0)
        style.configure("TNotebook.Tab", background=SURFACE2, foreground=FG_DIM,
                        font=FONT_B, padding=[16, 7])
        style.map("TNotebook.Tab", background=[("selected", BG2)], foreground=[("selected", NEON_B)])
        style.configure("TCombobox", fieldbackground=ENTRY_BG, background=BTN_BG, foreground=FG,
                        arrowcolor=NEON_B, bordercolor=BORDER)
        style.map("TCombobox", fieldbackground=[("readonly", ENTRY_BG)],
                  foreground=[("readonly", FG)], selectbackground=[("readonly", ENTRY_BG)],
                  selectforeground=[("readonly", FG)])
        style.configure("Neon.Horizontal.TProgressbar", troughcolor=SURFACE2, background=NEON_B)
        self.root.option_add("*TCombobox*Listbox.background", ENTRY_BG)
        self.root.option_add("*TCombobox*Listbox.foreground", FG)
        self.root.option_add("*TCombobox*Listbox.selectBackground", NEON_B)
        self.root.option_add("*TCombobox*Listbox.selectForeground", BG)

        self.nb = ttk.Notebook(self.root)
        self.nb.pack(fill=tk.BOTH, expand=True, padx=14, pady=8)
        self._tab_analyze, self._tab_bitplane, self._tab_encode, self._tab_decode, self._tab_stereo = (
            tk.Frame(self.nb, bg=BG) for _ in range(5))
        for tab, name in ((self._tab_analyze, "ANALYZE"), (self._tab_bitplane, "BIT PLANES"),
                          (self._tab_encode, "ENCODE"), (self._tab_decode, "DECODE"),
                          (self._tab_stereo, "STEREOGRAM")):
            self.nb.add(tab, text=f"  {name}  ")
        self._build_analyze_tab()
        self._build_bitplane_tab()
        self._build_encode_tab()
        self._build_decode_tab()
        self._build_stereo_tab()

    # ── loading ──────────────────────────────────────────────────────────────

    def _open_image(self):
        path = filedialog.askopenfilename(title="Select image", filetypes=IMAGE_TYPES)
        if path:
            self._load_path(path)

    def _load_path(self, path: str):
        try:
            image = load_image(path)
        except Exception as exc:
            messagebox.showerror("Error", f"Could not load the image:\n{exc}")
            return False
        self.image, self.image_path = image, path
        h, w = image.shape[:2]
        self.path_label.config(
            text=f"{os.path.basename(path)}  {w}x{h}{'  +alpha' if has_alpha(image) else ''}", fg=NEON_G)

        for panel in (self._analyze_img_panel, self._bp_orig_panel, self._enc_orig_panel,
                      self._dec_panel, self._stereo_in_panel):
            panel.show(image)
        for panel in (self._enc_stego_panel, self._stereo_out_panel):
            panel.clear()
        self._enc_stego_img = None
        self._dec_raw = None
        self._stereo_result = None
        self._bp_planes = bit_planes.get_all_plane_labels(has_alpha(image))
        self._bp_combo.config(values=[p[0] for p in self._bp_planes])
        self._bp_idx = min(7, len(self._bp_planes) - 1)  # Red bit 0, the usual suspect
        self._bp_show_current()
        self._update_capacity()
        self._set_status(f"Loaded {os.path.basename(path)}")
        return True

    def _check_image(self) -> bool:
        if self.image is None or self.image_path is None:
            messagebox.showwarning("PlaneSight", "Load an image first (Ctrl+O).")
            return False
        return True

    def _read_lsb_settings(self, bits_var, channels_var):
        n = lsb.check_bits(bits_var.get())
        channels = channels_var.get().strip().upper() or "RGB"
        lsb.parse_channels(channels, self.image.shape[2])
        return n, channels

    # ══════════════════════════════════════════════════════════════════════════
    #  ANALYZE
    # ══════════════════════════════════════════════════════════════════════════

    def _build_analyze_tab(self):
        f = self._tab_analyze
        left = tk.Frame(f, bg=BG)
        left.pack(side=tk.LEFT, fill=tk.Y, padx=8, pady=8)
        self._analyze_img_panel = ImagePanel(left, "Loaded image", size=200)
        self._analyze_img_panel.pack()

        pf = tk.LabelFrame(left, text=" PASSPHRASE ", font=FONT_B, fg=NEON_P, bg=BG, bd=1,
                           highlightbackground=BORDER)
        pf.pack(fill=tk.X, pady=(10, 4), padx=4)
        neo_label(pf, "For steghide:", font=FONT_XS, fg=FG_DIM).pack(anchor=tk.W, padx=6, pady=(4, 0))
        self._passphrase = neo_entry(pf, width=28)
        self._passphrase.pack(fill=tk.X, padx=6, pady=2)
        neo_label(pf, "Wordlist (stegseek):", font=FONT_XS, fg=FG_DIM).pack(anchor=tk.W, padx=6, pady=(6, 0))
        row = tk.Frame(pf, bg=BG)
        row.pack(fill=tk.X, padx=6, pady=2)
        self._wordlist_path = neo_entry(row, width=20)
        self._wordlist_path.pack(side=tk.LEFT, fill=tk.X, expand=True)
        rockyou = external.find_rockyou()
        if rockyou:
            self._wordlist_path.insert(0, rockyou)
        tk.Button(row, text="...", font=FONT_XS, bg=BTN_BG, fg=FG_DIM, relief=tk.FLAT, width=3,
                  cursor="hand2", command=self._browse_wordlist).pack(side=tk.LEFT, padx=2)
        tk.Frame(pf, bg=BG, height=6).pack()

        bf = tk.Frame(left, bg=BG)
        bf.pack(fill=tk.X, pady=4, padx=4)
        neo_button(bf, "FULL ANALYSIS", self._run_analysis, width=22, color=NEON_B).pack(pady=3, fill=tk.X)
        tk.Frame(bf, bg=BORDER, height=1).pack(fill=tk.X, pady=6)
        neo_label(bf, "External tools (optional):", font=FONT_XS, fg=FG_DIM).pack(anchor=tk.W)
        grid = tk.Frame(bf, bg=BG)
        grid.pack(fill=tk.X, pady=2)
        buttons = [
            ("binwalk", lambda: self._run_tool("BINWALK SCAN", external.run_binwalk), NEON_Y),
            ("binwalk -e", lambda: self._run_tool(
                "BINWALK EXTRACT", lambda p: external.run_binwalk(p, extract=True)), NEON_Y),
            ("steghide", self._on_steghide, NEON_P),
            ("steghide info", self._on_steghide_info, NEON_P),
            ("stegseek", self._on_stegseek, NEON_R),
            ("exiftool", lambda: self._run_tool("EXIFTOOL", external.run_exiftool), NEON_B),
            ("zsteg", lambda: self._run_tool("ZSTEG", external.run_zsteg), NEON_B),
            ("carve trailing", self._on_carve, NEON_G),
            ("tool status", self._show_tool_status, FG_DIM),
            ("open output", lambda: open_folder(external.output_dir()), FG_DIM),
        ]
        for i, (text, cmd, color) in enumerate(buttons):
            neo_button(grid, text, cmd, width=13, color=color, pady=2).grid(
                row=i // 2, column=i % 2, padx=2, pady=1)

        right = tk.Frame(f, bg=BG)
        right.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=8, pady=8)
        head = tk.Frame(right, bg=SURFACE2)
        head.pack(fill=tk.X)
        tk.Label(head, text="  OUTPUT", font=FONT_B, fg=NEON_G, bg=SURFACE2).pack(side=tk.LEFT, padx=4, pady=3)
        for text, cmd in (("CLEAR", lambda: self._analyze_text.delete("1.0", tk.END)),
                          ("SAVE REPORT", self._save_report)):
            tk.Button(head, text=text, font=FONT_XS, bg=SURFACE2, fg=FG_DIM, relief=tk.FLAT,
                      cursor="hand2", command=cmd).pack(side=tk.RIGHT, padx=6)
        self._analyze_text = scrolledtext.ScrolledText(
            right, font=FONT_S, bg=SURFACE, fg=FG, insertbackground=NEON_B, relief=tk.FLAT,
            wrap=tk.WORD, highlightbackground=BORDER, highlightthickness=1)
        self._analyze_text.pack(fill=tk.BOTH, expand=True)
        for tag, color in (("success", NEON_G), ("warn", NEON_Y), ("error", NEON_R), ("dim", FG_DIM)):
            self._analyze_text.tag_configure(tag, foreground=color)
        self._analyze_text.tag_configure("header", foreground=NEON_B, font=FONT_B)
        self._out_welcome()

    def _out(self, text, tag=None):
        if tag:
            self._analyze_text.insert(tk.END, text, tag)
        else:
            self._analyze_text.insert(tk.END, text)
        self._analyze_text.see(tk.END)

    def _out_welcome(self):
        self._out(">> PlaneSight analysis console\n\n", "header")
        self._out("Load an image (Ctrl+O), then:\n", "dim")
        self._out("  [FULL ANALYSIS]  ", "success")
        self._out("EXIF, appended data, strings, signatures, statistics, zsteg-style LSB scan\n")
        self._out("  [carve trailing] ", "success")
        self._out("save any bytes hidden after the end of the image\n")
        self._out("  [binwalk/steghide/stegseek/zsteg/exiftool] ", "warn")
        self._out("optional external tools (see [tool status])\n\n")
        self._out("Extracted files are written to " + str(external.output_dir()) + "\n", "dim")

    def _browse_wordlist(self):
        path = filedialog.askopenfilename(title="Select wordlist",
                                          filetypes=[("Text files", "*.txt"), ("All files", "*.*")])
        if path:
            self._wordlist_path.delete(0, tk.END)
            self._wordlist_path.insert(0, path)

    def _save_report(self):
        text = self._analyze_text.get("1.0", tk.END).strip()
        if not text:
            messagebox.showinfo("PlaneSight", "The console is empty.")
            return
        initial = report.default_report_name(self.image_path) if self.image_path else "report.txt"
        path = filedialog.asksaveasfilename(title="Save report", initialfile=initial,
                                            defaultextension=".txt", filetypes=[("Text", "*.txt")])
        if path:
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(text + "\n")
            self._set_status(f"Report saved to {path}")

    def _run_analysis(self):
        if not self._check_image():
            return
        path, image, passphrase = self.image_path, self.image, self._passphrase.get()
        self._analyze_text.delete("1.0", tk.END)
        self._bg("Running full analysis...",
                 lambda: report.run_report(path, self._emit, passphrase=passphrase, image=image))

    def _run_tool(self, title, runner):
        if not self._check_image():
            return
        path = self.image_path

        def task():
            report.section(self._emit, title)
            ok, text = runner(path)
            self._emit(text + "\n", "success" if ok else ("warn" if "Not installed" in text else "error"))

        self._bg(f"{title}...", task)

    def _on_steghide(self):
        passphrase = self._passphrase.get()
        self._run_tool("STEGHIDE EXTRACT",
                       lambda p: external.run_steghide_extract(p, passphrase=passphrase))

    def _on_steghide_info(self):
        passphrase = self._passphrase.get()
        self._run_tool("STEGHIDE INFO", lambda p: external.run_steghide_info(p, passphrase=passphrase))

    def _on_stegseek(self):
        wordlist = self._wordlist_path.get().strip() or None
        self._run_tool("STEGSEEK (brute force)", lambda p: external.run_stegseek(p, wordlist))

    def _on_carve(self):
        if not self._check_image():
            return
        path = self.image_path

        def task():
            report.section(self._emit, "CARVE APPENDED DATA")
            with open(path, "rb") as fh:
                tail = analysis.carve_trailing(fh.read())
            if not tail:
                self._emit("No data appended after the end of the image.\n", "dim")
                return
            out = external.output_dir() / (os.path.splitext(os.path.basename(path))[0] + "_trailing.bin")
            out.write_bytes(tail)
            kind = lsb.detect_magic(tail) or "unknown data"
            self._emit(f"Saved {len(tail):,} bytes ({kind}) to {out}\n", "success")
            self._emit(f"  preview: {lsb.printable_preview(tail, 100)}\n", "dim")

        self._bg("Carving appended data...", task)

    def _show_tool_status(self):
        def task():
            report.section(self._emit, "TOOL STATUS")
            self._emit(external.tool_status_report() + "\n")

        self._bg("Checking tools...", task)

    # ══════════════════════════════════════════════════════════════════════════
    #  BIT PLANES
    # ══════════════════════════════════════════════════════════════════════════

    def _build_bitplane_tab(self):
        f = self._tab_bitplane
        left = tk.Frame(f, bg=BG)
        left.pack(side=tk.LEFT, fill=tk.Y, padx=8, pady=8)
        self._bp_orig_panel = ImagePanel(left, "Original", size=300)
        self._bp_orig_panel.pack()
        ff = tk.LabelFrame(left, text=" COLOUR FILTERS ", font=FONT_B, fg=NEON_P, bg=BG, bd=1,
                           highlightbackground=BORDER)
        ff.pack(pady=6, fill=tk.X)
        for i, mode in enumerate(bit_planes.FILTER_MODES):
            c = NEON_R if "red" in mode else NEON_G if "green" in mode else NEON_B if "blue" in mode else FG
            tk.Button(ff, text=mode.replace("_", " ").upper(), font=FONT_XS, bg=SURFACE, fg=c,
                      relief=tk.FLAT, width=10, cursor="hand2", activebackground=c,
                      activeforeground=BG, command=lambda m=mode: self._apply_filter(m)
                      ).grid(row=i // 3, column=i % 3, padx=2, pady=2)

        right = tk.Frame(f, bg=BG)
        right.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=8, pady=8)
        self._bp_result_panel = ImagePanel(right, "", size=450)
        self._bp_result_panel.pack()
        nav = tk.Frame(right, bg=BG)
        nav.pack(pady=6)
        neo_button(nav, "<< PREV", lambda: self._bp_step(-1), width=10, color=NEON_P).pack(side=tk.LEFT, padx=4)
        self._bp_label = tk.Label(nav, text="(load an image)", font=FONT_B, fg=NEON_B, bg=BG, width=24)
        self._bp_label.pack(side=tk.LEFT, padx=8)
        neo_button(nav, "NEXT >>", lambda: self._bp_step(1), width=10, color=NEON_P).pack(side=tk.LEFT, padx=4)
        row = tk.Frame(right, bg=BG)
        row.pack(pady=2)
        neo_label(row, "Jump to:", fg=FG_DIM).pack(side=tk.LEFT)
        self._bp_combo = ttk.Combobox(row, values=[], width=14, state="readonly", font=FONT)
        self._bp_combo.pack(side=tk.LEFT, padx=6)
        self._bp_combo.bind("<<ComboboxSelected>>", self._bp_jump)
        neo_button(row, "SAVE VIEW", self._bp_save, width=12, color=NEON_B).pack(side=tk.LEFT, padx=8)
        neo_label(right, "Tip: use the Left / Right arrow keys to flip through the planes",
                  font=FONT_XS, fg=FG_DIM).pack(pady=2)
        self._bp_planes = bit_planes.get_all_plane_labels()
        self._bp_idx = 0

    def _apply_filter(self, mode):
        if self.image is None:
            return
        self._bp_result_panel.show(bit_planes.apply_color_filter(self.image, mode))
        self._bp_label.config(text=f"Filter: {mode.upper()}")

    def _bp_show_current(self):
        if self.image is None:
            return
        label, channel, bit = self._bp_planes[self._bp_idx]
        self._bp_result_panel.show(bit_planes.get_bit_plane(self.image, channel, bit))
        self._bp_label.config(text=label)
        self._bp_combo.set(label)

    def _bp_step(self, delta):
        if self.image is None:
            return
        self._bp_idx = (self._bp_idx + delta) % len(self._bp_planes)
        self._bp_show_current()

    def _bp_key(self, delta):
        focus = self.root.focus_get()
        if isinstance(focus, (tk.Entry, tk.Text, tk.Spinbox, ttk.Combobox)):
            return
        if self.nb.select() == str(self._tab_bitplane):
            self._bp_step(delta)

    def _bp_jump(self, _event=None):
        labels = [p[0] for p in self._bp_planes]
        choice = self._bp_combo.get()
        if choice in labels:
            self._bp_idx = labels.index(choice)
            self._bp_show_current()

    def _bp_save(self):
        array = self._bp_result_panel.array
        if array is None:
            messagebox.showwarning("PlaneSight", "Nothing to save yet.")
            return
        path = filedialog.asksaveasfilename(title="Save view", defaultextension=".png",
                                            filetypes=[("PNG", "*.png"), ("BMP", "*.bmp")])
        if path:
            self._save(path, array)

    def _save(self, path, array, lossless_only=True):
        try:
            save_image(path, array, lossless_only=lossless_only)
        except (ValueError, OSError) as exc:
            messagebox.showerror("Save failed", str(exc))
            return False
        self._set_status(f"Saved {path}")
        return True

    # ══════════════════════════════════════════════════════════════════════════
    #  ENCODE
    # ══════════════════════════════════════════════════════════════════════════

    def _build_encode_tab(self):
        f = self._tab_encode
        top = tk.Frame(f, bg=BG)
        top.pack(fill=tk.X, padx=12, pady=8)
        opt = tk.Frame(top, bg=BG)
        opt.pack(fill=tk.X, pady=4)
        self._enc_bits = tk.StringVar(value="1")
        self._enc_channels = tk.StringVar(value="RGB")
        neo_label(opt, "Bits/channel:", fg=FG_DIM).pack(side=tk.LEFT)
        tk.Spinbox(opt, from_=1, to=8, textvariable=self._enc_bits, width=3, font=FONT, bg=ENTRY_BG,
                   fg=FG, buttonbackground=BTN_BG, insertbackground=NEON_B).pack(side=tk.LEFT, padx=6)
        neo_label(opt, "Channels:", fg=FG_DIM).pack(side=tk.LEFT, padx=(16, 0))
        neo_entry(opt, width=6, textvariable=self._enc_channels).pack(side=tk.LEFT, padx=6)
        self._enc_capacity = neo_label(opt, "capacity: -", fg=NEON_Y)
        self._enc_capacity.pack(side=tk.LEFT, padx=16)
        for var in (self._enc_bits, self._enc_channels):
            var.trace_add("write", lambda *_: self._update_capacity())

        mode_row = tk.Frame(top, bg=BG)
        mode_row.pack(fill=tk.X, pady=4)
        neo_label(mode_row, "Payload:", fg=FG_DIM).pack(side=tk.LEFT)
        self._enc_payload_mode = tk.StringVar(value="text")
        neo_radio(mode_row, "Text", self._enc_payload_mode, "text").pack(side=tk.LEFT, padx=6)
        neo_radio(mode_row, "File", self._enc_payload_mode, "file").pack(side=tk.LEFT)

        tf = tk.Frame(top, bg=BG)
        tf.pack(fill=tk.X, pady=4)
        neo_label(tf, "Secret text:", fg=NEON_G).pack(side=tk.LEFT)
        self._enc_text = neo_entry(tf, width=60)
        self._enc_text.pack(side=tk.LEFT, padx=8, fill=tk.X, expand=True)
        ffr = tk.Frame(top, bg=BG)
        ffr.pack(fill=tk.X, pady=4)
        neo_label(ffr, "Secret file:", fg=NEON_G).pack(side=tk.LEFT)
        self._enc_file_label = neo_label(ffr, "(none)", fg=FG_DIM)
        self._enc_file_label.pack(side=tk.LEFT, padx=8)
        neo_button(ffr, "...", self._enc_browse_file, width=4, color=FG_DIM).pack(side=tk.LEFT)
        self._enc_file_path = None

        br = tk.Frame(top, bg=BG)
        br.pack(fill=tk.X, pady=6)
        neo_button(br, "ENCODE", self._do_encode, width=14, color=NEON_G).pack(side=tk.LEFT, padx=4)
        neo_button(br, "SAVE STEGO", self._save_stego, width=14, color=NEON_B).pack(side=tk.LEFT, padx=4)
        neo_label(br, "Saved as PNG/BMP only - JPEG would destroy the hidden bits.",
                  font=FONT_XS, fg=FG_DIM).pack(side=tk.LEFT, padx=10)

        imgs = tk.Frame(f, bg=BG)
        imgs.pack(fill=tk.BOTH, expand=True, padx=12)
        self._enc_orig_panel = ImagePanel(imgs, "Original", size=340)
        self._enc_orig_panel.pack(side=tk.LEFT, padx=8)
        self._enc_stego_panel = ImagePanel(imgs, "Stego", size=340)
        self._enc_stego_panel.pack(side=tk.LEFT, padx=8)
        self._enc_stego_img = None

    def _update_capacity(self):
        if self.image is None:
            self._enc_capacity.config(text="capacity: -", fg=NEON_Y)
            return
        try:
            n, channels = self._read_lsb_settings(self._enc_bits, self._enc_channels)
            self._enc_capacity.config(
                text=f"capacity: {lsb.capacity(self.image, n, channels):,} bytes", fg=NEON_Y)
        except ValueError as exc:
            self._enc_capacity.config(text=str(exc), fg=NEON_R)

    def _enc_browse_file(self):
        path = filedialog.askopenfilename(title="Select file to hide")
        if path:
            self._enc_file_path = path
            self._enc_file_label.config(
                text=f"{os.path.basename(path)} ({os.path.getsize(path):,} bytes)", fg=NEON_Y)

    def _do_encode(self):
        if not self._check_image():
            return
        try:
            n, channels = self._read_lsb_settings(self._enc_bits, self._enc_channels)
            if self._enc_payload_mode.get() == "text":
                text = self._enc_text.get()
                if not text:
                    raise ValueError("Enter the secret text first.")
                payload = text.encode("utf-8")
            else:
                if not self._enc_file_path:
                    raise ValueError("Select a file to hide first.")
                with open(self._enc_file_path, "rb") as fh:
                    payload = fh.read()
        except (ValueError, OSError) as exc:
            messagebox.showwarning("PlaneSight", str(exc))
            return
        image = self.image

        def done(stego):
            self._enc_stego_img = stego
            self._enc_stego_panel.show(stego)
            messagebox.showinfo("Encoded", f"Hid {len(payload):,} bytes ({n}-bit LSB, {channels}).\n"
                                           "Press SAVE STEGO to write the image.")

        self._bg("Encoding...", lambda: lsb.encode(image, payload, n, channels), done)

    def _save_stego(self):
        if self._enc_stego_img is None:
            messagebox.showwarning("PlaneSight", "Encode something first.")
            return
        path = filedialog.asksaveasfilename(title="Save stego image", defaultextension=".png",
                                            filetypes=[("PNG", "*.png"), ("BMP", "*.bmp")])
        if path:
            self._save(path, self._enc_stego_img)

    # ══════════════════════════════════════════════════════════════════════════
    #  DECODE
    # ══════════════════════════════════════════════════════════════════════════

    def _build_decode_tab(self):
        f = self._tab_decode
        top = tk.Frame(f, bg=BG)
        top.pack(fill=tk.X, padx=12, pady=8)
        self._dec_mode = tk.StringVar(value="header")
        self._dec_bits = tk.StringVar(value="1")
        self._dec_channels = tk.StringVar(value="RGB")
        self._dec_order = tk.StringVar(value="msb")
        self._dec_scan = tk.StringVar(value="xy")
        self._dec_max = tk.StringVar(value="0")

        r1 = tk.Frame(top, bg=BG)
        r1.pack(fill=tk.X, pady=3)
        neo_label(r1, "Mode:", fg=FG_DIM).pack(side=tk.LEFT)
        neo_radio(r1, "PlaneSight format (length header)", self._dec_mode, "header").pack(side=tk.LEFT, padx=6)
        neo_radio(r1, "Raw bit stream (zsteg-style)", self._dec_mode, "raw").pack(side=tk.LEFT, padx=6)

        r2 = tk.Frame(top, bg=BG)
        r2.pack(fill=tk.X, pady=3)
        neo_label(r2, "Bits/channel:", fg=FG_DIM).pack(side=tk.LEFT)
        tk.Spinbox(r2, from_=1, to=8, textvariable=self._dec_bits, width=3, font=FONT, bg=ENTRY_BG,
                   fg=FG, buttonbackground=BTN_BG, insertbackground=NEON_B).pack(side=tk.LEFT, padx=6)
        neo_label(r2, "Channels:", fg=FG_DIM).pack(side=tk.LEFT, padx=(14, 0))
        neo_entry(r2, width=6, textvariable=self._dec_channels).pack(side=tk.LEFT, padx=6)
        neo_label(r2, "Raw only - bit order:", fg=FG_DIM).pack(side=tk.LEFT, padx=(14, 0))
        neo_combo(r2, self._dec_order, ["msb", "lsb"]).pack(side=tk.LEFT, padx=6)
        neo_label(r2, "scan:", fg=FG_DIM).pack(side=tk.LEFT, padx=(8, 0))
        neo_combo(r2, self._dec_scan, ["xy", "yx"]).pack(side=tk.LEFT, padx=6)
        neo_label(r2, "max bytes (0=all):", fg=FG_DIM).pack(side=tk.LEFT, padx=(8, 0))
        neo_entry(r2, width=9, textvariable=self._dec_max).pack(side=tk.LEFT, padx=6)

        r3 = tk.Frame(top, bg=BG)
        r3.pack(fill=tk.X, pady=6)
        neo_button(r3, "DECODE", self._do_decode, width=12, color=NEON_G).pack(side=tk.LEFT, padx=4)
        neo_button(r3, "BRUTE SCAN", self._do_brute, width=12, color=NEON_Y).pack(side=tk.LEFT, padx=4)
        neo_button(r3, "SAVE EXTRACTED", self._save_extracted, width=16, color=NEON_B).pack(side=tk.LEFT, padx=4)

        mid = tk.Frame(f, bg=BG)
        mid.pack(fill=tk.BOTH, expand=True, padx=12, pady=4)
        self._dec_panel = ImagePanel(mid, "Stego image", size=300)
        self._dec_panel.pack(side=tk.LEFT, padx=8, anchor="n")
        self._dec_text = scrolledtext.ScrolledText(
            mid, font=FONT_S, bg=SURFACE, fg=FG, insertbackground=NEON_B, relief=tk.FLAT,
            wrap=tk.WORD, highlightbackground=BORDER, highlightthickness=1)
        self._dec_text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=8)
        self._dec_text.tag_configure("cfg", foreground=NEON_Y, underline=True)
        self._dec_text.tag_bind("cfg", "<Enter>", lambda _e: self._dec_text.config(cursor="hand2"))
        self._dec_text.tag_bind("cfg", "<Leave>", lambda _e: self._dec_text.config(cursor=""))
        self._dec_raw = None

    def _dec_params(self):
        n, channels = self._read_lsb_settings(self._dec_bits, self._dec_channels)
        try:
            max_bytes = max(0, int(self._dec_max.get() or 0))
        except ValueError:
            raise ValueError("'max bytes' must be a whole number") from None
        return (self._dec_mode.get(), n, channels, self._dec_order.get(),
                "row" if self._dec_scan.get() == "xy" else "col", max_bytes)

    def _do_decode(self):
        if not self._check_image():
            return
        try:
            mode, n, channels, order, scan, max_bytes = self._dec_params()
        except ValueError as exc:
            messagebox.showwarning("PlaneSight", str(exc))
            return
        image = self.image

        def work():
            if mode == "header":
                return lsb.decode(image, n, channels)
            return lsb.extract_bits(image, n, channels, order, scan, max_bytes or None)

        label = (f"{n}-bit, {channels}" if mode == "header"
                 else lsb.config_label(n, channels, order, scan))
        self._bg("Decoding...", work, lambda raw: self._show_decoded(raw, mode, label))

    def _show_decoded(self, raw, mode, label):
        self._dec_raw = raw
        t = self._dec_text
        t.delete("1.0", tk.END)
        if not raw:
            t.insert(tk.END, "(No valid data found with these settings.)\n"
                             "Try BRUTE SCAN, or switch Mode to 'Raw bit stream'.\n"
                     if mode == "header" else "(Nothing extracted.)\n")
            return
        t.insert(tk.END, f"Extracted {len(raw):,} bytes  [{label}]\n" + "-" * 50 + "\n")
        try:
            t.insert(tk.END, f"[UTF-8 text]\n{raw[:200_000].decode('utf-8')}\n")
        except UnicodeDecodeError:
            t.insert(tk.END, f"[Not valid UTF-8 - printable preview]\n{lsb.printable_preview(raw, 240)}\n\n")
            t.insert(tk.END, "[Hex dump of the first 512 bytes]\n")
            for i in range(0, min(len(raw), 512), 16):
                chunk = raw[i:i + 16]
                t.insert(tk.END, f"  {i:08x}  {' '.join(f'{b:02x}' for b in chunk):<48}  "
                                 f"{lsb.printable_preview(chunk)}\n")
        magic = lsb.detect_magic(raw)
        if magic:
            t.insert(tk.END, f"\n[Detected: {magic}] Use SAVE EXTRACTED to write it to disk.\n")

    def _do_brute(self):
        if not self._check_image():
            return
        image = self.image

        def done(results):
            t = self._dec_text
            t.delete("1.0", tk.END)
            if not results:
                t.insert(tk.END, "(Nothing found: 1-4 bit LSB, every channel order, both directions.)\n")
                return
            t.insert(tk.END, f"{len(results)} candidate(s). Click a configuration to load it.\n\n")
            for i, r in enumerate(results[:60]):
                tag = f"cfg{i}"
                t.insert(tk.END, f"[{r['config']}]", ("cfg", tag))
                t.tag_bind(tag, "<Button-1>", lambda _e, c=r["config"]: self._apply_config(c))
                t.insert(tk.END, f"  {r['type']} ({r['length']} bytes)\n    {r['preview'][:200]}\n\n")

        self._bg("Brute-force scanning...", lambda: lsb.scan_all(image), done)

    def _apply_config(self, label):
        cfg = lsb.parse_config(label)
        self._dec_mode.set(cfg["mode"])
        self._dec_bits.set(str(cfg["bits"]))
        self._dec_channels.set(cfg["channels"])
        self._dec_order.set(cfg["bit_order"])
        self._dec_scan.set("xy" if cfg["scan"] == "row" else "yx")
        self._set_status(f"Loaded settings [{label}] - press DECODE")

    def _save_extracted(self):
        if not self._dec_raw:
            messagebox.showwarning("PlaneSight", "Nothing to save yet - run DECODE first.")
            return
        path = filedialog.asksaveasfilename(title="Save extracted data", defaultextension=".bin",
                                            filetypes=[("All files", "*.*"), ("Text", "*.txt"), ("Binary", "*.bin")])
        if path:
            try:
                with open(path, "wb") as fh:
                    fh.write(self._dec_raw)
            except OSError as exc:
                messagebox.showerror("Save failed", str(exc))
                return
            self._set_status(f"Saved {len(self._dec_raw):,} bytes to {path}")

    # ══════════════════════════════════════════════════════════════════════════
    #  STEREOGRAM
    # ══════════════════════════════════════════════════════════════════════════

    def _build_stereo_tab(self):
        f = self._tab_stereo
        top = tk.Frame(f, bg=BG)
        top.pack(fill=tk.X, padx=12, pady=8)
        self._stereo_mode = tk.StringVar(value="generate")
        neo_label(top, "Mode:", font=FONT_B, fg=NEON_P).pack(side=tk.LEFT)
        neo_radio(top, "Generate", self._stereo_mode, "generate").pack(side=tk.LEFT, padx=8)
        neo_radio(top, "Reveal", self._stereo_mode, "reveal").pack(side=tk.LEFT, padx=8)

        gen = tk.Frame(f, bg=BG)
        gen.pack(fill=tk.X, padx=12, pady=3)
        neo_label(gen, "Generate - depth from:", fg=FG_DIM).pack(side=tk.LEFT)
        self._stereo_depth = tk.StringVar(value="brightness")
        neo_radio(gen, "brightness (white = near)", self._stereo_depth, "brightness").pack(side=tk.LEFT, padx=6)
        neo_radio(gen, "edges", self._stereo_depth, "edges").pack(side=tk.LEFT, padx=6)

        opt = tk.Frame(f, bg=BG)
        opt.pack(fill=tk.X, padx=12, pady=3)
        neo_label(opt, "Pattern width:", fg=FG_DIM).pack(side=tk.LEFT)
        self._stereo_pw = neo_entry(opt, width=6)
        self._stereo_pw.insert(0, "100")
        self._stereo_pw.pack(side=tk.LEFT, padx=6)
        neo_label(opt, "Shift (0 = auto):", fg=FG_DIM).pack(side=tk.LEFT, padx=(16, 0))
        self._stereo_shift = neo_entry(opt, width=6)
        self._stereo_shift.insert(0, "0")
        self._stereo_shift.pack(side=tk.LEFT, padx=6)
        neo_label(opt, "Reveal method:", fg=FG_DIM).pack(side=tk.LEFT, padx=(16, 0))
        self._stereo_reveal = tk.StringVar(value="depth")
        for method in stereogram.REVEAL_METHODS:
            neo_radio(opt, method, self._stereo_reveal, method).pack(side=tk.LEFT, padx=4)

        br = tk.Frame(f, bg=BG)
        br.pack(fill=tk.X, padx=12, pady=6)
        neo_button(br, "RUN", self._do_stereo, width=12, color=NEON_G).pack(side=tk.LEFT, padx=4)
        neo_button(br, "SAVE", self._save_stereo, width=12, color=NEON_B).pack(side=tk.LEFT, padx=4)

        imgs = tk.Frame(f, bg=BG)
        imgs.pack(fill=tk.BOTH, expand=True, padx=12, pady=4)
        self._stereo_in_panel = ImagePanel(imgs, "Input", size=340)
        self._stereo_in_panel.pack(side=tk.LEFT, padx=8)
        self._stereo_out_panel = ImagePanel(imgs, "Result", size=340)
        self._stereo_out_panel.pack(side=tk.LEFT, padx=8)
        self._stereo_result = None

    def _do_stereo(self):
        if not self._check_image():
            return
        try:
            pw = int(self._stereo_pw.get() or 100)
            shift = int(self._stereo_shift.get() or 0)
        except ValueError:
            messagebox.showwarning("PlaneSight", "Pattern width and shift must be whole numbers.")
            return
        mode, image = self._stereo_mode.get(), self.image
        depth_src, method = self._stereo_depth.get(), self._stereo_reveal.get()

        def work():
            if mode == "generate":
                depth = (stereogram.gray_to_depth(image) if depth_src == "brightness"
                         else stereogram.image_to_depth(image))
                return stereogram.generate_stereogram(depth, pattern_width=pw)
            return stereogram.reveal_stereogram(image, shift=shift, method=method)

        def done(result):
            self._stereo_result = result
            self._stereo_out_panel.show(result)

        self._bg("Working on the stereogram...", work, done)

    def _save_stereo(self):
        if self._stereo_result is None:
            messagebox.showwarning("PlaneSight", "Nothing to save yet.")
            return
        path = filedialog.asksaveasfilename(title="Save result", defaultextension=".png",
                                            filetypes=[("PNG", "*.png"), ("BMP", "*.bmp")])
        if path:
            self._save(path, self._stereo_result, lossless_only=False)


def run_gui(initial_image: str | None = None) -> None:
    _enable_dpi_awareness()
    root = tk.Tk()
    PlaneSightApp(root, initial_image)
    root.mainloop()
