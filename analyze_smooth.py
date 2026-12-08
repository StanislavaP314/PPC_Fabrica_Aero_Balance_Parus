import argparse
import glob
import os
import sys

import numpy as np
import pandas as pd
import matplotlib.pyplot as plt

DATA_DIR = "data"
CH = ["x_plus", "x_minus", "y_plus", "y_minus"]

# ---------- КАЛИБРОВКА: отсчётов HX711 на 1 грамм ----------
K = {
    "x_plus": 1923.5,
    "x_minus": 1824.2,
    "y_plus": 1827.7,
    "y_minus": 1299.9,
}
KV = np.array([K[c] for c in CH])

# ---------- ЗНАКИ ОСЕЙ ----------
SIGN_X = +1
SIGN_Y = +1

# ---------- ПЛЕЧО (см. комментарий в analyze.py) ----------
ARM_CELL_CM = 17.0
ARM_SAIL_CM = 17.0
LEVER = ARM_CELL_CM / ARM_SAIL_CM

G = 9.80665  # м/с^2, для перевода грамм-силы в ньютоны


def newest(prefix):
    files = [f for f in glob.glob(os.path.join(DATA_DIR, prefix + "_*.csv"))
             if not f.endswith("_stopped.csv")]
    if not files:
        sys.exit(f"В папке {DATA_DIR} нет файлов {prefix}_*.csv")
    return max(files, key=os.path.getmtime)


def expand(patterns):
    """Раскрывает маски вроде data/w_2026-12-06_18-*.csv (cmd и PowerShell этого не делают сами)."""
    out = []
    for p in patterns:
        found = sorted(glob.glob(p))
        out += found if found else [p]
    for f in out:
        if not os.path.exists(f):
            sys.exit(f"Файл не найден: {f}")
    return out


def trimmed_mean(x, frac):
    """Среднее без доли frac самых малых и самых больших значений."""
    x = np.sort(x)
    k = int(len(x) * frac)
    if len(x) - 2 * k < 1:
        return x.mean()
    return x[k:len(x) - k].mean()


