import pandas as pd
import numpy as np
from scipy.signal import savgol_filter, find_peaks
from datetime import datetime, timedelta


def _to_iso(val):
    if isinstance(val, (datetime, pd.Timestamp)):
        return val.strftime("%Y-%m-%d")
    return val


def _serialize_windows(windows: dict) -> dict:
    out = {}
    for stage, bounds in windows.items():
        start, end = bounds
        out[stage] = {"start": _to_iso(start), "end": _to_iso(end)}
    return out


def _serialize_stage_windows(sw: dict) -> dict:
    if sw is None:
        return None
    return {
        "season_year": int(sw["season_year"]),
        "sowing": _to_iso(sw["sowing"]),
        "emergence": _to_iso(sw["emergence"]),
        "vegetative_start": _to_iso(sw["vegetative_start"]),
        "flowering": _to_iso(sw["flowering"]),
        "grain_fill": _to_iso(sw["grain_fill"]),
        "harvest": _to_iso(sw["harvest"]),
        "windows": _serialize_windows(sw["windows"]),
    }


class VegetationIntelligenceEngine:

    def __init__(self, df: pd.DataFrame):
        self.df = df.copy()
        self._prepare_data()
        self.cycles = self._detect_growth_cycles()
        self.farm_type = self.classify_farm_type()

    def _prepare_data(self):
        self.df["date"] = pd.to_datetime(self.df["date"])
        self.df = self.df.sort_values("date")

        if "cloud_coverage" in self.df.columns:
            self.df = self.df[self.df["cloud_coverage"] < 50]

        self.df = self.df.set_index("date")
        numeric_cols = self.df.select_dtypes(include=[np.number]).columns

        self.df = self.df[numeric_cols].resample("5D").mean()

        for col in numeric_cols:
            series = self.df[col].replace([np.inf, -np.inf], np.nan)
            series = series.interpolate(limit=6, limit_direction="both")
            self.df[col] = series

        self.df = self.df.reset_index()

        veg_cols = ["ndvi_mean", "evi2_mean", "evi_mean", "ndmi_mean"]
        for col in veg_cols:
            if col in self.df.columns:
                series = self.df[col].replace([np.inf, -np.inf], np.nan)
                series = series.interpolate(limit_direction="both")

                if series.isna().all():
                    self.df[f"{col}_smooth"] = series
                    continue

                series = series.fillna(series.mean())
                n = len(series)
                if n < 7:
                    self.df[f"{col}_smooth"] = series
                    continue

                window = min(15, n if n % 2 == 1 else n - 1)
                if window < 5:
                    self.df[f"{col}_smooth"] = series
                    continue

                try:
                    self.df[f"{col}_smooth"] = savgol_filter(series, window, 2)
                except Exception:
                    self.df[f"{col}_smooth"] = series

        z_cols = []
        for col in veg_cols:
            sc = f"{col}_smooth"
            if sc in self.df.columns:
                std = self.df[sc].std()
                if std == 0 or np.isnan(std):
                    self.df[f"{sc}_z"] = 0
                else:
                    self.df[f"{sc}_z"] = (self.df[sc] - self.df[sc].mean()) / std
                z_cols.append(f"{sc}_z")

        if not z_cols:
            raise ValueError("No vegetation index columns found in data")

        self.df["cvgi"] = self.df[z_cols].mean(axis=1)
        self.df["baseline"] = self.df["cvgi"].rolling(30, min_periods=10).median()
        self.df["year"] = self.df["date"].dt.year

    def _detect_growth_cycles(self):
        df = self.df.copy()
        if df.empty or "cvgi" not in df.columns:
            return pd.DataFrame()

        cycles = []
        df["year"] = df["date"].dt.year

        for year, sub_df in df.groupby("year"):
            if len(sub_df) < 8:
                continue
            signal = sub_df["cvgi"].values
            signal_std = np.nanstd(signal)
            signal_mean = np.nanmean(signal)

            peaks, _ = find_peaks(
                signal,
                prominence=signal_std * 0.3,
                height=signal_mean + signal_std * 0.05,
                distance=4,
            )

            if len(peaks) <= 1:
                peaks, _ = find_peaks(signal, prominence=signal_std * 0.2, distance=4)

            if len(peaks) == 0:
                continue

            peak_heights = signal[peaks]
            threshold = np.percentile(peak_heights, 30)
            peaks = [p for p in peaks if signal[p] >= threshold]

            for peak in peaks:
                left = peak
                while left > 2:
                    if signal[left] <= signal[left - 1]:
                        break
                    left -= 1
                while left > 2 and signal[left] > signal[left - 1]:
                    left -= 1

                right = peak
                while right < len(signal) - 2:
                    slope = signal[right] - signal[right - 1]
                    if slope > 0:
                        break
                    drop = signal[peak] - signal[right]
                    total = signal[peak] - signal[left]
                    if drop > 0.6 * total:
                        break
                    right += 1

                duration = (sub_df.iloc[right]["date"] - sub_df.iloc[left]["date"]).days
                amplitude = signal[peak] - signal[left]

                if duration < 40 or duration > 220:
                    continue

                relative_strength = amplitude / (signal_std + 1e-6)
                if relative_strength < 0.5:
                    continue

                if len(cycles) > 0:
                    prev = cycles[-1]
                    if abs((sub_df.iloc[left]["date"] - prev["start_date"]).days) < 20:
                        if amplitude > prev["amplitude"]:
                            cycles[-1] = {
                                "start_date": sub_df.iloc[left]["date"],
                                "peak_date": sub_df.iloc[peak]["date"],
                                "end_date": sub_df.iloc[right]["date"],
                                "duration": duration,
                                "amplitude": amplitude,
                            }
                        continue

                cycles.append({
                    "start_date": sub_df.iloc[left]["date"],
                    "peak_date": sub_df.iloc[peak]["date"],
                    "end_date": sub_df.iloc[right]["date"],
                    "duration": int(duration),
                    "amplitude": float(amplitude),
                })

        if len(cycles) == 0:
            return pd.DataFrame()

        cycles_df = pd.DataFrame(cycles).sort_values("start_date").reset_index(drop=True)

        final_cycles = []
        prev_end = None
        for _, row in cycles_df.iterrows():
            if prev_end is None or row["start_date"] > prev_end:
                final_cycles.append(row)
                prev_end = row["end_date"]
            else:
                if row["amplitude"] > final_cycles[-1]["amplitude"]:
                    final_cycles[-1] = row
                    prev_end = row["end_date"]

        return pd.DataFrame(final_cycles)

    def classify_farm_type(self):
        if self.df.empty:
            return "unknown"

        signal = self.df["cvgi"]
        p90 = np.percentile(signal, 90)
        p10 = np.percentile(signal, 10)
        amplitude = p90 - p10

        if amplitude < 0.5:
            return "perennial"

        if self.cycles.empty:
            return "unknown"

        df = self.cycles.copy()
        df["year"] = df["start_date"].dt.year
        signal_std = np.nanstd(self.df["cvgi"])
        df["strength"] = df["amplitude"] / (signal_std + 1e-6)
        df = df[df["strength"] >= 0.8]

        if df.empty:
            return "unknown"

        cycles_per_year = df.groupby("year").size()
        if (cycles_per_year >= 2).any():
            return "double"
        return "single"

    def _get_current_cycle_status(self):
        if self.cycles.empty:
            return "no_cycle"
        last_cycle = self.cycles.sort_values("end_date").iloc[-1]
        today = self.df.iloc[-1]["date"]
        return "ongoing" if today < last_cycle["end_date"] else "completed"

    def get_stage_windows(self, future_mode="auto"):
        if self.cycles.empty:
            return None

        df = self.cycles.copy()
        df["doy"] = df["start_date"].dt.dayofyear
        df["season"] = df["doy"].apply(
            lambda x: "rabi" if x < 120 else ("kharif" if x < 300 else "zaid")
        )

        # Try latest season first; if it has < 2 cycles fall back to whichever
        # season has the most historical data (avoids losing 5 kharif cycles
        # just because one rabi cycle appeared at the end of the series).
        latest_season = df.sort_values("start_date").iloc[-1]["season"]
        season_counts = df.groupby("season").size()
        candidate_seasons = [latest_season] + [
            s for s in season_counts.sort_values(ascending=False).index
            if s != latest_season
        ]
        selected_df = None
        for season in candidate_seasons:
            sub = df[df["season"] == season]
            if len(sub) >= 2:
                selected_df = sub
                break
        if selected_df is None:
            return None
        df = selected_df

        status = self._get_current_cycle_status()
        current_year = self.df.iloc[-1]["date"].year

        if future_mode == "auto":
            target_year = current_year if status == "ongoing" else current_year + 1
        elif future_mode == "future":
            target_year = current_year + 1
        else:
            target_year = current_year

        amp_norm = df["amplitude"] / df["amplitude"].max()
        year_diff = current_year - df["start_date"].dt.year
        recency = 1 / (1 + year_diff)
        weights = 0.6 * recency + 0.4 * amp_norm
        weights = weights / weights.sum()

        start_doy = np.sum(df["start_date"].dt.dayofyear * weights)
        peak_doy = np.sum(df["peak_date"].dt.dayofyear * weights)
        end_doy = np.sum(df["end_date"].dt.dayofyear * weights)

        # Smart year: if today's DOY hasn't reached the predicted sowing DOY yet,
        # the next cycle is still in the current year — not next year.
        if future_mode == "auto":
            if status == "ongoing":
                target_year = current_year
            else:
                today_doy = self.df.iloc[-1]["date"].dayofyear
                target_year = current_year if today_doy <= start_doy else current_year + 1

        def to_date(doy):
            return datetime(target_year, 1, 1) + timedelta(days=int(doy - 1))

        emergence = to_date(start_doy)
        harvest = to_date(end_doy)
        cycle_duration = (harvest - emergence).days

        sowing_gap = max(4, min(int(0.08 * cycle_duration), 10))
        sowing = emergence - timedelta(days=sowing_gap)
        vegetative_start = emergence + timedelta(days=int(0.18 * cycle_duration))
        flowering = emergence + timedelta(days=int(0.65 * cycle_duration))
        grain_fill = emergence + timedelta(days=int(0.82 * cycle_duration))
        harvest = emergence + timedelta(days=int(0.95 * cycle_duration))

        windows = {
            "sowing": (sowing, sowing + timedelta(days=7)),
            "emergence": (emergence, emergence + timedelta(days=7)),
            "vegetative": (vegetative_start, vegetative_start + timedelta(days=20)),
            "flowering": (flowering, flowering + timedelta(days=10)),
            "grain_fill": (grain_fill, grain_fill + timedelta(days=12)),
            "harvest": (harvest, harvest + timedelta(days=7)),
        }

        return {
            "season_year": target_year,
            "sowing": sowing,
            "emergence": emergence,
            "vegetative_start": vegetative_start,
            "flowering": flowering,
            "grain_fill": grain_fill,
            "harvest": harvest,
            "windows": windows,
        }

    def get_multi_cycle_prediction(self):
        if self.cycles.empty:
            return None

        df = self.cycles.copy()
        df["doy"] = df["start_date"].dt.dayofyear
        df["season"] = df["doy"].apply(
            lambda x: "rabi" if x < 120 else ("kharif" if x < 300 else "zaid")
        )

        results = {}
        original_cycles = self.cycles.copy()
        for season in df["season"].unique():
            sub = df[df["season"] == season]
            if len(sub) < 2:
                continue
            self.cycles = sub
            sw = self.get_stage_windows(future_mode="future")
            if sw:
                results[season] = _serialize_stage_windows(sw)
        self.cycles = original_cycles
        return results if results else None

    def detect_current_stage(self):
        w = self.get_stage_windows()
        if w is None:
            return "no_crop_detected"
        today = self.df.iloc[-1]["date"]
        if today < w["sowing"]:
            return "fallow"
        elif today < w["emergence"]:
            return "sowing"
        elif today < w["vegetative_start"]:
            return "emergence"
        elif today < w["flowering"] - timedelta(days=3):
            return "vegetative"
        elif today < w["grain_fill"]:
            return "flowering"
        elif today < w["harvest"]:
            return "grain_filling"
        else:
            return "harvest_ready"

    def generate_insight(self) -> dict:
        all_years = set(int(y) for y in self.df["year"].unique())
        detected_years = (
            set(int(y) for y in self.cycles["start_date"].dt.year)
            if not self.cycles.empty
            else set()
        )

        cycles_list = []
        if not self.cycles.empty:
            for _, row in self.cycles.iterrows():
                cycles_list.append({
                    "start_date": _to_iso(row["start_date"]),
                    "peak_date": _to_iso(row["peak_date"]),
                    "end_date": _to_iso(row["end_date"]),
                    "duration_days": int(row["duration"]),
                    "amplitude": round(float(row["amplitude"]), 4),
                })

        sw = self.get_stage_windows()

        return {
            "farm_type": self.farm_type,
            "current_stage": self.detect_current_stage(),
            "stage_windows": _serialize_stage_windows(sw),
            "multi_cycle_predictions": self.get_multi_cycle_prediction(),
            "cycles": cycles_list,
            "missing_years": sorted(all_years - detected_years),
        }
