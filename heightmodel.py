"""Shared code: data book I/O, RGB<->HSV, optical contrast, height models.

Data book / new-entry layout (.xlsx, first worksheet, columns read by position,
header row kept as is):
    0      thickness (nm); blank in a new-entry file
    1-6    sample    R, G, B (0-255), H (0-359 deg), S, V (%)
    7-12   substrate R, G, B, H, S, V
    13     comment (optional)
Per object (sample / substrate) either the RGB or the HSV group may be blank.
"""
import colorsys
import json
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats

CH = ["R", "G", "B", "H", "S", "V"]
COLS = (["thickness_nm"] + [f"s_{c}" for c in CH] + [f"sub_{c}" for c in CH]
        + ["comment"])
HEADER = (["Thickness (nm)"] + [f"Sample {c}" for c in CH]
          + [f"Substrate {c}" for c in CH] + ["Comment"])


# ---------------------------------------------------------------- I/O + colors
def load_book(path):
    raw = pd.read_excel(path, sheet_name=0, header=0)
    if raw.shape[1] < 13:
        raise ValueError(f"{path}: expected >= 13 columns, got {raw.shape[1]}")
    df = raw.iloc[:, :14].copy()
    if df.shape[1] == 13:
        df["comment"] = ""
    df.columns = COLS
    for c in COLS[:-1]:
        df[c] = pd.to_numeric(df[c], errors="coerce")
    df["comment"] = df["comment"].fillna("").astype(str)
    return df.dropna(how="all", subset=COLS[1:-1])


def rgb_to_hsv(r, g, b):
    h, s, v = colorsys.rgb_to_hsv(r / 255, g / 255, b / 255)
    return h * 360, s * 100, v * 100


def hsv_to_rgb(h, s, v):
    r, g, b = colorsys.hsv_to_rgb((h % 360) / 360, s / 100, v / 100)
    return r * 255, g * 255, b * 255


def fill_colors(df):
    """Fill the missing RGB or HSV group of sample (s_) and substrate (sub_).

    Adds columns s_filled / sub_filled: 'RGB' or 'HSV' = group computed,
    '' = both given. Raises if a row has neither group.
    """
    df = df.copy()
    for p in ("s", "sub"):
        rgb = [f"{p}_{c}" for c in "RGB"]
        hsv = [f"{p}_{c}" for c in "HSV"]
        filled = []
        for i, row in df.iterrows():
            has_rgb, has_hsv = row[rgb].notna().all(), row[hsv].notna().all()
            if has_rgb and not has_hsv:
                df.loc[i, hsv] = rgb_to_hsv(*row[rgb])
                filled.append("HSV")
            elif has_hsv and not has_rgb:
                df.loc[i, rgb] = hsv_to_rgb(*row[hsv])
                filled.append("RGB")
            elif has_rgb and has_hsv:
                filled.append("")
            else:
                raise ValueError(f"row {i}: no complete RGB or HSV for '{p}'")
        df[f"{p}_filled"] = filled
    return df


def add_contrast(df):
    """Optical contrast C = (I_sub - I_sample) / I_sub (>0: flake darker).

    C_R, C_G, C_B per channel; combined intensities: C_I with I = (R+G+B)/3,
    C_L with luminance I = 0.299R + 0.587G + 0.114B, C_V with I = HSV value.
    """
    df = df.copy()
    for p in ("s", "sub"):
        df[f"{p}_I"] = df[[f"{p}_R", f"{p}_G", f"{p}_B"]].mean(axis=1)
        df[f"{p}_L"] = (0.299 * df[f"{p}_R"] + 0.587 * df[f"{p}_G"]
                        + 0.114 * df[f"{p}_B"])
    for c in "RGBVIL":
        df[f"C_{c}"] = (df[f"sub_{c}"] - df[f"s_{c}"]) / df[f"sub_{c}"]
    return df


def prepare(path):
    """load -> fill RGB/HSV -> add contrast."""
    return add_contrast(fill_colors(load_book(path)))


REPO = Path(__file__).resolve().parent
DATA_DIR = REPO / "data"                       # start folder for data books
LAST_DIR_FILE = REPO / "last_selected_dir.txt"  # last image folder


def gui_pick(title="Select file", kind="book"):
    """File picker for --gui (PyQt5 dialog, tkinter fallback). '' on cancel.

    kind='book'  : .xlsx, opens in the repo's data/ folder; nothing remembered.
    kind='image' : opens in the last image folder (LAST_DIR_FILE) and updates it.
    """
    image = kind == "image"
    start = DATA_DIR
    if image:
        try:
            last = LAST_DIR_FILE.read_text().strip()
            start = Path(last) if last and Path(last).is_dir() else start
        except OSError:
            pass
    if not start.is_dir():
        start = REPO
    filt = ("Images (*.png *.jpg *.jpeg *.tif *.tiff *.bmp)" if image
            else "Excel (*.xlsx)") + ";;All files (*)"
    try:
        from PyQt5.QtWidgets import QApplication, QFileDialog
        app = QApplication.instance() or QApplication([])   # noqa: F841 (keep alive)
        path, _ = QFileDialog.getOpenFileName(None, title, str(start), filt)
    except ImportError:
        import tkinter as tk
        from tkinter import filedialog
        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        path = filedialog.askopenfilename(title=title, initialdir=str(start))
        root.destroy()
    if path and image:
        try:
            LAST_DIR_FILE.write_text(str(Path(path).parent))
        except OSError as e:
            print(f"warning: could not save last image folder: {e}")
    return path or ""


