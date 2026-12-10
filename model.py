"""Fit, compare and apply height models built from the data book.

    python model.py BOOK.xlsx [--model intensity|three-channels|both] [--predict NEW.xlsx]

Models (--model, default intensity):
  intensity       thickness = c0 + c1 C + c2 C^2, C = combined intensity
                  contrast (default I = (R+G+B)/3, see --intensity)
  three-channels  C_c = a_c + b_c d for R, G, B, inverted by weighted LSQ
  both            fit both and compare them

Steps (all but the fit are optional):
  1. read the book (missing RGB/HSV filled in memory), fit, print leave-one-out
     error and 95 % CI coverage
  2. --predict NEW.xlsx : same layout as the book with thickness blank; writes
     NEW_predicted.xlsx with the thickness column filled (first model listed
     above that was fitted) and height + 95 % CI columns for each model
  3. new flakes, plotted with the fit:
       --image IMG [IMG ...] : outline flake + substrate in each image
       prompt: type colors by hand, or open an image   (skip: --no-prompt)
  4. save fitted parameters to JSON                   (skip: --no-save)
  5. plots, saved as PNG and shown                    (skip: --no-plot / --no-show)
"""
import argparse
from pathlib import Path

import numpy as np
import pandas as pd

import heightmodel as hm


# ---------------------------------------------------------------- helpers
def predict_all(models, df, level):
    out = []
    for key, m in models.items():
        p = m.predict(df, level)
        p.columns = [f"{c}_{key}" for c in ("h_nm", "lo_nm", "hi_nm")]
        lo, hi = m.h_range_
        p[f"extrap_{key}"] = (p[f"h_nm_{key}"] < lo) | (p[f"h_nm_{key}"] > hi)
        out.append(p)
    out = pd.concat(out, axis=1)
    out.attrs["keys"] = list(models)
    return out


def print_pred(df, pred):
    for i in pred.index:
        lab = df.at[i, "comment"] or f"row {i + 2}"
        s = "  ".join(f"{k.replace('_', ' ')}: {pred.at[i, f'h_nm_{k}']:5.2f} nm "
                      f"[{pred.at[i, f'lo_nm_{k}']:.2f}, {pred.at[i, f'hi_nm_{k}']:.2f}]"
                      + (" (outside calibration range)" if pred.at[i, f"extrap_{k}"] else "")
                      for k in pred.attrs["keys"])
        print(f"  {lab:30s} {s}")


def ask_color(obj):
    while True:
        s = input(f"  {obj} color, 'R G B' or 'hsv H S V': ").strip().lower()
        try:
            if s.startswith("hsv"):
                h, sat, v = map(float, s[3:].replace(",", " ").split())
                return list(hm.hsv_to_rgb(h, sat, v)) + [h, sat, v]
            r, g, b = map(float, s.replace(",", " ").split())
            return [r, g, b] + list(hm.rgb_to_hsv(r, g, b))
        except ValueError:
            print("  expected three numbers")


def predict_row(models, row, level):
    """Predict one book-layout row, print it, return df + predictions."""
    df = hm.add_contrast(hm.fill_colors(pd.DataFrame([row], columns=hm.COLS)))
    pred = predict_all(models, df, level)
    print_pred(df, pred)
    return pd.concat([df, pred], axis=1)


def image_entries(models, image, level, trim=0.05):
    """Outline flake, then substrate in an image (as in databook.py add-image)
    and predict; repeat for more flakes in the same image."""
    import databook as db
    name = Path(image).name
    img = db.load_image(image)
    rows, k = [], 1
    while True:
        print(f"\n{name}: outline the flake, then the substrate")
        rgb = db.pick_flake(img, name, trim)
        if rgb is not None:
            comment = (input(f"  comment (blank = '{name} #{k}'): ").strip()
                       or f"{name} #{k}")
            rows.append(predict_row(models, db.color_row(rgb, comment=comment), level))
            k += 1
        if (input("another flake in this image? [y/N] ").strip().lower() or "n")[0] != "y":
            return rows


