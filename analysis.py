"""Satellite solar power: reproducible, standard-library-only analysis.
Run: python analysis.py --archive AD_Challenge.zip --out results
"""
import argparse
import bisect
import csv
import io
import itertools
import json
import math
import random
import statistics as st
import time
import xml.etree.ElementTree as ET
import zipfile
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

UTC = timezone.utc
WEATHER = ["P5", "SW_density", "SW_speed", "SW_temperature"]


def parse_time(s):
    if not isinstance(s, str):
        raise ValueError("Missing timestamp")
    return int(datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp())


def iso(t):
    return datetime.fromtimestamp(t, UTC).isoformat()


def mean(x):
    return sum(x) / len(x) if x else None


def quantile(x, p):
    a = sorted(x)
    if not a:
        return None
    q = (len(a) - 1) * p
    i = int(q)
    return a[i] + (a[min(i + 1, len(a) - 1)] - a[i]) * (q - i)


def number(s):
    try:
        x = float(s)
        return x if math.isfinite(x) else None
    except (ValueError, TypeError):
        return None


def read_weather(raw):
    z = zipfile.ZipFile(io.BytesIO(raw))
    ns = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    strings = []
    if "xl/sharedStrings.xml" in z.namelist():
        strings = ["".join(e.itertext()) for e in ET.fromstring(z.read("xl/sharedStrings.xml"))]
    rows = []
    with z.open("xl/worksheets/sheet1.xml") as f:
        for _, row in ET.iterparse(f, events=["end"]):
            if not row.tag.endswith("}row"):
                continue
            cells = []
            for c in row:
                v = c.findtext("m:v", namespaces=ns)
                ref = c.get("r", "")
                letters = "".join(ch for ch in ref if ch.isalpha())
                col = 0
                for ch in letters:
                    col = col*26+ord(ch.upper())-64
                if col < 1:
                    continue
                while len(cells) < col:
                    cells.append(None)
                cells[col-1] = strings[int(v)] if c.get("t") == "s" and v is not None else v
            rows.append(cells)
            row.clear()
    header = rows.pop(0)
    data, bad = {}, Counter()
    duplicates = 0
    for row in rows:
        try:
            t = parse_time(row[0])
        except (ValueError, TypeError, IndexError):
            bad["timestamp"] += 1
            continue
        if t in data:
            duplicates += 1
            continue
        values = {}
        for j, name in enumerate(header[1:], 1):
            v = number(row[j] if j < len(row) else None)
            nonnegative = j <= 15
            if v is None or v == -100000 or (nonnegative and v < 0):
                bad[name] += 1
                v = None
            values[name.split(" (")[0]] = v
        data[t] = values
    return data, {"rows": len(rows), "unique_times": len(data), "duplicates": duplicates,
                  "invalid_by_column": dict(bad), "columns": header}


def load_data(archive):
    with zipfile.ZipFile(archive) as z:
        csv_name = next(n for n in z.namelist() if n.lower().endswith(".csv"))
        xlsx_name = next(n for n in z.namelist() if n.lower().endswith(".xlsx"))
        weather, wq = read_weather(z.read(xlsx_name))
        rows = csv.DictReader(io.TextIOWrapper(z.open(csv_name), encoding="utf-8-sig"))
        telemetry, invalid, duplicates = {}, Counter(), 0
        residuals = [[], [], [], [], [], [], []]
        total_rows = 0
        for row in rows:
            total_rows += 1
            try:
                t = parse_time(row["timestamp"])
            except (ValueError, TypeError):
                invalid["timestamp"] += 1
                continue
            if t in telemetry:
                duplicates += 1
                continue
            vals = {}
            for k, s in row.items():
                if k == "timestamp":
                    continue
                v = number(s)
                if v is None or v < 0:
                    invalid[k] += 1
                    v = None
                vals[k] = v
            telemetry[t] = vals
            for idx in (1, 2):
                v, a, p = (vals.get(f"Panel{idx}_{s}") for s in ("Voltage_V", "Current_A", "Power_W"))
                if None not in (v, a, p):
                    residuals[idx-1].append(abs(v*a-p))
            p1, p2, pt = (vals.get(k) for k in ("Panel1_Power_W", "Panel2_Power_W", "Total_Solar_Power_W"))
            if None not in (p1, p2, pt):
                residuals[2].append(abs(p1+p2-pt))
            for j, (rawkey, derived) in enumerate([
                ("v_in_0", "Panel1_Voltage_V"), ("c_in_0", "Panel1_Current_A"),
                ("v_in_1", "Panel2_Voltage_V"), ("c_in_1", "Panel2_Current_A")]):
                if vals.get(rawkey) is not None and vals.get(derived) is not None:
                    residuals[3+j].append(abs(vals[rawkey]/1000-vals[derived]))
    tq = {"rows": total_rows, "unique_times": len(telemetry), "duplicates": duplicates,
          "invalid_by_column": dict(invalid), "mean_abs_identity_error_W": [mean(x) for x in residuals[:3]],
          "mean_abs_raw_div_1000_vs_derived": [mean(x) for x in residuals[3:]]}
    return telemetry, weather, tq, wq


