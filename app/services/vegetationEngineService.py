import pandas as pd
import numpy as np
from scipy.signal import savgol_filter
from datetime import datetime, timedelta

class VegetationIntelligenceEngine:
    # ==========================================================
    # INIT
    # ==========================================================
    def __init__(self, df: pd.DataFrame):
        self.df = df
        self._prepare_data()
        self.cycles = self._detect_growth_cycles()
        self.farm_type = self._classify_farm_type()

    # ==========================================================
    # 1. DATA PREPARATION
    # ==========================================================
    def _prepare_data(self):
        self.df["date"] = pd.to_datetime(self.df["date"])
        self.df = self.df.sort_values("date")

        if "cloud_coverage" in self.df.columns:
            # handle cases where cloud_coverage might be strings or None
            self.df["cloud_coverage"] = pd.to_numeric(self.df["cloud_coverage"], errors="coerce").fillna(0)
            self.df = self.df[self.df["cloud_coverage"] < 50]

        self.df = self.df.set_index("date")

        numeric_cols = self.df.select_dtypes(include=[np.number]).columns

        self.df = (
            self.df[numeric_cols].resample("5D").mean().interpolate(method='linear', limit_direction='both').reset_index()
        )
        # Ensure no residual NaNs or Infs persist after interpolation (e.g. if an entire column was NaN)
        self.df.replace([np.inf, -np.inf], np.nan, inplace=True)
        self.df.fillna(0, inplace=True)

        n = len(self.df)

        window = min(15, n - 1 if (n - 1) % 2 != 0 else n - 2)

        if window < 5:
            window = 5

        if window % 2 == 0:
            window += 1

        veg_cols = ["ndvi_mean", "evi2_mean", "evi_mean", "ndmi_mean"]

        for col in veg_cols:
            if col in self.df.columns:
                self.df[f"{col}_smooth"] = savgol_filter(
                    self.df[col], window_length=window, polyorder=3
                )

        z_cols = []

        for col in veg_cols:
            smooth_col = f"{col}_smooth"

            if smooth_col in self.df.columns:
                z_col = f"{smooth_col}_z"

                std = self.df[smooth_col].std()
                if std == 0:
                    self.df[z_col] = 0
                else:
                    self.df[z_col] = (
                        self.df[smooth_col] - self.df[smooth_col].mean()
                    ) / std
                z_cols.append(z_col)

        if z_cols:
            self.df["cvgi"] = self.df[z_cols].mean(axis=1)
        else:
            self.df["cvgi"] = 0

        self.df["dcvgi"] = self.df["cvgi"].diff()

        self.df["baseline"] = self.df["cvgi"].rolling(30, min_periods=10).median()

        self.df["year"] = self.df["date"].dt.year
        self.df["doy"] = self.df["date"].dt.dayofyear

    # ==========================================================
    # 2. CROP CYCLE DETECTION
    # ==========================================================
    def _detect_growth_cycles(self):
        cycles = []
        in_cycle = False
        start_idx = None
        peak_idx = None

        if "cvgi" not in self.df.columns or "baseline" not in self.df.columns:
            return pd.DataFrame()

        for i in range(6, len(self.df)):
            row = self.df.iloc[i]
            prev = self.df.iloc[i - 1]
            
            # Avoid nan issues
            if pd.isna(self.df.iloc[i]["cvgi"]) or pd.isna(self.df.iloc[i - 4]["cvgi"]) or pd.isna(row["baseline"]):
                continue

            slope = (self.df.iloc[i]["cvgi"] - self.df.iloc[i - 4]["cvgi"]) / 4

            if not in_cycle and slope > 0.04 and row["cvgi"] > row["baseline"] + 0.3:
                in_cycle = True
                start_idx = i
                peak_idx = None

            if in_cycle and prev["dcvgi"] > 0 and row["dcvgi"] < 0:
                peak_idx = i

            if (
                in_cycle
                and peak_idx is not None
                and row["cvgi"] <= row["baseline"] * 1.05
            ):
                end_idx = i

                duration = (
                    self.df.iloc[end_idx]["date"] - self.df.iloc[start_idx]["date"]
                ).days

                peak_value = self.df.iloc[peak_idx]["cvgi"]
                base_value = self.df.iloc[start_idx]["baseline"]

                amplitude = peak_value - base_value

                if duration > 60 and amplitude > 0.5:
                    cycles.append(
                        {
                            "start_date": self.df.iloc[start_idx]["date"],  # emergence
                            "peak_date": self.df.iloc[peak_idx]["date"],  # flowering
                            "end_date": self.df.iloc[end_idx]["date"],  # harvest
                            "duration": duration,
                            "amplitude": amplitude,
                        }
                    )

                in_cycle = False

        return pd.DataFrame(cycles)

    # ==========================================================
    # 3. FARM TYPE
    # ==========================================================
    def _classify_farm_type(self):
        if self.cycles.empty:
            return "perennial"

        cycles_per_year = self.cycles["start_date"].dt.year.value_counts().mean()

        if cycles_per_year >= 3:
            return "intensive"
        elif cycles_per_year >= 2:
            return "double"
        else:
            return "single"

    # ==========================================================
    # 4. CROP STAGE WINDOWS
    # ==========================================================
    def get_stage_windows(self):
        if self.cycles.empty:
            return None

        last = self.cycles.iloc[-1]
        emergence = last["start_date"]
        sowing = emergence - timedelta(days=7)
        flowering = last["peak_date"]
        harvest = last["end_date"]
        vegetative_start = emergence + timedelta(days=10)
        flowering_start = max(emergence, flowering - timedelta(days=10))
        grain_fill_start = flowering + timedelta(days=5)

        return {
            "sowing": sowing.isoformat() if hasattr(sowing, "isoformat") else None,
            "emergence": emergence.isoformat() if hasattr(emergence, "isoformat") else None,
            "vegetative_start": vegetative_start.isoformat() if hasattr(vegetative_start, "isoformat") else None,
            "flowering": flowering.isoformat() if hasattr(flowering, "isoformat") else None,
            "grain_fill": grain_fill_start.isoformat() if hasattr(grain_fill_start, "isoformat") else None,
            "harvest": harvest.isoformat() if hasattr(harvest, "isoformat") else None,
        }

    # ==========================================================
    # 5. CURRENT STAGE
    # ==========================================================
    def detect_current_stage(self):
        windows = self.get_stage_windows()

        if windows is None:
            return "no_crop_detected"

        today = self.df.iloc[-1]["date"]
        
        # Convert strings back to dates to compare
        try:
            s_sowing = pd.to_datetime(windows["sowing"])
            s_emergence = pd.to_datetime(windows["emergence"])
            s_veg = pd.to_datetime(windows["vegetative_start"])
            s_flowering = pd.to_datetime(windows["flowering"])
            s_gf = pd.to_datetime(windows["grain_fill"])
            s_harvest = pd.to_datetime(windows["harvest"])
            
            if today < s_sowing:
                return "fallow"
            elif s_sowing <= today < s_emergence:
                return "sowing"
            elif s_emergence <= today < s_veg:
                return "emergence"
            elif s_veg <= today < s_flowering:
                return "vegetative"
            elif s_flowering <= today < s_gf:
                return "flowering"
            elif s_gf <= today < s_harvest:
                return "grain_filling"
            else:
                return "harvest_ready"
        except Exception:
            return "unknown"

    # ==========================================================
    # 6. NEXT SEASON PREDICTION
    # ==========================================================
    def predict_next_season(self):
        if self.cycles.empty:
            return None

        dominant = (
            self.cycles.sort_values("amplitude", ascending=False)
            .groupby(self.cycles["start_date"].dt.year)
            .head(1)
        )

        dominant["start_doy"] = dominant["start_date"].dt.dayofyear
        dominant["peak_doy"] = dominant["peak_date"].dt.dayofyear
        dominant["end_doy"] = dominant["end_date"].dt.dayofyear

        current_year = datetime.now().year

        def window(median_doy, std_doy):
            if pd.isna(median_doy):
                # Fallback if there aren't enough cycles clearly
                median_doy = 1

            center = datetime(current_year, 1, 1) + pd.Timedelta(
                days=int(median_doy - 1)
            )

            # dynamic window
            delta = int(std_doy) if not pd.isna(std_doy) else 5

            # clamp between 5 and 10 days
            delta = max(5, min(delta, 10))

            start_w = (center - pd.Timedelta(days=delta)).date()
            end_w = (center + pd.Timedelta(days=delta)).date()
            
            return (start_w.isoformat(), end_w.isoformat())

        return {
            "sowing_window": window(
                dominant["start_doy"].median(), dominant["start_doy"].std()
            ),
            "flowering_window": window(
                dominant["peak_doy"].median(), dominant["peak_doy"].std()
            ),
            "harvest_window": window(
                dominant["end_doy"].median(), dominant["end_doy"].std()
            ),
        }

    # ==========================================================
    # 7. FINAL OUTPUT
    # ==========================================================
    def generate_insight(self):
        return {
            "farm_type": self.farm_type,
            "current_stage": self.detect_current_stage(),
            "stage_windows": self.get_stage_windows(),
            "next_season_windows": self.predict_next_season(),
        }

__all__ = ["VegetationIntelligenceEngine"]
