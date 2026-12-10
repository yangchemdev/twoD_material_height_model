"""Maintain the source data book (.xlsx).

Tasks (run one per call; each is optional):
    python databook.py fill BOOK.xlsx [--out OUT.xlsx]
        Fill empty RGB / HSV cells of sample and substrate. Existing cells are
        never changed. Writes in place (after a BOOK.bak.xlsx backup) unless --out.
    python databook.py add-image BOOK.xlsx IMAGE [--trim 0.05]
        Show the image; click a polygon around the flake (Enter closes), then
        around nearby substrate. Colors = per-channel mean after trimming 5 %
        from each end of the histogram (middle 90 %). Type the AFM height and a
        comment; the row (RGB + HSV) is appended to the book. Repeat for more
        flakes in the same image. Creates the book if it does not exist.
More maintenance tasks can be added as further sub-commands.
"""
import argparse
import shutil
from pathlib import Path

import numpy as np
import openpyxl
from scipy import stats

import heightmodel as hm


# ---------------------------------------------------------------- fill
def cmd_fill(book, out=None):
    df = hm.load_book(book)
    filled = hm.fill_colors(df)
    if out is None:
        bak = Path(book).with_suffix(".bak.xlsx")
        shutil.copy(book, bak)
        print(f"backup: {bak}")
        out = book
    wb = openpyxl.load_workbook(book)
    ws = wb.worksheets[0]
    n = 0
    for i in df.index:                       # df index = pandas row = sheet row - 2
        for j, col in enumerate(hm.COLS[1:13], start=2):
            cell = ws.cell(row=i + 2, column=j)
            if cell.value is None or str(cell.value).strip() == "":
                cell.value = round(float(filled.at[i, col]), 2)
                n += 1
    wb.save(out)
    print(f"filled {n} cells -> {out}")


# ---------------------------------------------------------------- image
def load_image(path):
    """Image as float RGB array in 0-255 (8- or 16-bit png/jpg/tiff)."""
    from PIL import Image
    im = Image.open(path)
    a = np.asarray(im)
    if a.dtype == np.uint16 or im.mode.startswith("I;16"):
        a = a.astype(float) / 257.0
    elif a.dtype.kind == "f":
        a = a.astype(float) * (255.0 if a.max() <= 1 else 1.0)
    else:
        a = a.astype(float)
    if a.ndim == 2:                          # grayscale
        a = np.repeat(a[..., None], 3, axis=2)
    return a[..., :3]                        # drop alpha


def region_color(img, verts, trim=0.05):
    """Trimmed-mean RGB inside polygon verts [(x, y), ...] (pixel coordinates)."""
    from matplotlib.path import Path as MPath
    h, w = img.shape[:2]
    yy, xx = np.mgrid[:h, :w]
    mask = MPath(verts).contains_points(np.column_stack([xx.ravel(), yy.ravel()]))
    px = img.reshape(-1, 3)[mask]
    if len(px) < 10:
        raise ValueError(f"only {len(px)} pixels inside the polygon")
    return stats.trim_mean(px, trim, axis=0), len(px)


def pick_polygon(img, title, prev=()):
    """Click vertices, Enter closes the loop. Backspace removes the last point.

    prev: earlier polygons drawn for reference (e.g. the flake while picking the
    substrate). Returns the vertex list, or None if the window was closed with
    fewer than 3 points.
    """
    import matplotlib.pyplot as plt
    fig, ax = plt.subplots(figsize=(9, 7))
    ax.imshow(np.clip(img / 255, 0, 1))
    for v in prev:
        ax.fill(*zip(*v), fc="none", ec="c", lw=1.5)
    ax.set_title(title + "\nclick vertices, Backspace = undo, Enter = close loop")
    pts = []
    line, = ax.plot([], [], "y.-", lw=1)

    def redraw():
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        line.set_data(xs, ys)
        fig.canvas.draw_idle()

    def on_click(ev):
        if ev.inaxes is ax and ev.button == 1 and not getattr(fig.canvas.toolbar, "mode", ""):
            pts.append((ev.xdata, ev.ydata))
            redraw()

    def on_key(ev):
        if ev.key == "backspace" and pts:
            pts.pop()
            redraw()
        elif ev.key == "enter" and len(pts) >= 3:
            plt.close(fig)

    fig.canvas.mpl_connect("button_press_event", on_click)
    fig.canvas.mpl_connect("key_press_event", on_key)
    plt.show()
    return pts if len(pts) >= 3 else None


