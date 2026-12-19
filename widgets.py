"""Tk widgets shared by the native workspace and review dialogs."""

import sys
import tkinter as tk
from tkinter import ttk
from decimal import Decimal

BG = "#F6F7F5"
WHITE = "#FFFFFF"
INK = "#182C3A"
NAV = "#142537"
MUTED = "#53677B"
LINE = "#D9E1E7"
BLUE = "#2452A4"
TEAL = "#08735D"

PALETTES = {
    "light": dict(
        BG=BG,
        WHITE=WHITE,
        INK=INK,
        NAV=NAV,
        MUTED=MUTED,
        LINE=LINE,
        BLUE=BLUE,
        TEAL=TEAL,
    ),
    "dark": dict(
        BG="#14181F",
        WHITE="#1C222B",
        INK="#E6ECF2",
        NAV="#0D1117",
        MUTED="#9AA6B5",
        LINE="#2C3542",
        BLUE="#4F80D9",
        TEAL="#2DA48B",
    ),
}


def apply_theme(root, mode="light"):
    pal = PALETTES.get(mode, PALETTES["light"])
    st = ttk.Style(root)
    st.theme_use("clam")
    st.configure(".", font=font(), background=pal["WHITE"], foreground=pal["INK"])
    st.configure(
        "TButton",
        background=pal["WHITE"],
        foreground=pal["INK"],
        bordercolor=pal["LINE"],
    )
    st.configure(
        "Accent.TButton",
        background=pal["BLUE"],
        foreground="#FFFFFF",
        bordercolor=pal["BLUE"],
    )
    st.configure(
        "Treeview",
        background=pal["WHITE"],
        fieldbackground=pal["WHITE"],
        foreground=pal["INK"],
    )
    root.configure(bg=pal["BG"])
    return pal


FONT = (
    "Segoe UI"
    if sys.platform == "win32"
    else "Helvetica Neue" if sys.platform == "darwin" else "DejaVu Sans"
)


def font(px=14, bold=False):
    return (FONT, -px, "bold" if bold else "normal")


def frame(parent, bg=WHITE, **kw):
    return tk.Frame(parent, bg=bg, **kw)


def label(parent, text="", size=14, color=INK, bold=False, **kw):
    return tk.Label(
        parent,
        text=text,
        font=font(size, bold),
        bg=parent["bg"],
        fg=color,
        anchor="w",
        justify="left",
        **kw,
    )


def button(parent, text, fn, primary=False):
    return ttk.Button(
        parent, text=text, command=fn, style="Accent.TButton" if primary else "TButton"
    )


def line(parent):
    frame(parent, LINE, height=1).pack(fill="x")


def box(parent, values=(), width=24, readonly=False):
    return ttk.Combobox(
        parent,
        values=values,
        width=width,
        font=font(14),
        state="readonly" if readonly else "normal",
    )


def check(parent, text, var):
    return tk.Checkbutton(
        parent,
        text=text,
        variable=var,
        font=font(13),
        bg=parent["bg"],
        fg=INK,
        activebackground=parent["bg"],
        selectcolor=WHITE,
        anchor="w",
        highlightthickness=0,
    )


def rupees(n):
    s, f = f"{abs(Decimal(n)):.2f}".split(".")
    whole = s[-3:]
    s = s[:-3]
    while s:
        whole = s[-2:] + "," + whole
        s = s[:-2]
    return ("−" if Decimal(n) < 0 else "") + "₹" + whole + "." + f


def theme(root):
    st = ttk.Style(root)
    st.theme_use("clam")
    root.option_add("*TCombobox*Listbox.font", font(14))
    st.configure(".", font=font(), background=WHITE, foreground=INK)
    st.configure(
        "TButton",
        padding=(8, 8),
        borderwidth=1,
        relief="flat",
        background=WHITE,
        bordercolor="#C8D2DE",
        lightcolor=WHITE,
        darkcolor=WHITE,
        font=font(13, True),
        width=0,
    )
    st.map(
        "TButton",
        background=[("active", "#ECF2FA")],
        foreground=[("disabled", "#98A4B0")],
    )
    st.configure(
        "Accent.TButton",
        background=BLUE,
        foreground=WHITE,
        bordercolor=BLUE,
        lightcolor=BLUE,
        darkcolor=BLUE,
    )
    st.map(
        "Accent.TButton",
        background=[("disabled", "#B5C4D7"), ("active", "#124D9E")],
        foreground=[("disabled", WHITE)],
    )
    st.configure(
        "Selected.TButton",
        foreground=BLUE,
        background="#E8EFFB",
        bordercolor="#E8EFFB",
        lightcolor="#E8EFFB",
        darkcolor="#E8EFFB",
    )
    st.configure(
        "TMenubutton",
        padding=(12, 9),
        background=WHITE,
        foreground=INK,
        font=font(13, True),
        relief="flat",
        borderwidth=0,
    )
    st.configure(
        "Primary.TMenubutton", background=BLUE, foreground=WHITE, arrowcolor=WHITE
    )
    st.map("Primary.TMenubutton", background=[("active", "#183F83")])
    for name in ("TEntry", "TCombobox"):
        st.configure(
            name,
            padding=7,
            bordercolor="#C8D2DE",
            lightcolor=WHITE,
            darkcolor=WHITE,
            fieldbackground=WHITE,
            arrowsize=13,
        )
        st.map(
            name,
            fieldbackground=[("readonly", WHITE)],
            selectbackground=[("readonly", WHITE)],
            selectforeground=[("readonly", INK)],
        )
    st.configure(
        "Treeview",
        font=font(13),
        rowheight=39,
        background=WHITE,
        fieldbackground=WHITE,
        borderwidth=0,
    )
    st.configure(
        "Treeview.Heading",
        font=font(12, True),
        foreground=MUTED,
        background="#EAF0EF",
        relief="flat",
        padding=(6, 9),
    )
    st.map(
        "Treeview",
        background=[("selected", "#DCEBFF")],
        foreground=[("selected", "#083968")],
    )


