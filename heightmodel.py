"""Optical-contrast -> AFM height model for thin exfoliated 2D flakes.

Input layout (.xlsx, one worksheet, columns read by position, headers ignored):
    0      thickness (nm), blank for entries to be predicted
    1-6    sample    R, G, B (0-255), H (0-359 deg), S, V (%)
    7-12   substrate R, G, B, H, S, V
    13     comment (optional, free text)
Per object (sample / substrate) either the RGB or the HSV group may be blank.
"""
import colorsys

import numpy as np
import pandas as pd
from scipy import stats

CH = ["R", "G", "B", "H", "S", "V"]
COLS = (["thickness_nm"] + [f"s_{c}" for c in CH] + [f"sub_{c}" for c in CH]
        + ["comment"])


# ---------------------------------------------------------------- I/O + colors
def load_xlsx(path):
    raw = pd.read_excel(path, sheet_name=0, header=0)
    if raw.shape[1] < 13:
        raise ValueError(f"expected >= 13 columns, got {raw.shape[1]}")
    df = raw.iloc[:, :14].copy()
    if df.shape[1] == 13:
        df["comment"] = ""
    df.columns = COLS
    for c in COLS[:-1]:
        df[c] = pd.to_numeric(df[c], errors="coerce")
    df["comment"] = df["comment"].fillna("").astype(str)
    return df


def _rgb_to_hsv(r, g, b):
    h, s, v = colorsys.rgb_to_hsv(r / 255, g / 255, b / 255)
    return h * 360, s * 100, v * 100


def _hsv_to_rgb(h, s, v):
    r, g, b = colorsys.hsv_to_rgb((h % 360) / 360, s / 100, v / 100)
    return r * 255, g * 255, b * 255


def fill_colors(df):
    """Fill the missing RGB or HSV group for sample (s_) and substrate (sub_).

    Adds columns s_filled / sub_filled ('RGB' or 'HSV' = which group
    was computed, '' = both given). Raises if a row has neither group.
    """
    df = df.copy()
    for p in ("s", "sub"):
        rgb = [f"{p}_{c}" for c in "RGB"]
        hsv = [f"{p}_{c}" for c in "HSV"]
        filled = []
        for i, row in df.iterrows():
            has_rgb = row[rgb].notna().all()
            has_hsv = row[hsv].notna().all()
            if has_rgb and not has_hsv:
                df.loc[i, hsv] = _rgb_to_hsv(*row[rgb])
                filled.append("HSV")
            elif has_hsv and not has_rgb:
                df.loc[i, rgb] = _hsv_to_rgb(*row[hsv])
                filled.append("RGB")
            elif has_rgb and has_hsv:
                filled.append("")
            else:
                raise ValueError(f"row {i}: no complete RGB or HSV for '{p}'")
        df[f"{p}_filled"] = filled
    return df


def rgb_hsv_mismatch(df):
    """For rows where both groups were given, max |RGB - HSV->RGB| (0-255 units)."""
    out = {}
    for p in ("s", "sub"):
        m = df[f"{p}_filled"] == ""
        if not m.any():
            continue
        rgb = df.loc[m, [f"{p}_{c}" for c in "RGB"]].to_numpy(float)
        conv = np.array([_hsv_to_rgb(*r) for r in
                         df.loc[m, [f"{p}_{c}" for c in "HSV"]].to_numpy(float)])
        out[p] = pd.Series(np.abs(rgb - conv).max(axis=1), index=df.index[m])
    return out


def add_contrast(df):
    """Optical contrast per RGB channel, C = (I_sub - I_sample) / I_sub.

    Positive C = flake darker than substrate. Also the V-channel contrast and
    the plain differences dH, dS for reference.
    """
    df = df.copy()
    for c in "RGBV":
        df[f"C_{c}"] = (df[f"sub_{c}"] - df[f"s_{c}"]) / df[f"sub_{c}"]
    dh = (df["s_H"] - df["sub_H"] + 180) % 360 - 180  # wrapped hue shift
    df["dH"] = dh
    df["dS"] = df["s_S"] - df["sub_S"]
    return df


def prepare(path):
    """load -> fill RGB/HSV -> add contrast."""
    return add_contrast(fill_colors(load_xlsx(path)))