def prompt_entries(models, level, trim=0.05):
    rows = []
    while True:
        s = input("\nNew flake: [t]ype colors, [i]mage, Enter = done: ").strip().lower()
        if not s:
            return rows
        if s[0] == "t":
            row = [np.nan] + ask_color("sample") + ask_color("substrate")
            row.append(input("  comment (optional): ").strip())
            rows.append(predict_row(models, row, level))
        elif s[0] == "i":
            path = (input("  image path (blank = file dialog): ").strip().strip('"')
                    or hm.gui_pick("Select the image (png/jpg/tif)", kind="image"))
            if not path:
                continue
            try:
                rows += image_entries(models, path, level, trim)
            except (OSError, ValueError) as e:
                print(f"  could not use {path}: {e}")


# ---------------------------------------------------------------- plots
def plot_all(book_df, models, loos, new_df, new_pred, level, figdir, show):
    import matplotlib.pyplot as plt
    cal = book_df.dropna(subset=["thickness_nm"])
    lv = f"{level:.0%}"
    figs = {}

    def err(k, h):
        return [h - new_pred[f"lo_nm_{k}"], new_pred[f"hi_nm_{k}"] - h]

    if "intensity" in models:              # thickness vs intensity contrast
        m = models["intensity"]
        f, ax = plt.subplots(figsize=(6, 4.5))
        x = m.features[0]
        span = cal[x].max() - cal[x].min()
        xg = pd.DataFrame({x: np.linspace(cal[x].min() - 0.1 * span,
                                          cal[x].max() + 0.1 * span, 200)})
        pg = m.predict(xg, level)
        ax.fill_between(xg[x], pg.lo, pg.hi, color="0.85", label=f"{lv} prediction band")
        ax.plot(xg[x], pg.h, "k-", label="quadratic fit")
        ax.plot(cal[x], cal.thickness_nm, "o", label="data book")
        if new_df is not None:
            h = new_pred["h_nm_intensity"]
            ax.errorbar(new_df[x], h, yerr=err("intensity", h), fmt="s",
                        color="tab:red", capsize=3, label="new (predicted)")
        ax.set(xlabel=f"intensity contrast {x}", ylabel="thickness (nm)",
               title="intensity model")
        ax.legend()
        figs["model_intensity"] = f

    if "three_channels" in models:         # forward lines per channel
        m = models["three_channels"]
        f, ax = plt.subplots(figsize=(6, 4.5))
        dg = np.linspace(0, cal.thickness_nm.max() * 1.1, 200)
        colors = {"C_R": "tab:red", "C_G": "tab:green", "C_B": "tab:blue"}
        for c in m.channels:
            col = colors.get(c, "k")
            y, lo, hi = m.forward(dg, c, level)
            ax.fill_between(dg, lo, hi, color=col, alpha=0.12)
            ax.plot(dg, y, "-", color=col)
            ax.plot(cal.thickness_nm, cal[c], "o", color=col, label=c)
            if new_df is not None:
                h = new_pred["h_nm_three_channels"]
                ax.errorbar(h, new_df[c], xerr=err("three_channels", h), fmt="s",
                            mfc="white", color=col, capsize=3)
        ax.set(xlabel="thickness (nm)", ylabel="contrast",
               title=f"three-channel model\nlines: fit ± {lv} band; "
                     "open squares: new flakes at predicted d")
        ax.legend()
        figs["model_three_channels"] = f

    ok = {k: v for k, v in loos.items() if v[0] is not None}
    if ok:                                 # parity, leave-one-out
        f, axs = plt.subplots(1, len(ok), figsize=(5 * len(ok), 4.3), squeeze=False)
        lim = [min(0, *(l.lo.min() for l, _ in ok.values())),
               max(*(l.hi.max() for l, _ in ok.values()), cal.thickness_nm.max()) * 1.05]
        for ax, (k, (l, s)) in zip(axs[0], ok.items()):
            ax.errorbar(l.thickness_nm, l.h, yerr=[l.h - l.lo, l.hi - l.h], fmt="o", capsize=2)
            ax.plot(lim, lim, "k--", lw=1)
            ax.set(xlim=lim, ylim=lim, xlabel="AFM thickness (nm)",
                   title=f"{models[k].name}\nLOO RMSE {s['RMSE_LOO_nm']:.2f} nm, "
                         f"coverage {s['CI_coverage_LOO']:.0%}")
        axs[0, 0].set_ylabel(f"leave-one-out prediction ± {lv} (nm)")
        figs["parity_LOO"] = f

    if new_df is not None and len(new_df):  # new predictions
        f, ax = plt.subplots(figsize=(7, 0.5 * len(new_df) + 1.2))
        y = np.arange(len(new_df))
        sty = {"intensity": ("tab:purple", -0.12), "three_channels": ("tab:orange", 0.12)}
        for k in models:
            col, dy = sty[k]
            h = new_pred[f"h_nm_{k}"]
            ax.errorbar(h, y + (dy if len(models) > 1 else 0), xerr=err(k, h), fmt="o",
                        color=col, capsize=3, label=models[k].name)
        labels = [c or f"row {i + 2}" for i, c in zip(new_df.index, new_df.comment)]
        ax.set_yticks(y, labels)
        ax.invert_yaxis()
        ax.set(xlabel=f"predicted thickness ± {lv} (nm)")
        ax.legend(fontsize=8)
        figs["predictions"] = f

    figdir.mkdir(parents=True, exist_ok=True)
    for name, f in figs.items():
        f.tight_layout()
        f.savefig(figdir / f"{name}.png", dpi=150)
    print(f"figures -> {figdir}/")
    if show:
        plt.show()


