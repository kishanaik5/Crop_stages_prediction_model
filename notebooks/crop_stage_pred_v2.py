## Working code on crop phenology
import pandas as pd
import numpy as np
from scipy.signal import savgol_filter
from datetime import datetime, timedelta
import matplotlib.pyplot as plt
import matplotlib.dates as mdates


class VegetationIntelligenceEngine:
    # ==========================================================
    # INIT
    # ==========================================================
    def __init__(self, csv_path):
        self.df = pd.read_csv(csv_path)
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
            self.df = self.df[self.df["cloud_coverage"] < 50]

        self.df = self.df.set_index("date")

        numeric_cols = self.df.select_dtypes(include=[np.number]).columns

        self.df = (
            self.df[numeric_cols].resample("5D").mean().interpolate().reset_index()
        )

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

        self.df["cvgi"] = self.df[z_cols].mean(axis=1)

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

        for i in range(6, len(self.df)):
            row = self.df.iloc[i]
            prev = self.df.iloc[i - 1]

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
            "sowing": sowing,
            "emergence": emergence,
            "vegetative_start": vegetative_start,
            "flowering": flowering,
            "grain_fill": grain_fill_start,
            "harvest": harvest,
        }

    # ==========================================================
    # 5. CURRENT STAGE
    # ==========================================================
    def detect_current_stage(self):
        windows = self.get_stage_windows()

        if windows is None:
            return "no_crop_detected"

        today = self.df.iloc[-1]["date"]

        if today < windows["sowing"]:
            return "fallow"

        elif windows["sowing"] <= today < windows["emergence"]:
            return "sowing"

        elif windows["emergence"] <= today < windows["vegetative_start"]:
            return "emergence"

        elif windows["vegetative_start"] <= today < windows["flowering"]:
            return "vegetative"

        elif windows["flowering"] <= today < windows["grain_fill"]:
            return "flowering"

        elif windows["grain_fill"] <= today < windows["harvest"]:
            return "grain_filling"

        else:
            return "harvest_ready"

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

            center = datetime(current_year, 1, 1) + pd.Timedelta(
                days=int(median_doy - 1)
            )

            # dynamic window
            delta = int(std_doy) if not np.isnan(std_doy) else 5

            # clamp between 5 and 10 days
            delta = max(5, min(delta, 10))

            return (
                (center - pd.Timedelta(days=delta)).date(),
                (center + pd.Timedelta(days=delta)).date(),
            )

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

    # ==========================================================
    # 8. PLOT
    # ==========================================================
    def plot_phenology(self, ax=None, title_suffix=""):
        if self.cycles.empty:
            print("No cycles detected")
            return

        standalone = ax is None
        if standalone:
            fig, ax = plt.subplots(figsize=(14, 6), facecolor="white")
            fig.patch.set_facecolor("white")

        # Last completed cycle
        last = self.cycles.iloc[-1]
        emergence = last["start_date"]
        peak = last["peak_date"]
        harvest = last["end_date"]

        # Extract only the most recent previous year's data
        previous_year = self.df[
            (self.df["date"] >= emergence - pd.Timedelta(days=90))
            & (self.df["date"] <= harvest + pd.Timedelta(days=90))
        ].copy()

        # Generate a smooth predicted curve for the next season
        future_dates = pd.date_range(
            start=emergence - pd.Timedelta(days=15),
            end=harvest + pd.Timedelta(days=45),
            freq="D",
        )

        # Fit a sine curve for the predicted season
        pred_curve = np.sin(np.linspace(0, np.pi, len(future_dates)))
        pred_curve = (
            pred_curve
            * (previous_year["cvgi"].max() - previous_year["cvgi"].min())
            * 0.8
            + previous_year["cvgi"].min()
        )

        # Previous year (continuous line)
        ax.plot(
            previous_year["date"],
            previous_year["cvgi"],
            color="green",
            linewidth=2,
            label="Previous Year",
        )

        # Predicted season (dotted line)
        ax.plot(
            future_dates,
            pred_curve,
            linestyle=":",
            linewidth=2,
            color="orange",
            label="Predicted Season",
        )

        # Mark sowing, flowering, and harvest windows as dotted vertical bars
        sowing_window_start = emergence - pd.Timedelta(days=7)
        sowing_window_end = emergence + pd.Timedelta(days=7)
        flowering_window_start = peak - pd.Timedelta(days=7)
        flowering_window_end = peak + pd.Timedelta(days=7)
        harvest_window_start = harvest - pd.Timedelta(days=7)
        harvest_window_end = harvest + pd.Timedelta(days=7)

        # Dotted vertical bars for windows
        for day in pd.date_range(sowing_window_start, sowing_window_end):
            ax.axvline(x=day, color="blue", linestyle=":", alpha=0.5)
        for day in pd.date_range(flowering_window_start, flowering_window_end):
            ax.axvline(x=day, color="red", linestyle=":", alpha=0.5)
        for day in pd.date_range(harvest_window_start, harvest_window_end):
            ax.axvline(x=day, color="black", linestyle=":", alpha=0.5)

        # Today marker
        today = self.df.iloc[-1]
        ax.scatter(
            today["date"], today["cvgi"], color="darkgreen", s=120, label="Today"
        )

        # Annotate windows (current cycle)
        y_min = previous_year["cvgi"].min()
        ax.annotate(
            "Sowing Window",
            xy=(emergence, y_min),
            xytext=(emergence, y_min + 1.2),
            fontsize=9,
            color="blue",
            ha="center",
        )
        ax.annotate(
            "Flowering Window",
            xy=(peak, y_min),
            xytext=(peak, y_min + 1.2),
            fontsize=9,
            color="red",
            ha="center",
        )
        ax.annotate(
            "Harvest Window",
            xy=(harvest, y_min),
            xytext=(harvest, y_min + 1.2),
            fontsize=9,
            color="black",
            ha="center",
        )

        # ── Next-season predicted windows ──────────────────────────────
        next_season = self.predict_next_season()
        if next_season:
            ns_cfg = [
                ("sowing_window", "royalblue", "Next Sowing Window"),
                ("flowering_window", "tomato", "Next Flowering Window"),
                ("harvest_window", "dimgray", "Next Harvest Window"),
            ]

            # Collect (timestamp, color, short_label) for the secondary axis
            ns_ticks = []  # list of (mdates numeric, color, "DD Mon\nYYYY")

            for key, color, label in ns_cfg:
                w_start, w_end = next_season[key]
                ax.axvspan(
                    pd.Timestamp(w_start),
                    pd.Timestamp(w_end),
                    alpha=0.18,
                    color=color,
                    label=label,
                )
                for ts, side in [
                    (pd.Timestamp(w_start), "▶"),
                    (pd.Timestamp(w_end), "◀"),
                ]:
                    ns_ticks.append(
                        (mdates.date2num(ts), color, ts.strftime("%d %b\n%Y"))
                    )

            # ── Secondary x-axis (top) showing next-season window dates ──
            ax2 = ax.twiny()
            ax2.set_xlim(ax.get_xlim())  # keep same date range
            ax2.xaxis.set_ticks_position("top")
            ax2.xaxis.set_label_position("top")

            tick_positions = [t[0] for t in ns_ticks]
            tick_labels = [t[2] for t in ns_ticks]
            tick_colors = [t[1] for t in ns_ticks]

            ax2.set_xticks(tick_positions)
            ax2.set_xticklabels(tick_labels, fontsize=7, linespacing=1.3)

            # Color each tick label to match its window
            for tick, color in zip(ax2.get_xticklabels(), tick_colors):
                tick.set_color(color)

            # Thin dashed guide lines from top axis ticks down
            for pos, color in zip(tick_positions, tick_colors):
                ax2.axvline(pos, color=color, linewidth=0.6, linestyle="--", alpha=0.4)

            ax2.spines["top"].set_visible(False)
            ax2.tick_params(axis="x", length=4, width=0.8)
            ax2.set_xlabel(
                "Next Season Window Dates", fontsize=9, labelpad=6, color="dimgray"
            )

        # Format x-axis with actual dates
        date_format = mdates.DateFormatter("%b %Y")
        ax.xaxis.set_major_formatter(date_format)
        ax.figure.autofmt_xdate()

        # Labels and legend
        ax.set_xlabel("Date", fontsize=12)
        ax.set_ylabel("Combined Vegetation signal", fontsize=12)
        ax.set_title(
            f"Crop Growth: Previous Year vs. Predicted Season{title_suffix}",
            fontsize=13,
        )

        ax.grid(False)
        ax.spines["top"].set_visible(False)
        ax.spines["right"].set_visible(False)
        ax.legend(loc="upper left", fontsize=10)

        if standalone:
            plt.tight_layout()
            plt.show()


