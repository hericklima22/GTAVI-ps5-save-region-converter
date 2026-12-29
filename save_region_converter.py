#!/usr/bin/env python3
"""PS5 Save Region Converter.

Changes the title ID of decrypted PS5 saves exported by Garlic SaveMgr, so they
can be imported into another region's version of the same game.

GUI:  python save_region_converter.py
CLI:  python save_region_converter.py saves_dec.zip --to PPSA38500 [-o out.zip]

Standard library only (Python 3.8+). The input ZIP is never modified.
"""
import argparse
import json
import os
import queue
import re
import struct
import sys
import threading
import time
import zipfile
import zlib

APP_NAME = "PS5 Save Region Converter"
GAME_NAME = "GTA VI"
# Directions offered in the GUI. The command line accepts any PPSA title ID.
DIRECTIONS = [("PPSA01547", "PPSA38500"), ("PPSA38500", "PPSA01547")]

TITLE_ID = re.compile(r"PPSA\d{5}")
# Copies of the original encrypted image that some Garlic versions export. They
# still carry the old title ID, and importing does not need them.
SIDECARS = {"ps5image", "ps5key", "ps5param", "ps5param_size"}
ZIP_ERRORS = (zipfile.BadZipFile, zlib.error, RuntimeError, NotImplementedError, EOFError)


class ConversionError(Exception):
    """A problem that can be shown to the user as is."""


# --------------------------------------------------------------- conversion

def parse_sfo(data):
    """Return {field: raw value} for a param.sfo file."""
    try:
        if data[:4] != b"\0PSF":
            raise ValueError
        keys, values, count = struct.unpack_from("<III", data, 8)
        fields = {}
        for i in range(count):
            key, _, size, _, offset = struct.unpack_from("<HHIII", data, 20 + 16 * i)
            start = keys + key
            name = data[start:data.index(b"\0", start)].decode()
            value = data[values + offset:values + offset + size]
            if len(value) != size:
                raise ValueError
            fields[name] = value
        return fields
    except (ValueError, struct.error):
        raise ConversionError("Invalid or zeroed param.sfo.") from None


def sfo_text(fields, name):
    return fields.get(name, b"").split(b"\0")[0].decode("utf-8", "replace")


def _scan(archive):
    """Return (title ID, file entries, {path: SFO fields}) for an open ZIP."""
    entries = [i for i in archive.infolist() if not i.is_dir()]
    sfos = {i.filename: parse_sfo(archive.read(i)) for i in entries
            if ("/" + i.filename).lower().endswith("/sce_sys/param.sfo")}
    if not sfos:
        raise ConversionError(
            "No decrypted saves found in this ZIP. If it only contains sdimg_... files, "
            "it is encrypted: export the saves again as decrypted in Garlic SaveMgr.")
    ids = {sfo_text(f, "TITLE_ID") for f in sfos.values()}
    if len(ids) != 1:
        raise ConversionError("This ZIP mixes several games: " + ", ".join(sorted(ids)))
    title_id = ids.pop()
    if not TITLE_ID.fullmatch(title_id):
        raise ConversionError(f"Only PS5 saves (PPSA) are supported. Found: {title_id or 'no ID'}.")
    return title_id, entries, sfos


def inspect_zip(path):
    """Return (title ID, [(directory, game, description), ...])."""
    try:
        with zipfile.ZipFile(path) as archive:
            title_id, _, sfos = _scan(archive)
    except ZIP_ERRORS as e:
        raise ConversionError(f"Invalid or unsupported ZIP: {e}") from None
    saves = [(sfo_text(f, "SAVEDATA_DIRECTORY"), sfo_text(f, "MAINTITLE"),
              sfo_text(f, "SUBTITLE")) for f in sfos.values()]
    return title_id, sorted(saves)