def _t(level, dof):
    return stats.t.ppf(0.5 + level / 2, dof)


# ---------------------------------------------------------------- model A
class QuadContrast:
    """'intensity' model: thickness = c0 + c1 C + c2 C^2, OLS.

    C = combined intensity contrast, default C_I (I = (R+G+B)/3); C_L
    (luminance) or C_V also available. Accepts several features (each gets its
    own polynomial terms) but with 5-20 flakes keep it to one. 95 % interval = OLS
    prediction interval for a new flake, t_{n-p} s sqrt(1 + x0 (X'X)^-1 x0').
    """
    name = "intensity"

    def __init__(self, features=("C_I",), degree=2):
        self.features, self.degree = list(features), degree

    def _X(self, df):
        x = df[self.features].to_numpy(float)
        return np.column_stack([np.ones(len(x))] + [x[:, k] ** d
                               for k in range(x.shape[1])
                               for d in range(1, self.degree + 1)])

    def fit(self, df):
        d = df.dropna(subset=["thickness_nm"] + self.features)
        X, y = self._X(d), d["thickness_nm"].to_numpy(float)
        n, p = X.shape
        if n <= p:
            raise ValueError(f"intensity model: {n} flakes for {p} parameters")
        self.coef_ = np.linalg.lstsq(X, y, rcond=None)[0]
        r = y - X @ self.coef_
        self.n_, self.p_ = n, p
        self.s_ = np.sqrt(r @ r / (n - p))
        self.XtX_inv_ = np.linalg.pinv(X.T @ X)
        self.h_range_ = (y.min(), y.max())
        return self

    def predict(self, df, level=0.95):
        X = self._X(df)
        h = X @ self.coef_
        lev = np.einsum("ij,jk,ik->i", X, self.XtX_inv_, X)
        half = _t(level, self.n_ - self.p_) * self.s_ * np.sqrt(1 + lev)
        return pd.DataFrame({"h": h, "lo": h - half, "hi": h + half},
                            index=df.index)

    def params(self):
        names = ["b0"] + [f"{f}^{d}" for f in self.features
                          for d in range(1, self.degree + 1)]
        return {"model": "QuadContrast", "features": self.features,
                "degree": self.degree, "coef": dict(zip(names, self.coef_)),
                "s_nm": self.s_, "n": self.n_, "XtX_inv": self.XtX_inv_.tolist()}

    def clone(self):
        return QuadContrast(self.features, self.degree)


# ---------------------------------------------------------------- model B
class LinearForward:
    """'three channels' model: per channel C_c = a_c + b_c d, fitted by OLS.

    For a new flake with contrasts y_c the thickness is the weighted
    least-squares inverse
        d = sum_c w_c b_c (y_c - a_c) / sum_c w_c b_c^2,
        w_c = 1 / (s_c^2 (1 + 1/n + (d - dbar)^2 / Sxx))     (iterated)
    i.e. each channel's residual scatter s_c plus the uncertainty of its fitted
    line at d. 95 % interval: d +/- t_{n-2} / sqrt(sum_c w_c b_c^2).
    Channel noises are treated as independent (they are likely correlated in
    practice, which makes this interval somewhat optimistic for >1 channel).
    """
    name = "three channels"

    def __init__(self, channels=("C_R", "C_G", "C_B")):
        self.channels = list(channels)

    def fit(self, df):
        d = df.dropna(subset=["thickness_nm"] + self.channels)
        x = d["thickness_nm"].to_numpy(float)
        n = len(x)
        if n <= 2:
            raise ValueError(f"three-channel model: {n} flakes, need >= 3")
        self.n_, self.xbar_ = n, x.mean()
        self.Sxx_ = np.sum((x - x.mean()) ** 2)
        self.a_, self.b_, self.s_ = {}, {}, {}
        for c in self.channels:
            y = d[c].to_numpy(float)
            b, a = np.polyfit(x, y, 1)
            r = y - a - b * x
            self.a_[c], self.b_[c] = a, b
            self.s_[c] = np.sqrt(r @ r / (n - 2))
        self.h_range_ = (x.min(), x.max())
        return self

    def forward(self, d, c, level=0.95):
        """Fitted contrast of channel c at thickness d, with 95 % prediction band."""
        d = np.asarray(d, float)
        y = self.a_[c] + self.b_[c] * d
        half = _t(level, self.n_ - 2) * self.s_[c] * np.sqrt(
            1 + 1 / self.n_ + (d - self.xbar_) ** 2 / self.Sxx_)
        return y, y - half, y + half

    def _invert(self, y):
        a = np.array([self.a_[c] for c in self.channels])
        b = np.array([self.b_[c] for c in self.channels])
        s2 = np.array([self.s_[c] for c in self.channels]) ** 2
        d = self.xbar_
        for _ in range(50):
            w = 1 / (s2 * (1 + 1 / self.n_ + (d - self.xbar_) ** 2 / self.Sxx_))
            d_new = np.sum(w * b * (y - a)) / np.sum(w * b * b)
            if abs(d_new - d) < 1e-9:
                break
            d = d_new
        return d_new, 1 / np.sqrt(np.sum(w * b * b))

    def predict(self, df, level=0.95):
        t = _t(level, self.n_ - 2)
        out = [self._invert(r) for r in df[self.channels].to_numpy(float)]
        h = np.array([o[0] for o in out])
        se = np.array([o[1] for o in out])
        return pd.DataFrame({"h": h, "lo": h - t * se, "hi": h + t * se},
                            index=df.index)

    def params(self):
        return {"model": "LinearForward", "channels": self.channels, "n": self.n_,
                "dbar_nm": self.xbar_, "Sxx_nm2": self.Sxx_,
                "a": self.a_, "b_per_nm": self.b_, "s": self.s_}

    def clone(self):
        return LinearForward(self.channels)