def pick_flake(img, name, trim=0.05):
    """Outline flake, then substrate. Returns {'flake': rgb, 'substrate': rgb}
    (trimmed-mean RGB), or None if a polygon was abandoned."""
    rgb, polys = {}, []
    for obj in ("flake", "substrate"):
        verts = pick_polygon(img, f"{name}: outline the {obj}", polys)
        if verts is None:
            print("  polygon needs >= 3 points; entry discarded")
            return None
        polys.append(verts)
        try:
            rgb[obj], npx = region_color(img, verts, trim)
        except ValueError as e:
            print(f"  {e}; entry discarded")
            return None
        print(f"  {obj:9s}: {npx} px  RGB = {np.round(rgb[obj], 1)}  "
              f"HSV = {np.round(hm.rgb_to_hsv(*rgb[obj]), 1)}")
    return rgb


def color_row(rgb, thickness=np.nan, comment=""):
    """Book row (thickness, sample RGB HSV, substrate RGB HSV, comment)."""
    return ([thickness] + [round(float(v), 2) for v in rgb["flake"]]
            + [round(v, 2) for v in hm.rgb_to_hsv(*rgb["flake"])]
            + [round(float(v), 2) for v in rgb["substrate"]]
            + [round(v, 2) for v in hm.rgb_to_hsv(*rgb["substrate"])]
            + [comment])


def ask(prompt, cast=str, allow_blank=False):
    while True:
        s = input(prompt).strip()
        if s == "" and allow_blank:
            return None
        try:
            return cast(s)
        except ValueError:
            print("  not a valid value, try again")


def append_row(book, row):
    book = Path(book)
    if book.exists():
        wb = openpyxl.load_workbook(book)
        ws = wb.worksheets[0]
    else:
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.append(hm.HEADER)
    ws.append(row)
    wb.save(book)


def cmd_add_image(book, image, trim=0.05):
    img = load_image(image)
    while True:
        rgb = pick_flake(img, Path(image).name, trim)
        if rgb is None:
            raise SystemExit("nothing added")
        h = ask("AFM height (nm), blank = discard this entry: ", float, True)
        if h is not None:
            comment = ask("comment (optional): ")
            append_row(book, color_row(rgb, h, comment))
            print(f"appended to {book}")
        if (ask("another flake in this image? [y/N] ") or "n").lower()[0] != "y":
            break


# ---------------------------------------------------------------- CLI
def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("fill", help="fill missing RGB/HSV cells")
    f.add_argument("book", nargs="?")
    f.add_argument("--out")
    f.add_argument("--gui", action="store_true", help="pick the book in a dialog")
    a = sub.add_parser("add-image", help="add entries by outlining regions in an image")
    a.add_argument("book", nargs="?")
    a.add_argument("image", nargs="?")
    a.add_argument("--gui", action="store_true", help="pick book and image in dialogs")
    a.add_argument("--trim", type=float, default=0.05,
                   help="fraction trimmed from each end per channel (default 0.05)")
    args = ap.parse_args()
    if args.gui:
        args.book = args.book or hm.gui_pick("Select the data book (.xlsx)")
        if args.cmd == "add-image":
            args.image = args.image or hm.gui_pick("Select the image (png/jpg/tif)", kind="image")
    if not args.book or (args.cmd == "add-image" and not args.image):
        ap.error("missing file path (pass it or use --gui)")
    if args.cmd == "fill":
        cmd_fill(args.book, args.out)
    elif args.cmd == "add-image":
        cmd_add_image(args.book, args.image, args.trim)


# ---------------------------------------------------------------- example runs
# (Anaconda Prompt, from the repo folder)
#   conda activate ana
#   python databook.py fill data\example_book.xlsx
#   python databook.py fill data\example_book.xlsx --out data\book_filled.xlsx
#   python databook.py add-image data\my_book.xlsx images\flake01.tif
#   python databook.py fill --gui
#   python databook.py add-image --gui          (pick book, then image)
#   python databook.py -h
#
# In Spyder / IPython (from the repo folder):
#   %run databook.py fill data/example_book.xlsx --out data/book_filled.xlsx
#   runfile("databook.py", args="add-image --gui")
#
# From Python:
#   import databook as db, heightmodel as hm
#   db.cmd_fill("data/example_book.xlsx", out="data/book_filled.xlsx")
#   img = db.load_image("images/flake01.tif")
#   rgb, npx = db.region_color(img, [(100, 120), (180, 120), (180, 200), (100, 200)])
#   print(rgb, hm.rgb_to_hsv(*rgb))                       # trimmed-mean color in the polygon

if __name__ == "__main__":
    main()