def convert(source, target_id, output, log=print):
    """Convert every save in the ZIP and return how many there were."""
    target_id = target_id.strip().upper()
    if not TITLE_ID.fullmatch(target_id):
        raise ConversionError("Invalid target ID. Use the format PPSA12345.")
    if os.path.exists(output) and os.path.samefile(source, output):
        raise ConversionError("The output cannot be the original file.")

    temporary = output + ".tmp"
    try:
        with zipfile.ZipFile(source) as zin:
            source_id, entries, sfos = _scan(zin)
            if source_id == target_id:
                raise ConversionError(f"These saves are already {target_id}.")
            old, new = source_id.encode(), target_id.encode()
            log(f"{source_id} -> {target_id}")
            now = time.localtime()[:6]
            with zipfile.ZipFile(temporary, "w") as zout:
                for entry in entries:
                    name = entry.filename
                    base = name.rsplit("/", 1)[-1].lower()
                    if base in SIDECARS:
                        log(f"Skipped (not needed): {name}")
                        continue
                    data = zin.read(entry)  # also verifies the CRC
                    if name in sfos:
                        data = data.replace(old, new)
                        fields = parse_sfo(data)
                        if sfo_text(fields, "TITLE_ID") != target_id:
                            raise ConversionError(f"Could not update {name}.")
                        log(f"Converted: {sfo_text(fields, 'SAVEDATA_DIRECTORY')}")
                    elif base == "chives.json":
                        data = data.replace(old, new)
                        json.loads(data)
                    elif old in data:
                        # Game data is never touched; only tell the user.
                        log(f"WARNING: {name} has {source_id} inside the game data (left unchanged)")
                    path = "/".join(target_id if p == source_id else p for p in name.split("/"))
                    info = zipfile.ZipInfo(path, now)
                    info.compress_type = zipfile.ZIP_DEFLATED
                    zout.writestr(info, data)
        os.replace(temporary, output)
    except ZIP_ERRORS as e:
        raise ConversionError(f"Invalid or unsupported ZIP: {e}") from None
    except ValueError as e:
        raise ConversionError(f"Invalid chives.json: {e}") from None
    finally:
        if os.path.exists(temporary):
            os.remove(temporary)
    log(f"Done: {len(sfos)} saves written to {output}")
    return len(sfos)


def default_output(source, target_id):
    folder, name = os.path.split(os.path.abspath(source))
    base = os.path.splitext(name)[0]
    new = TITLE_ID.sub(target_id, base)
    if target_id not in new:
        new = f"{target_id}_{base}"
    if new == base:
        new += "_converted"
    return os.path.join(folder, new + ".zip")


# ---------------------------------------------------------------------- GUI