# ---------------------------------------------------------------- evaluation
def loocv(model, df, level=0.95):
    """Leave-one-out predictions on the calibration rows + summary dict."""
    cols = getattr(model, "features", None) or model.channels
    d = df.dropna(subset=["thickness_nm"] + cols)
    try:
        out = pd.concat([model.clone().fit(d.drop(index=i)).predict(d.loc[[i]], level)
                         for i in d.index])
    except ValueError as e:              # too few flakes to leave one out
        print(f"  LOO skipped for {model.name}: {e}")
        return None, {"model": model.name, "inputs": "+".join(cols), "n": len(d),
                      "RMSE_LOO_nm": np.nan, "MAE_LOO_nm": np.nan,
                      "CI_coverage_LOO": np.nan}
    out["thickness_nm"] = d["thickness_nm"]
    err = out["h"] - out["thickness_nm"]
    cover = ((out.thickness_nm >= out.lo) & (out.thickness_nm <= out.hi)).mean()
    return out, {"model": model.name, "inputs": "+".join(cols), "n": len(d),
                 "RMSE_LOO_nm": float(np.sqrt(np.mean(err ** 2))),
                 "MAE_LOO_nm": float(np.mean(np.abs(err))),
                 "CI_coverage_LOO": float(cover)}


def save_models(path, models, book):
    """Save fitted parameters as JSON (plain, easy to change later)."""
    def conv(o):
        if isinstance(o, dict):
            return {k: conv(v) for k, v in o.items()}
        if isinstance(o, (list, tuple)):
            return [conv(v) for v in o]
        return float(o) if isinstance(o, (np.floating, np.integer)) else o
    with open(path, "w") as f:
        json.dump({"book": str(book), "models": [conv(m.params()) for m in models]},
                  f, indent=2)


# ---------------------------------------------------------------- synthetic data
def make_synthetic(book_path, new_path=None, n_cal=12, n_new=5, seed=0):
    """Synthetic data book (+ optional new-entry file without heights).

    Contrast mildly sub-linear in thickness, 0.012 noise per channel, substrate
    intensity drifting between images. RGB or HSV groups randomly blanked.
    """
    rng = np.random.default_rng(seed)
    n = n_cal + n_new
    h = rng.uniform(0.7, 14.5, n)
    sub0 = np.array([140.0, 105.0, 175.0])
    slope = np.array([0.018, 0.034, 0.012])
    curv = np.array([-4e-4, -9e-4, -2e-4])
    sub = sub0 * rng.normal(1, 0.06, (n, 1)) + rng.normal(0, 2, (n, 3))
    C = slope * h[:, None] + curv * h[:, None] ** 2 + rng.normal(0, 0.012, (n, 3))
    smp = np.clip(np.round(sub * (1 - C)), 0, 255)
    sub = np.clip(np.round(sub), 0, 255)

    def hsv(a):
        return np.array([rgb_to_hsv(*r) for r in a]).round(1)

    df = pd.DataFrame(np.column_stack([np.round(h, 2), smp, hsv(smp), sub, hsv(sub)]),
                      columns=COLS[:-1])
    df["comment"] = [f"flake {i+1}" for i in range(n)]
    for p in ("s", "sub"):
        drop = rng.choice(["", "RGB", "HSV"], n, p=[0.4, 0.3, 0.3])
        for g in ("RGB", "HSV"):
            df.loc[drop == g, [f"{p}_{c}" for c in g]] = np.nan
    df.columns = HEADER
    df.iloc[:n_cal].to_excel(book_path, index=False)
    if new_path:
        new = df.iloc[n_cal:].copy()
        new.attrs["true_h"] = new.iloc[:, 0].to_numpy().copy()
        new.iloc[:, 0] = np.nan
        new.iloc[:, -1] = [f"new flake {i+1} (true {t:.2f} nm)"
                           for i, t in enumerate(new.attrs["true_h"])]
        new.to_excel(new_path, index=False)