# ---------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("book", nargs="?", help="data book (omit with --gui)")
    ap.add_argument("--gui", action="store_true",
                    help="pick the book (and optionally a file to predict) in a dialog")
    ap.add_argument("--model", default="intensity",
                    choices=["intensity", "three-channels", "both"])
    ap.add_argument("--predict", metavar="NEW.xlsx", help="file of flakes without height")
    ap.add_argument("--out", help="prediction output (default NEW_predicted.xlsx)")
    ap.add_argument("--intensity", default="C_I", choices=["C_I", "C_L", "C_V"],
                    help="intensity model input: C_I (R+G+B)/3 (default), "
                         "C_L luminance, C_V HSV value")
    ap.add_argument("--channels", nargs="+", default=["C_R", "C_G", "C_B"],
                    help="three-channel model channels (default C_R C_G C_B)")
    ap.add_argument("--level", type=float, default=0.95, help="interval level")
    ap.add_argument("--save", default=None, help="model JSON (default BOOK_model.json)")
    ap.add_argument("--no-save", action="store_true")
    ap.add_argument("--image", nargs="+", metavar="IMG",
                    help="image(s) to analyse: outline flake + substrate, as in "
                         "databook.py add-image")
    ap.add_argument("--trim", type=float, default=0.05,
                    help="image colors: fraction trimmed from each end (default 0.05)")
    ap.add_argument("--no-prompt", action="store_true",
                    help="skip the new-flake prompt (typed colors or image)")
    ap.add_argument("--no-plot", action="store_true")
    ap.add_argument("--no-show", action="store_true", help="save figures without showing")
    ap.add_argument("--figdir", default=None, help="default BOOK_figs/")
    args = ap.parse_args()
    if args.gui:
        args.book = args.book or hm.gui_pick("Select the data book (.xlsx)")
        if not args.predict:
            args.predict = hm.gui_pick("Select flakes to predict (.xlsx), cancel to skip") or None
    if not args.book:
        ap.error("no data book given (pass a path or use --gui)")
    book = Path(args.book)

    # 1. read + fit + compare
    df = hm.prepare(book)
    cal = df.dropna(subset=["thickness_nm"])
    print(f"{book.name}: {len(cal)} flakes with thickness "
          f"({cal.thickness_nm.min():.2f}-{cal.thickness_nm.max():.2f} nm)")
    models = {}
    if args.model in ("intensity", "both"):
        models["intensity"] = hm.QuadContrast([args.intensity]).fit(df)
    if args.model in ("three-channels", "both"):
        models["three_channels"] = hm.LinearForward(args.channels).fit(df)
    loos = {k: hm.loocv(m, df, args.level) for k, m in models.items()}
    print(pd.DataFrame([s for _, s in loos.values()]).round(3).to_string(index=False))
    if "intensity" in models:
        m = models["intensity"]
        print("intensity: h = " + " + ".join(
            f"{v:.3g}*{k}" if k != "b0" else f"{v:.3g}" for k, v in m.params()["coef"].items())
            + f"   (residual s = {m.s_:.2f} nm, {m.n_ - m.p_} dof)")
    if "three_channels" in models:
        m = models["three_channels"]
        for c in m.channels:
            print(f"three channels: {c} = {m.a_[c]:.4f} + {m.b_[c]:.4f}*d   (s = {m.s_[c]:.4f})")

    # 2. predict a file
    new_df = new_pred = None
    if args.predict:
        new_df = hm.prepare(args.predict)
        new_pred = predict_all(models, new_df, args.level)
        print(f"\npredictions for {args.predict}:")
        print_pred(new_df, new_pred)
        out = args.out or str(Path(args.predict).with_name(
            Path(args.predict).stem + "_predicted.xlsx"))
        res = pd.concat([new_df[hm.COLS], new_pred], axis=1)
        res["thickness_nm"] = new_pred[f"h_nm_{next(iter(models))}"]
        header = list(pd.read_excel(args.predict, nrows=0).columns[:14])
        res.columns = header + list(res.columns[len(header):])
        res.to_excel(out, index=False)
        print(f"-> {out}  (thickness column = {models[next(iter(models))].name} model)")

    # 3. new flakes: --image files, then the prompt (typed colors or image)
    rows = []
    for image in args.image or []:
        rows += image_entries(models, image, args.level, args.trim)
    if not args.no_prompt:
        rows += prompt_entries(models, args.level, args.trim)
    if rows:                              # add these flakes to the plots
        typed = pd.concat(rows, ignore_index=True)
        pcols = [c for c in typed.columns
                 if c.startswith(("h_nm_", "lo_nm_", "hi_nm_", "extrap_"))]
        both = typed if new_df is None else pd.concat(
            [pd.concat([new_df, new_pred], axis=1), typed], ignore_index=True)
        new_df, new_pred = both.drop(columns=pcols), both[pcols]

    # 4. save
    if not args.no_save:
        path = args.save or str(book.with_name(book.stem + "_model.json"))
        hm.save_models(path, models.values(), book)
        print(f"model -> {path}")

    # 5. plots
    if not args.no_plot:
        figdir = Path(args.figdir or book.with_name(book.stem + "_figs"))
        plot_all(df, models, loos, new_df, new_pred, args.level, figdir,
                 show=not args.no_show)