def build_gui():
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk

    if sys.platform == "win32":
        try:  # sharp text on high-DPI screens
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except (AttributeError, OSError):
            pass

    BG, CARD, LINE = "#14161c", "#1e212b", "#323747"
    TEXT, MUTED, ACCENT = "#eceef4", "#9aa1b5", "#ff5fa2"
    OK, BAD = "#5fd598", "#ff7b7b"
    FONT = "Segoe UI" if sys.platform == "win32" else "Helvetica"

    root = tk.Tk()
    root.title(APP_NAME)
    root.configure(bg=BG)
    scale = root.winfo_fpixels("1i") / 96

    def px(n):
        return round(n * scale)

    style = ttk.Style(root)
    style.theme_use("clam")
    style.configure(".", background=BG, foreground=TEXT, font=(FONT, 10),
                    bordercolor=LINE, lightcolor=LINE, darkcolor=LINE)
    style.configure("Title.TLabel", font=(FONT, 18, "bold"))
    style.configure("Step.TLabel", font=(FONT, 11, "bold"))
    style.configure("Muted.TLabel", foreground=MUTED)
    style.configure("TButton", background=CARD, padding=(px(14), px(7)))
    style.map("TButton", background=[("disabled", BG), ("active", LINE)],
              foreground=[("disabled", MUTED)])
    style.configure("Accent.TButton", background=ACCENT, foreground="#1a0a12",
                    font=(FONT, 11, "bold"), padding=(px(22), px(9)))
    style.map("Accent.TButton", background=[("disabled", LINE), ("active", "#ff86b9")],
              foreground=[("disabled", MUTED)])
    style.configure("Card.TRadiobutton", background=CARD, font=(FONT, 11, "bold"),
                    padding=(px(14), px(12)), indicatorbackground=BG,
                    indicatorforeground=ACCENT, indicatormargin=(0, 0, px(10), 0))
    style.map("Card.TRadiobutton", background=[("active", LINE), ("selected", LINE)],
              foreground=[("disabled", MUTED)],
              indicatorbackground=[("selected", ACCENT)])
    style.configure("TEntry", fieldbackground=CARD, foreground=TEXT, padding=px(7))
    style.map("TEntry", fieldbackground=[("readonly", CARD)], foreground=[("readonly", TEXT)])
    style.configure("Treeview", background=CARD, fieldbackground=CARD, foreground=TEXT,
                    rowheight=px(26), borderwidth=0)
    style.map("Treeview", background=[("selected", LINE)], foreground=[("selected", TEXT)])
    style.configure("Treeview.Heading", background=LINE, foreground=TEXT, relief="flat",
                    padding=px(5))
    style.map("Treeview.Heading", background=[("active", LINE)])
    style.configure("Vertical.TScrollbar", background=LINE, troughcolor=CARD, arrowcolor=TEXT)

    file_path = tk.StringVar()
    direction = tk.IntVar(value=0)
    status = tk.StringVar(value="Choose a decrypted ZIP to begin.")
    detected = {"id": None, "count": 0}
    events = queue.Queue()

    page = ttk.Frame(root, padding=px(22))
    page.pack(fill="both", expand=True)
    page.columnconfigure(0, weight=1)
    page.rowconfigure(6, weight=1)

    ttk.Label(page, text=APP_NAME, style="Title.TLabel").grid(sticky="w")
    ttk.Label(page, text=f"Move your {GAME_NAME} saves between game regions.",
              style="Muted.TLabel").grid(sticky="w", pady=(0, px(16)))

    ttk.Label(page, text="1. Decrypted saves ZIP", style="Step.TLabel").grid(sticky="w")
    row = ttk.Frame(page)
    row.grid(sticky="ew", pady=(px(6), px(16)))
    row.columnconfigure(0, weight=1)
    ttk.Entry(row, textvariable=file_path, state="readonly").grid(row=0, column=0, sticky="ew")
    browse = ttk.Button(row, text="Browse...")
    browse.grid(row=0, column=1, padx=(px(8), 0))

    ttk.Label(page, text="2. Direction", style="Step.TLabel").grid(sticky="w")
    cards = ttk.Frame(page)
    cards.grid(sticky="ew", pady=(px(6), px(16)))
    radios = []
    for i, (a, b) in enumerate(DIRECTIONS):
        cards.columnconfigure(i, weight=1, uniform="card")
        radio = ttk.Radiobutton(cards, text=f"{a}  \u2192  {b}", value=i, variable=direction,
                                style="Card.TRadiobutton")
        radio.grid(row=0, column=i, sticky="ew", padx=(0, px(5)) if i == 0 else (px(5), 0))
        radios.append(radio)

    listing = ttk.Frame(page)
    listing.grid(row=6, sticky="nsew")
    listing.columnconfigure(0, weight=1)
    listing.rowconfigure(0, weight=1)
    table = ttk.Treeview(listing, columns=("game", "description", "slot"), show="headings",
                         height=9, selectmode="none")
    for column, title, width in (("game", "Game", 110), ("description", "Save", 330),
                                 ("slot", "Slot", 260)):
        table.heading(column, text=title, anchor="w")
        table.column(column, width=px(width), anchor="w")
    table.grid(row=0, column=0, sticky="nsew")
    bar = ttk.Scrollbar(listing, orient="vertical", command=table.yview)
    bar.grid(row=0, column=1, sticky="ns")
    table.configure(yscrollcommand=bar.set)

    footer = ttk.Frame(page)
    footer.grid(row=7, sticky="ew", pady=(px(16), 0))
    footer.columnconfigure(0, weight=1)
    status_label = ttk.Label(footer, textvariable=status, wraplength=px(500), justify="left")
    status_label.grid(row=0, column=0, sticky="w")
    convert_button = ttk.Button(footer, text="Convert", style="Accent.TButton")
    convert_button.grid(row=0, column=1, sticky="e", padx=(px(12), 0))

    def say(text, color=TEXT):
        status.set(text)
        status_label.configure(foreground=color)

    def refresh():
        """Enable Convert only when the ZIP matches the chosen direction."""
        source_id = detected["id"]
        ready = source_id == DIRECTIONS[direction.get()][0]
        if source_id and ready:
            say(f"{detected['count']} saves found ({source_id}). Ready to convert.", OK)
        elif source_id:
            say(f"This ZIP is {source_id}, which does not match the selected direction.", BAD)
        convert_button.state(["!disabled" if ready else "disabled"])

    def load(path):
        file_path.set(path)
        table.delete(*table.get_children())
        detected.update(id=None, count=0)
        convert_button.state(["disabled"])
        try:
            source_id, saves = inspect_zip(path)
        except (ConversionError, OSError) as e:
            say(str(e), BAD)
            return
        for slot, game, description in saves:
            table.insert("", "end", values=(game, description, slot))
        detected.update(id=source_id, count=len(saves))
        for i, (a, _) in enumerate(DIRECTIONS):
            if a == source_id:
                direction.set(i)
        refresh()

    def choose():
        path = filedialog.askopenfilename(
            title="Choose the decrypted saves ZIP", filetypes=[("ZIP archive", "*.zip")])
        if path:
            load(path)

    def set_busy(busy):
        for widget in (browse, convert_button, *radios):
            widget.state(["disabled" if busy else "!disabled"])

    def start():
        source, target = file_path.get(), DIRECTIONS[direction.get()][1]
        suggestion = default_output(source, target)
        output = filedialog.asksaveasfilename(
            title="Save converted ZIP as", initialdir=os.path.dirname(suggestion),
            initialfile=os.path.basename(suggestion), defaultextension=".zip",
            filetypes=[("ZIP archive", "*.zip")])
        if not output:
            return
        set_busy(True)
        say("Converting...")

        def work():
            notes = []
            try:
                count = convert(source, target, output, notes.append)
                warnings = [n for n in notes if n.startswith("WARNING")]
                events.put((True, count, output, target, warnings))
            except Exception as e:  # always hand control back to the window
                events.put((False, str(e) or type(e).__name__))

        threading.Thread(target=work, daemon=True).start()
        root.after(100, poll)

    def poll():
        try:
            result = events.get_nowait()
        except queue.Empty:
            root.after(100, poll)
            return
        set_busy(False)
        if not result[0]:
            say(result[1], BAD)
            messagebox.showerror(APP_NAME, result[1])
            return
        _, count, output, target, warnings = result
        say(f"Done! {count} saves converted to {target}.", OK)
        extra = "\n\n" + "\n".join(warnings) if warnings else ""
        messagebox.showinfo(APP_NAME, (
            f"{count} saves converted to {target}.\n\n{output}\n\n"
            "Next: back up your current saves, then open the Import tab in Garlic SaveMgr "
            "and choose this ZIP without extracting it.") + extra)

    browse.configure(command=choose)
    convert_button.configure(command=start)
    convert_button.state(["disabled"])
    for radio in radios:
        radio.configure(command=refresh)
    root.update_idletasks()
    root.minsize(root.winfo_reqwidth(), root.winfo_reqheight())
    root.load_zip = load  # lets scripts and tests open a file without the dialog
    root.convert_button, root.radios, root.status = convert_button, radios, status
    return root


# ---------------------------------------------------------------------- CLI

def main():
    if len(sys.argv) == 1:
        build_gui().mainloop()
        return 0
    parser = argparse.ArgumentParser(
        description="Change the title ID of decrypted PS5 saves. Run without arguments for the GUI.")
    parser.add_argument("zip", help="decrypted ZIP exported by Garlic SaveMgr")
    parser.add_argument("--to", required=True, metavar="TITLE_ID",
                        help="new title ID, for example PPSA38500")
    parser.add_argument("-o", "--output", help="output ZIP (default: next to the input)")
    args = parser.parse_args()
    target = args.to.strip().upper()
    output = args.output or default_output(args.zip, target)
    try:
        if os.path.exists(output):
            raise ConversionError(f"{output} already exists. Delete it or use -o.")
        convert(args.zip, target, output)
    except (ConversionError, OSError) as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