# Main to initialise the engine
if __name__ == "__main__":
    from concurrent.futures import ThreadPoolExecutor, as_completed

    def run_engine(csv_path):
        eng = VegetationIntelligenceEngine(csv_path)
        insight = eng.generate_insight()
        return eng, insight

    # paths = [
    #     r"E:\dataV\play\GIS\satellite_stats_output_2\merged_satellite_data.csv",
    #     r"E:\dataV\play\GIS\satellite_stats_output_1\merged_satellite_data.csv",
    # ]
    paths = [r"C:\Users\Adnaan\Downloads\data.csv"]


    # Run both engines in parallel (data loading + processing)
    results = {}
    with ThreadPoolExecutor(max_workers=2) as executor:
        future_to_path = {executor.submit(run_engine, p): p for p in paths}
        for future in as_completed(future_to_path):
            path = future_to_path[future]
            results[path] = future.result()

    # Print results
    for i, path in enumerate(paths, 1):
        eng, insight = results[path]
        print(f"Engine {i}:", insight)
        print(eng.cycles)
        print("=" * 100)

    # Show both plots side-by-side in a single figure
    fig, axes = plt.subplots(1, 2, figsize=(22, 7), facecolor="white")
    fig.patch.set_facecolor("white")
    for ax, path, label in zip(axes, paths, [" — Engine 1", " — Engine 2"]):
        eng, _ = results[path]
        eng.plot_phenology(ax=ax, title_suffix=label)
    plt.tight_layout()
    plt.show()