# ---------------------------------------------------------------- example runs
# (Anaconda Prompt, from the repo folder)
#   conda activate ana
#   python model.py data\example_book.xlsx
#   python model.py data\example_book.xlsx --model both --predict data\example_new.xlsx
#   python model.py data\example_book.xlsx --model three-channels --no-prompt --no-save
#   python model.py data\example_book.xlsx --intensity C_L --no-show
#   python model.py --gui                       (pick book, then new-entry file or cancel)
#   python model.py data\example_book.xlsx --image images\flake01.tif images\flake02.tif
#       (or answer 'i' at the "New flake" prompt to open an image)
#   python model.py -h
#
# In Spyder / IPython (from the repo folder):
#   %run model.py data/example_book.xlsx --model both --no-prompt
#   runfile("model.py", args="data/example_book.xlsx --predict data/example_new.xlsx")
#
# From Python, without the command line:
#   import heightmodel as hm
#   df = hm.prepare("data/example_book.xlsx")             # load + fill RGB/HSV + contrast
#   m_int = hm.QuadContrast(["C_I"]).fit(df)              # intensity model
#   m_3ch = hm.LinearForward(["C_R", "C_G", "C_B"]).fit(df)  # three-channel model
#   loo, summary = hm.loocv(m_3ch, df)                     # leave-one-out check
#   print(summary)
#   new = hm.prepare("data/example_new.xlsx")
#   print(m_3ch.predict(new))                              # columns h, lo, hi (nm)

if __name__ == "__main__":
    main()