def file_stats(path, skip_s, trim_frac, block_s):
    """По одному файлу: {(угол, dir): (средние по 4 каналам, ошибка среднего)} в отсчётах."""
    df = pd.read_csv(path)
    out = {}
    for (ang, d), g in df.groupby(["angle", "dir"]):
        g = g.sort_values("t_ms")
        g = g[g["t_ms"] - g["t_ms"].min() >= skip_s * 1000]
        if len(g) < 5:
            continue
        mean = np.array([trimmed_mean(g[c].to_numpy(float), trim_frac) for c in CH])

        # ошибка среднего по блокам (соседние отсчёты не независимы)
        blk = ((g["t_ms"] - g["t_ms"].min()) // (block_s * 1000)).astype(int)
        cnt = g.groupby(blk).size()
        bm = g[CH].groupby(blk).mean()
        bm = bm[cnt >= 0.5 * cnt.max()]
        if len(bm) >= 3:
            sem = bm.std(ddof=1).to_numpy() / np.sqrt(len(bm))
        else:
            sem = g[CH].std(ddof=1).to_numpy() / np.sqrt(len(g))
        out[(int(ang), int(d))] = (mean, sem)
    return out


def combine(paths, **kw):
    """Объединяет несколько прогонов: среднее по прогонам, ошибка по разбросу между ними."""
    per_file = [file_stats(p, **kw) for p in paths]
    keys = sorted(set().union(*[s.keys() for s in per_file]))
    out = {}
    for k in keys:
        items = [s[k] for s in per_file if k in s]
        means = np.array([m for m, _ in items])
        if len(items) >= 2:
            out[k] = (means.mean(axis=0), means.std(axis=0, ddof=1) / np.sqrt(len(items)))
        else:
            out[k] = items[0]
    return out


def adjust_bg(bg, mode, sigma):
    """Способ вычитания фона.
    branch - свой фон для каждого угла и каждой ветки (как раньше);
    common - среднее двух веток при одном угле, сглаженное по углу (sigma, градусы);
    const  - одно число на канал (среднее по всем углам и веткам).
    Фон без ветра сам имеет разброс и гистерезис, поэтому вариант branch переносит их в результат."""
    if mode == "branch":
        return bg
    keys = sorted(bg)
    if mode == "const":
        m = np.mean([bg[k][0] for k in keys], axis=0)
        return {k: (m, bg[k][1]) for k in keys}
    angles = sorted({k[0] for k in keys})
    avg = np.array([np.mean([bg[(a, d)][0] for d in (+1, -1) if (a, d) in bg], axis=0) for a in angles])
    xs = np.array(angles, float)
    sm = {a: np.array([local_linear(xs, avg[:, j], np.array([float(a)]), sigma)[0] for j in range(4)])
          for a in angles}
    return {k: (sm[k[0]], bg[k][1]) for k in keys}


def compute_forces(bg, wind):
    keys = sorted(k for k in wind if k in bg)
    missing = sorted(k for k in wind if k not in bg)
    if missing:
        print("Нет фона для точек (пропущены):", missing)
    if not keys:
        sys.exit("У фона и ветра нет ни одной общей точки: проверь, что файлы относятся к одному и тому же проходу.")
    rows = []
    for k in keys:
        mw, sw = wind[k]
        mb, sb = bg[k]
        g = (mw - mb) / KV                       # отсчёты -> граммы
        s = np.sqrt(sw ** 2 + sb ** 2) / KV
        fx = SIGN_X * (g[0] - g[1]) * LEVER
        fy = SIGN_Y * (g[2] - g[3]) * LEVER
        sx = np.hypot(s[0], s[1]) * LEVER
        sy = np.hypot(s[2], s[3]) * LEVER
        rows.append((k[0], k[1], fx, fy, sx, sy))
    df = pd.DataFrame(rows, columns=["angle", "dir", "fx", "fy", "sx", "sy"])
    df["f"] = np.hypot(df["fx"], df["fy"])
    with np.errstate(invalid="ignore", divide="ignore"):
        sf = np.hypot(df["fx"] * df["sx"], df["fy"] * df["sy"]) / df["f"]
    df["sf"] = np.where(df["f"] > 0, sf, np.hypot(df["sx"], df["sy"]))
    return df.sort_values(["dir", "angle"], ascending=[False, True]).reset_index(drop=True)


def local_linear(x, y, x_eval, sigma):
    """Локальная линейная регрессия с гауссовым весом по углу (без scipy).
    Значения вне диапазона углов x не вычисляются (NaN)."""
    out = np.full(len(x_eval), np.nan)
    for i, x0 in enumerate(x_eval):
        if x0 < x.min() - 1e-9 or x0 > x.max() + 1e-9:
            continue
        w = np.exp(-0.5 * ((x - x0) / sigma) ** 2)
        A = np.vstack([np.ones_like(x), x - x0]).T
        Aw = A * w[:, None]
        try:
            out[i] = np.linalg.solve(A.T @ Aw, Aw.T @ y)[0]
        except np.linalg.LinAlgError:
            out[i] = np.average(y, weights=w) if w.sum() > 0 else np.nan
    return out


def smooth(sub, col, x_eval, sigma):
    if sigma <= 0 or len(sub) < 3:
        return np.full(len(x_eval), np.nan)
    return local_linear(sub["angle"].to_numpy(float), sub[col].to_numpy(float), x_eval, sigma)


def merge(a, b):
    """Среднее двух кривых там, где определены обе (на краях, где есть только одна ветка, NaN)."""
    both = np.isfinite(a) & np.isfinite(b)
    return np.where(both, (a + b) / 2, np.nan)


def draw(ax, df, col, err, curves, mid, grid, sigma, ylabel):
    styles = ((+1, "tab:blue", "o", "-", "угол растёт ↑"),
              (-1, "tab:orange", "s", "--", "угол убывает ↓"))
    for d, color, marker, ls, name in styles:
        sub = df[df["dir"] == d].sort_values("angle")
        if sigma > 0:
            ax.errorbar(sub["angle"], sub[col], yerr=sub[err], fmt=marker, ms=3.5,
                        alpha=0.4, color=color, capsize=2)
            ax.plot(grid, curves[d][col], ls, color=color, lw=2, label=name + " (сглаж.)")
        else:
            ax.errorbar(sub["angle"], sub[col], yerr=sub[err], fmt=marker + ls,
                        color=color, capsize=3, label=name)
    if sigma > 0:
        ax.fill_between(grid, curves[+1][col], curves[-1][col], color="gray", alpha=0.18,
                        label="расхождение веток")
        ax.plot(grid, mid[col], "-", color="black", lw=2.5, label="среднее ↑ и ↓")
    ax.set_ylabel(ylabel)
    ax.grid(True, alpha=0.3)
    ax.legend(fontsize=8)


def main():
    p = argparse.ArgumentParser(description="Обработка проходов аэродинамических весов")
    p.add_argument("--bg", nargs="+", help="файлы фона c_*.csv (можно несколько прогонов)")
    p.add_argument("--wind", nargs="+", help="файлы ветра w_*.csv (можно несколько прогонов)")
    p.add_argument("--smooth", type=float, default=3.0,
                   help="ширина сглаживания по углу в градусах (сигма ядра), 0 - выключить; по умолчанию 3")
    p.add_argument("--skip", type=float, default=0.5,
                   help="сколько секунд в начале каждого окна отбросить; по умолчанию 0.5")
    p.add_argument("--trim", type=float, default=0.1,
                   help="доля крайних отсчётов, отбрасываемых при усреднении; по умолчанию 0.1")
    p.add_argument("--block", type=float, default=1.0,
                   help="длина блока для оценки ошибки, секунды; по умолчанию 1")
    p.add_argument("--bg-mode", choices=["branch", "common", "const"], default="branch",
                   help="фон: branch - свой для угла и ветки (по умолчанию), common - среднее веток, сглаженное по "
                        "углу, const - одно число на канал")
    p.add_argument("--bg-smooth", type=float, default=3.0,
                   help="ширина сглаживания фона по углу (для --bg-mode common), градусы; по умолчанию 3")
    args = p.parse_args()

    bg_paths = expand(args.bg) if args.bg else [newest("c")]
    wind_paths = expand(args.wind) if args.wind else [newest("w")]
    sigma = args.smooth
    print("Фон:   ", ", ".join(bg_paths))
    print("Ветер: ", ", ".join(wind_paths))
    print(f"Коэффициент плеча: {LEVER:.3f}; сглаживание: {sigma:g}°; "
          f"пропуск {args.skip:g} с; усечение {args.trim:g}")

    kw = dict(skip_s=args.skip, trim_frac=args.trim, block_s=args.block)
    bg_stats = adjust_bg(combine(bg_paths, **kw), args.bg_mode, args.bg_smooth)
    print(f"Фон: режим {args.bg_mode}" + (f", сглаживание {args.bg_smooth:g}°" if args.bg_mode == "common" else ""))
    df = compute_forces(bg_stats, combine(wind_paths, **kw))

    grid = np.arange(df["angle"].min(), df["angle"].max() + 0.5, 0.5)
    curves = {}
    for d in (+1, -1):
        sub = df[df["dir"] == d].sort_values("angle")
        curves[d] = {c: smooth(sub, c, grid, sigma) for c in ("fx", "fy")}
        curves[d]["f"] = np.hypot(curves[d]["fx"], curves[d]["fy"])
    mid = {c: merge(curves[+1][c], curves[-1][c]) for c in ("fx", "fy")}
    mid["f"] = np.hypot(mid["fx"], mid["fy"])

    # сглаженные значения в измеренных углах, для таблицы
    for c in ("fx", "fy"):
        df[c + "_smooth"] = np.nan
        for d in (+1, -1):
            sub = df[df["dir"] == d]
            df.loc[sub.index, c + "_smooth"] = smooth(sub, c, sub["angle"].to_numpy(float), sigma)
    df["f_smooth"] = np.hypot(df["fx_smooth"], df["fy_smooth"])

    if sigma > 0:
        a, b = curves[+1]["f"], curves[-1]["f"]
        ok = np.isfinite(a) & np.isfinite(b)
        if ok.any():
            print(f"Среднее расхождение веток ↑ и ↓ (по сглаженным кривым): "
                  f"{np.abs(a[ok] - b[ok]).mean():.1f} гс при средней силе {mid['f'][ok].mean():.1f} гс")

    # ---- сохранение таблицы ----
    name = os.path.basename(wind_paths[0])[2:-4]
    stem = os.path.join(DATA_DIR, "results_" + name + (f"_x{len(wind_paths)}" if len(wind_paths) > 1 else "")
                        + "_smooth")
    out = pd.DataFrame({
        "angle": df["angle"], "dir": df["dir"],
        "fx_g": df["fx"], "fy_g": df["fy"], "fx_err_g": df["sx"], "fy_err_g": df["sy"],
        "f_g": df["f"], "f_err_g": df["sf"], "f_N": df["f"] * G / 1000.0,
        "fx_smooth_g": df["fx_smooth"], "fy_smooth_g": df["fy_smooth"], "f_smooth_g": df["f_smooth"],
    })
    out.to_csv(stem + ".csv", index=False, float_format="%.4f")

    # ---- график 1: суммарная тяга ----
    title = (f"Суммарная тяга паруса от угла поворота "
             f"(прогонов: фон {len(bg_paths)}, ветер {len(wind_paths)})")
    fig1, ax = plt.subplots(figsize=(8.5, 5.2))
    draw(ax, df, "f", "sf", curves, mid, grid, sigma, "Суммарная тяга F, гс")
    ax.set_xlabel("Угол сервопривода, °")
    ax.set_title(title, fontsize=11)
    fig1.tight_layout()
    fig1.savefig(stem + "_F.png", dpi=200)

    # ---- график 2: компоненты ----
    fig2, axs = plt.subplots(2, 1, figsize=(8.5, 7.5), sharex=True)
    draw(axs[0], df, "fx", "sx", curves, mid, grid, sigma, "Fx, гс")
    draw(axs[1], df, "fy", "sy", curves, mid, grid, sigma, "Fy, гс")
    axs[1].set_xlabel("Угол сервопривода, °")
    axs[0].set_title("Компоненты силы (ось Y вдоль потока)", fontsize=11)
    fig2.tight_layout()
    fig2.savefig(stem + "_XY.png", dpi=200)

    print("Сохранено:")
    print("  ", stem + ".csv")
    print("  ", stem + "_F.png")
    print("  ", stem + "_XY.png")
    plt.show()


if __name__ == "__main__":
    main()