def prepare(telemetry, weather):
    bins = defaultdict(list)
    for t, r in telemetry.items():
        v = [r.get(k) for k in ("Panel1_Voltage_V", "Panel1_Current_A", "Panel1_Power_W",
                                 "Panel2_Voltage_V", "Panel2_Current_A", "Panel2_Power_W",
                                 "Total_Solar_Power_W")]
        if None not in v:
            bins[t // 300 * 300].append(v)
    agg = {t: [mean([r[j] for r in rows]) for j in range(7)]
           for t, rows in bins.items() if len(rows) == 5}
    wt = sorted(weather)
    aligned = {}
    for t in agg:
        i = bisect.bisect_left(wt, t) - 1
        if i >= 0 and t - wt[i] <= 900:
            aligned[t] = weather[wt[i]]
    return agg, aligned, {"complete_5min_bins": len(agg), "weather_matched_bins": len(aligned),
                           "incomplete_bins_dropped": len(bins)-len(agg),
                           "telemetry_start_UTC": iso(min(telemetry)), "telemetry_end_UTC": iso(max(telemetry)),
                           "weather_start_UTC": iso(min(weather)), "weather_end_UTC": iso(max(weather)),
                           "expected_1min_slots": (max(telemetry)-min(telemetry))//60+1,
                           "observed_1min_slots": len(telemetry),
                           "weather_missing_values_in_matched_bins": sum(v.get(k) is None for v in aligned.values() for k in WEATHER)}


def features(agg, weather):
    names = ["sin_utc", "cos_utc", "power_lag_5m", "power_lag_10m", "power_lag_15m",
             "power_lag_60m", "power_lag_24h", "panel1_lag_5m", "panel2_lag_5m"] + WEATHER
    rows = []
    for t in sorted(agg):
        lag = [agg.get(t - n*300) for n in (1, 2, 3, 12, 288)]
        if any(r is None for r in lag) or t not in weather:
            continue
        dt = datetime.fromtimestamp(t, UTC)
        angle = 2 * math.pi * (dt.hour*60+dt.minute)/1440
        w = weather[t]
        x = [math.sin(angle), math.cos(angle)] + [r[6] for r in lag] + [lag[0][2], lag[0][5]]
        x += [w.get(k) for k in WEATHER]
        rows.append((t, x, agg[t][6]))
    return names, rows


def fit_scale(rows):
    cols = list(zip(*(r[1] for r in rows)))
    med = [quantile([v for v in c if v is not None], .5) or 0.0 for c in cols]
    filled = [[med[j] if v is None else v for v in c] for j, c in enumerate(cols)]
    mu = [mean(c) for c in filled]
    sd = [math.sqrt(mean([(v-mu[j])**2 for v in c])) or 1.0 for j, c in enumerate(filled)]
    return med, mu, sd


def transform(rows, scale, indices):
    med, mu, sd = scale
    return [[((med[j] if r[1][j] is None else r[1][j])-mu[j])/sd[j] for j in indices] for r in rows]


def solve(a, b):
    a = [list(row) + [v] for row, v in zip(a, b)]
    n = len(b)
    for i in range(n):
        p = max(range(i, n), key=lambda j: abs(a[j][i]))
        a[i], a[p] = a[p], a[i]
        div = a[i][i]
        if abs(div) < 1e-12:
            raise ValueError("Singular matrix")
        a[i] = [v/div for v in a[i]]
        for j in range(n):
            if j != i:
                q = a[j][i]
                a[j] = [v-q*w for v, w in zip(a[j], a[i])]
    return [r[-1] for r in a]


def ridge_fit(x, y, alpha=10):
    x = [[1.0]+r for r in x]
    d = len(x[0])
    a = [[0.0]*d for _ in range(d)]
    b = [0.0]*d
    for row, target in zip(x, y):
        for j in range(d):
            b[j] += row[j]*target
            for k in range(d):
                a[j][k] += row[j]*row[k]
    for j in range(1, d):
        a[j][j] += alpha
    return solve(a, b)


def ridge_predict(x, coef):
    return [coef[0]+sum(a*b for a, b in zip(row, coef[1:])) for row in x]


def make_bins(x, cuts):
    return [[bisect.bisect_right(cuts[j], v) for j, v in enumerate(row)] for row in x]


def tree_fit(x, residual, ids, depth, ncuts):
    total = sum(residual[i] for i in ids)
    leaf = total/len(ids)
    if depth == 0 or len(ids) < 80:
        return leaf
    best, split = -float("inf"), None
    for j in range(len(ncuts)):
        counts, sums = [0]*(ncuts[j]+1), [0.0]*(ncuts[j]+1)
        for i in ids:
            k = x[i][j]
            counts[k] += 1
            sums[k] += residual[i]
        nl, sl = 0, 0.0
        for k in range(ncuts[j]):
            nl += counts[k]
            sl += sums[k]
            nr = len(ids)-nl
            if min(nl, nr) < 30:
                continue
            score = sl*sl/nl+(total-sl)**2/nr
            if score > best:
                best, split = score, (j, k)
    if split is None or best <= total*total/len(ids)+1e-10:
        return leaf
    j, k = split
    left = [i for i in ids if x[i][j] <= k]
    right = [i for i in ids if x[i][j] > k]
    return (j, k, tree_fit(x, residual, left, depth-1, ncuts),
            tree_fit(x, residual, right, depth-1, ncuts))


def tree_predict(row, tree):
    while isinstance(tree, tuple):
        j, k, left, right = tree
        tree = left if row[j] <= k else right
    return tree


def boost_fit(x, y, rounds=60, rate=.12):
    cols = list(zip(*x))
    cuts = [sorted(set(quantile(c, k/12) for k in range(1, 12))) for c in cols]
    xb = make_bins(x, cuts)
    pred = [mean(y)]*len(y)
    initial = pred[0]
    trees = []
    for _ in range(rounds):
        residual = [a-b for a, b in zip(y, pred)]
        tree = tree_fit(xb, residual, list(range(len(y))), 2, [len(c) for c in cuts])
        trees.append(tree)
        pred = [p+rate*tree_predict(r, tree) for p, r in zip(pred, xb)]
    return initial, rate, cuts, trees


def boost_predict(x, model):
    initial, rate, cuts, trees = model
    return [initial+rate*sum(tree_predict(row, tree) for tree in trees) for row in make_bins(x, cuts)]


def metrics(y, pred):
    e = [a-b for a, b in zip(y, pred)]
    return {"MAE_W": mean([abs(v) for v in e]), "RMSE_W": math.sqrt(mean([v*v for v in e])),
            "bias_prediction_W": -mean(e), "n": len(e)}


def corr(a, b):
    if len(a) < 3:
        return None
    ma, mb = mean(a), mean(b)
    den = math.sqrt(sum((v-ma)**2 for v in a)*sum((v-mb)**2 for v in b))
    return sum((x-ma)*(y-mb) for x, y in zip(a, b))/den if den else None


def paired_stats(times, y, a, b):
    daily = defaultdict(list)
    for t, v, p, q in zip(times, y, a, b):
        daily[t//86400].append(abs(v-p)-abs(v-q))
    d = [mean(v) for _, v in sorted(daily.items())]
    rng = random.Random(2024)
    boots = [mean(rng.choices(d, k=len(d))) for _ in range(5000)]
    observed = abs(mean(d))
    signs = list(itertools.product((-1, 1), repeat=len(d))) if len(d) <= 16 else []
    p = sum(abs(mean([s*v for s, v in zip(sign, d)])) >= observed-1e-12 for sign in signs)/len(signs) if signs else None
    return {"days": len(d), "mean_daily_MAE_difference_W": mean(d),
            "block_bootstrap_95_CI_W": [quantile(boots, .025), quantile(boots, .975)],
            "two_sided_day_sign_flip_p": p}


def bonus(agg, weather):
    groups = defaultdict(list)
    hourly = defaultdict(lambda: defaultdict(list))
    for t, v in agg.items():
        dt = datetime.fromtimestamp(t, UTC)
        g = "May10_12" if dt.month == 5 and 10 <= dt.day <= 12 else "other"
        groups[g].append(v)
        hourly[g][dt.hour].append(v)
    out = {}
    for g, vals in groups.items():
        out[g] = {"n": len(vals), "mean_V1_I1_P1_V2_I2_P2_total": [mean(c) for c in zip(*vals)]}
    common = sorted(set(hourly["May10_12"]) & set(hourly["other"]))
    out["hour_matched_mean_difference_W"] = [mean([
        mean([r[j] for r in hourly["May10_12"][h]])-mean([r[j] for r in hourly["other"][h]])
        for h in common]) for j in (2, 5, 6)]
    lag_corr = {}
    for lag in (0, 900, 3600, 10800):
        pairs = [(t, v[6], weather[t-lag].get("SW_speed")) for t, v in agg.items()
                 if t-lag in weather and weather[t-lag].get("SW_speed") is not None]
        byhour = defaultdict(list)
        for t, y, w in pairs:
            byhour[(t//3600)%24].append((y, w))
        centered = [(y-mean([p[0] for p in g]), w-mean([p[1] for p in g]))
                    for g in byhour.values() for y, w in g]
        lag_corr[str(lag//60)] = corr([p[0] for p in centered], [p[1] for p in centered])
    out["hour_centered_speed_power_correlation_by_lag_minutes"] = lag_corr
    daily = defaultdict(list)
    for t, v in agg.items():
        daily[t//86400].append(v[6])
    daily = {d: mean(v) for d, v in daily.items() if len(v) >= 280}
    storm = [v for d, v in daily.items() if datetime.fromtimestamp(d*86400, UTC).day in (10, 11, 12)]
    other = [v for d, v in daily.items() if datetime.fromtimestamp(d*86400, UTC).day not in (10, 11, 12)]
    if storm and other:
        rng = random.Random(2024)
        diff = mean(storm)-mean(other)
        boot = [mean(rng.choices(storm, k=len(storm)))-mean(rng.choices(other, k=len(other))) for _ in range(5000)]
        pooled = storm+other
        null = []
        for chosen in itertools.combinations(range(len(pooled)), len(storm)):
            ix = set(chosen)
            null.append(mean([v for i,v in enumerate(pooled) if i in ix])-
                        mean([v for i,v in enumerate(pooled) if i not in ix]))
        out["daily_total_power_comparison"] = {
            "storm_days": len(storm), "other_days": len(other), "difference_W": diff,
            "bootstrap_95_CI_W": [quantile(boot, .025), quantile(boot, .975)],
            "two_sided_day_label_permutation_p": sum(abs(v) >= abs(diff)-1e-12 for v in null)/len(null)}
    return out


def svg_line(path, series, title, ylabel):
    width, height = 900, 330
    colors = ["#007F86", "#D36638", "#4859A6", "#65758A"]
    vals = [v for _, s in series for v in s]
    lo, hi = min(vals), max(vals)
    if hi == lo:
        hi = lo+1
    n = max(len(s) for _, s in series)
    def esc(s):
        return s.replace("&", "&amp;").replace("<", "&lt;")
    p = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 900 330">',
         '<rect width="900" height="330" fill="white"/>',
         f'<g font-family="Arial" fill="#17304A"><text x="55" y="26" font-size="19">{esc(title)}</text>',
         f'<text x="55" y="46" font-size="12">{esc(ylabel)}</text>']
    for k in range(5):
        v = lo+(hi-lo)*k/4
        y = 265-200*k/4
        p += [f'<path d="M 65 {y} H 865" stroke="#DDE5EC"/>',
              f'<text x="58" y="{y+4}" text-anchor="end" font-size="11">{v:.2f}</text>']
    for j, (label, s) in enumerate(series):
        points = " ".join(f"{65+800*i/max(1,n-1):.1f},{265-200*(v-lo)/(hi-lo):.1f}" for i, v in enumerate(s))
        color = colors[j % len(colors)]
        p += [f'<polyline points="{points}" fill="none" stroke="{color}" stroke-width="1.8"/>',
              f'<text x="{65+j*210}" y="305" font-size="13" fill="{color}">{esc(label)}</text>']
    p += ["</g></svg>"]
    path.write_text("".join(p), encoding="utf-8")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--archive", default="AD_Challenge.zip")
    ap.add_argument("--out", default="results")
    args = ap.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    start = time.perf_counter()
    tele, weather, tq, wq = load_data(args.archive)
    agg, aligned, prep = prepare(tele, weather)
    names, rows = features(agg, aligned)
    feature_seconds = time.perf_counter()-start
    train = [r for r in rows if r[0] < parse_time("2024-05-19T00:00:00Z")]
    val = [r for r in rows if parse_time("2024-05-19T00:00:00Z") <= r[0] < parse_time("2024-05-25T00:00:00Z")]
    test = [r for r in rows if r[0] >= parse_time("2024-05-25T00:00:00Z")]
    scale = fit_scale(train)
    allidx = list(range(len(names)))
    yt, yv, ye = [[r[2] for r in part] for part in (train, val, test)]
    xt, xv, xe = [transform(part, scale, allidx) for part in (train, val, test)]
    ablation = {}
    for label, idx in [("all", allidx), ("no_weather", allidx[:9]),
                       ("short_lags", [0, 1, 2, 3, 4, 7, 8])]:
        x1, x2 = [transform(part, scale, idx) for part in (train, val)]
        ablation[label] = metrics(yv, ridge_predict(x2, ridge_fit(x1, yt)))
    start = time.perf_counter()
    ridge = ridge_fit(xt, yt)
    ridge_seconds = time.perf_counter()-start
    start = time.perf_counter()
    boost = boost_fit(xt, yt)
    boost_seconds = time.perf_counter()-start
    vp = {"persistence": [r[1][2] for r in val], "ridge": ridge_predict(xv, ridge),
          "boosted_trees": boost_predict(xv, boost)}
    ep = {"persistence": [r[1][2] for r in test], "ridge": ridge_predict(xe, ridge),
          "boosted_trees": boost_predict(xe, boost)}
    result = {"telemetry_quality": tq, "weather_quality": wq, "preparation": prep,
              "feature_rows": len(rows), "features": names,
              "runtime_seconds": {"load_prepare_features": feature_seconds, "ridge_fit": ridge_seconds,
                                  "boost_fit": boost_seconds},
              "train_feature_correlation": {name: corr([r[1][j] for r in train if r[1][j] is not None],
                   [r[2] for r in train if r[1][j] is not None]) for j, name in enumerate(names)},
              "split": {"train": len(train), "validation": len(val), "test": len(test)},
              "validation": {k: metrics(yv, p) for k, p in vp.items()},
              "test": {k: metrics(ye, p) for k, p in ep.items()},
              "feature_ablation_validation": ablation,
              "paired_test": {f"{a}_minus_{b}": paired_stats([r[0] for r in test], ye, ep[a], ep[b])
                              for a, b in [("persistence", "ridge"), ("persistence", "boosted_trees"), ("ridge", "boosted_trees")]},
              "bonus": bonus(agg, aligned)}
    conditions = {}
    speed_threshold = quantile([r[1][-2] for r in train if r[1][-2] is not None], .75)
    result["high_speed_threshold_km_s"] = speed_threshold
    for label, predicate in [("low_previous_power", lambda r: r[1][2] < .1),
                             ("higher_previous_power", lambda r: r[1][2] >= .1),
                             ("high_solar_wind_speed", lambda r: r[1][-2] is not None and r[1][-2] >= speed_threshold),
                             ("lower_solar_wind_speed", lambda r: r[1][-2] is not None and r[1][-2] < speed_threshold)]:
        ids = [i for i, r in enumerate(test) if predicate(r)]
        if ids:
            conditions[label] = {k: metrics([ye[i] for i in ids], [p[i] for i in ids]) for k, p in ep.items()}
    # Evaluate operating regimes across validation and test separately.
    result["test_regimes"] = conditions
    with (out/"results.json").open("w", encoding="utf-8") as f:
        json.dump(result, f, indent=2, allow_nan=False)
    with (out/"test_predictions.csv").open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["timestamp_utc", "actual_W"]+list(ep))
        for i, r in enumerate(test):
            writer.writerow([iso(r[0]), r[2]]+[ep[k][i] for k in ep])
    # Hourly means preserve time order and keep plots readable.
    hours = defaultdict(list)
    for i, r in enumerate(test):
        hours[r[0]//3600].append(i)
    ordered = [v for _, v in sorted(hours.items())]
    svg_line(out/"forecast.svg", [("Observed", [mean([ye[i] for i in ids]) for ids in ordered])]+
             [(k, [mean([p[i] for i in ids]) for ids in ordered]) for k, p in ep.items()],
             "Test period: hourly mean power", "Power (W), May 25-27 UTC")
    svg_line(out/"errors.svg", [(k, [mean([abs(ye[i]-p[i]) for i in ids]) for ids in ordered])
                                for k, p in ep.items()], "Test period: hourly mean absolute error", "Absolute error (W)")
    print(json.dumps({k: result[k] for k in ("split", "validation", "test", "feature_ablation_validation", "paired_test")}, indent=2))


if __name__ == "__main__":
    main()