# ---------------------------------------------------------------- model
class ContrastOLS:
    """Thickness = b0 + sum_k sum_d b_kd * x_k^d  (ordinary least squares).

    Inverse calibration: thickness is regressed directly on contrast features.
    The 95 % interval is the OLS *prediction* interval for a new flake,
    t_{n-p} * s * sqrt(1 + x0^T (X^T X)^-1 x0), i.e. it includes the scatter of
    individual flakes about the calibration, not only the fit uncertainty.

    Swap in a different model by writing a class with the same fit / predict.
    """

    def __init__(self, features=("C_R", "C_G", "C_B"), degree=1):
        self.features = list(features)
        self.degree = degree

    def _X(self, df):
        x = df[self.features].to_numpy(float)
        cols = [np.ones(len(x))] + [x[:, k] ** d for k in range(x.shape[1])
                                    for d in range(1, self.degree + 1)]
        return np.column_stack(cols)

    def fit(self, df):
        d = df.dropna(subset=["thickness_nm"] + self.features)
        X, y = self._X(d), d["thickness_nm"].to_numpy(float)
        n, p = X.shape
        if n <= p:
            raise ValueError(f"{n} calibration points for {p} parameters")
        self.coef_, *_ = np.linalg.lstsq(X, y, rcond=None)
        resid = y - X @ self.coef_
        self.n_, self.p_ = n, p
        self.s_ = np.sqrt(resid @ resid / (n - p))
        self.XtX_inv_ = np.linalg.pinv(X.T @ X)
        self.r2_ = 1 - resid @ resid / np.sum((y - y.mean()) ** 2)
        return self

    def predict(self, df, level=0.95):
        X = self._X(df)
        h = X @ self.coef_
        lev = np.einsum("ij,jk,ik->i", X, self.XtX_inv_, X)
        t = stats.t.ppf(0.5 + level / 2, self.n_ - self.p_)
        half = t * self.s_ * np.sqrt(1 + lev)
        return pd.DataFrame({"h_pred": h,
                             "ci_lo": h - half,
                             "ci_hi": h + half,
                             "extrapolated": lev > 2 * self.p_ / self.n_},
                            index=df.index)

    def loocv(self, df, level=0.95):
        """Leave-one-out predictions on the calibration rows."""
        d = df.dropna(subset=["thickness_nm"] + self.features)
        rows = []
        for i in d.index:
            m = type(self)(self.features, self.degree).fit(d.drop(index=i))
            rows.append(m.predict(d.loc[[i]], level))
        out = pd.concat(rows)
        out["thickness_nm"] = d["thickness_nm"]
        err = out["h_pred"] - out["thickness_nm"]
        cover = ((out["thickness_nm"] >= out["ci_lo"])
                 & (out["thickness_nm"] <= out["ci_hi"])).mean()
        summary = {"features": "+".join(self.features), "degree": self.degree,
                   "n": len(d), "RMSE_LOO_nm": np.sqrt(np.mean(err ** 2)),
                   "MAE_LOO_nm": np.mean(np.abs(err)), "CI_coverage": cover}
        return out, summary

    def __repr__(self):
        return f"ContrastOLS(features={self.features}, degree={self.degree})"


def compare_models(df, candidates):
    """LOO-CV table for a list of (features, degree) candidates."""
    return pd.DataFrame([ContrastOLS(f, d).loocv(df)[1] for f, d in candidates]
                        ).sort_values("RMSE_LOO_nm").reset_index(drop=True)


# ---------------------------------------------------------------- synthetic data
def make_synthetic(path, n_cal=40, n_new=8, seed=0):
    """Write a synthetic input file (thin flakes, linear-ish contrast + noise).

    Substrate intensity drifts row to row (lamp/camera), contrast does not.
    RGB or HSV groups are randomly blanked to exercise fill_colors.
    """
    rng = np.random.default_rng(seed)
    n = n_cal + n_new
    h = rng.uniform(0.7, 14.5, n)
    sub0 = np.array([140.0, 105.0, 175.0])           # purple-ish SiO2/Si
    slope = np.array([0.018, 0.034, 0.012])           # contrast per nm
    curv = np.array([-4e-4, -9e-4, -2e-4])            # mild saturation
    sub = sub0 * rng.normal(1, 0.06, (n, 1)) + rng.normal(0, 2, (n, 3))
    C = slope * h[:, None] + curv * h[:, None] ** 2 + rng.normal(0, 0.012, (n, 3))
    smp = sub * (1 - C)
    sub, smp = np.clip(np.round(sub), 0, 255), np.clip(np.round(smp), 0, 255)

    def hsv(a):
        return np.array([_rgb_to_hsv(*r) for r in a]).round(1)

    rows = np.column_stack([np.round(h, 2), smp, hsv(smp), sub, hsv(sub)])
    df = pd.DataFrame(rows, columns=COLS[:-1])
    df["comment"] = [f"flake {i+1}" for i in range(n)]
    df.loc[n_cal:, "thickness_nm"] = np.nan            # entries to predict
    df.loc[n_cal:, "comment"] = [f"new flake {i+1}" for i in range(n_new)]
    for p in ("s", "sub"):
        drop = rng.choice(["", "RGB", "HSV"], n, p=[0.4, 0.3, 0.3])
        for g in ("RGB", "HSV"):
            df.loc[drop == g, [f"{p}_{c}" for c in g]] = np.nan
    header = (["Thickness (nm)"] + [f"Sample {c}" for c in CH]
              + [f"Substrate {c}" for c in CH] + ["Comment"])
    df.columns = header
    df.to_excel(path, index=False)
    return path