def table(parent, cols):
    outer = frame(parent)
    outer.pack(fill="both", expand=True)
    tree = ttk.Treeview(outer, columns=[k for k, w in cols], show="headings", height=8)
    for k, w in cols:
        a = (
            "e"
            if k
            in (
                "Payment",
                "Receipt",
                "Amount",
                "Debit",
                "Credit",
                "Closing Cr",
                "Closing Dr",
                "INR",
                "Balance",
                "Opening",
                "Closing",
            )
            else "w"
        )
        tree.heading(k, text=k, anchor=a)
        tree.column(
            k,
            width=w,
            minwidth=min(88, w),
            anchor=a,
            stretch=k in ("Narration", "Detail", "Ledger", "Statement", "Description"),
        )
    y = ttk.Scrollbar(outer, orient="vertical", command=tree.yview)
    x = ttk.Scrollbar(outer, orient="horizontal", command=tree.xview)
    tree.configure(yscrollcommand=y.set, xscrollcommand=x.set)
    x.pack(side="bottom", fill="x")
    y.pack(side="right", fill="y")
    tree.pack(fill="both", expand=True)
    for k, c in [
        ("Pending", "#FDE9E4"),
        ("Review", "#FFF6E1"),
        ("New ledger", "#FFF6E1"),
        ("Possible match", "#FFF6E1"),
        ("Check history", "#FDE9E4"),
        ("In Tally", "#E8F6F1"),
        ("Ready", WHITE),
    ]:
        tree.tag_configure(k, background=c)
    return tree


def has_grab(widget):
    # Tk creates combobox popdowns in Tcl. grab_current() attempts to map
    # their paths to Python widgets and raises KeyError while they are open.
    return bool(widget.tk.call("grab", "current", widget._w))


def dialog(parent, title, w=560, h=420):
    d = tk.Toplevel(parent, bg=WHITE)
    d.title(title)
    d.transient(parent)
    try:
        previous = parent.grab_current()
    except KeyError:
        # Only restore Python-owned dialogs, never transient Tcl popdowns.
        previous = None
    if previous:

        def restore(event):
            if event.widget == d and previous.winfo_exists():
                previous.grab_set()

        d.bind("<Destroy>", restore)
    d.grab_set()
    w = min(w, parent.winfo_screenwidth() - 50)
    h = min(h, parent.winfo_screenheight() - 85)
    d.geometry(
        f"{w}x{h}+{max(0,parent.winfo_rootx()+(parent.winfo_width()-w)//2)}+{max(25,parent.winfo_rooty()+(parent.winfo_height()-h)//2)}"
    )
    d.bind("<Escape>", lambda e: d.destroy())
    return d


def panel(parent):
    p = frame(parent)
    p.pack(fill="both", expand=True, padx=22, pady=20)
    return p


def report(parent, title, text, save=None):
    d = dialog(parent, title, 780, 535)
    p = panel(d)
    label(p, title, 21, bold=True).pack(fill="x", pady=(0, 15))
    btns = frame(p)
    btns.pack(side="bottom", fill="x", pady=(14, 0))
    button(btns, "Close", d.destroy).pack(side="right")
    if save:
        button(btns, "Save report", save, True).pack(side="left")
    t = tk.Text(
        p,
        wrap="word",
        font=font(14),
        padx=14,
        pady=12,
        spacing3=6,
        bg=BG,
        fg=INK,
        relief="flat",
        highlightthickness=0,
    )
    scroll = ttk.Scrollbar(p, command=t.yview)
    t.config(yscrollcommand=scroll.set)
    scroll.pack(side="right", fill="y")
    t.pack(fill="both", expand=True)
    t.insert("end", text)
    t.config(state="disabled")
    return d


def menu_button(parent, title, items, dispatch=lambda fn: fn(), primary=False):
    b = ttk.Menubutton(
        parent, text=title, style="Primary.TMenubutton" if primary else "TMenubutton"
    )
    menu = tk.Menu(b, tearoff=False, font=font(14))
    for name, action in items:
        if callable(action):
            menu.add_command(label=name, command=lambda fn=action: dispatch(fn))
        else:
            submenu = tk.Menu(menu, tearoff=False, font=font(14))
            for caption, callback in action:
                submenu.add_command(
                    label=caption, command=lambda fn=callback: dispatch(fn)
                )
            menu.add_cascade(label=name, menu=submenu)
    b.config(menu=menu)
    return b
