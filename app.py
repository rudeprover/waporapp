import os
import io
import glob
import tempfile
from datetime import datetime
import re

import streamlit as st
import geopandas as gpd
import rasterio
from rasterio.mask import mask
import numpy as np
import pandas as pd

from wapordl import wapor_map  # assumes wapordl is installed in your env


# ----------------- Helpers ----------------- #

def save_uploaded_to_temp(uploaded_file) -> str:
    """Save the uploaded file to a temporary directory and return its path."""
    tmp_dir = tempfile.mkdtemp()
    file_path = os.path.join(tmp_dir, uploaded_file.name)
    with open(file_path, "wb") as f:
        f.write(uploaded_file.read())
    return file_path


def to_geojson_path(any_vector_path: str) -> str:
    """
    Read any supported vector file (shapefile/geojson) and write as GeoJSON.
    Return the GeoJSON path for wapor_map.
    """
    gdf = gpd.read_file(any_vector_path)
    # if multiple geometries, dissolve into a single region
    if len(gdf) > 1:
        gdf = gdf.dissolve().reset_index(drop=True)

    tmp_dir = tempfile.mkdtemp()
    geojson_path = os.path.join(tmp_dir, "region.geojson")
    gdf.to_file(geojson_path, driver="GeoJSON")
    return geojson_path


def parse_date_from_filename(path: str):
    """
    Try to recover a date from the WaPOR raster filename.
    This is heuristic but usually works for v3 naming.
    """
    fname = os.path.basename(path)

    # Common patterns: YYYY-MM-DD, YYYY-MM, YYYYMMDD, YYYY
    # Try explicit date patterns first
    patterns = [
        r"(20\d{2}-\d{2}-\d{2})",   # 2021-04-15
        r"(20\d{2}-\d{2})",         # 2021-04
        r"(20\d{6})",               # 20210415
        r"(20\d{2})",               # 2021
    ]

    for pat in patterns:
        m = re.search(pat, fname)
        if m:
            token = m.group(1)
            for fmt in ("%Y-%m-%d", "%Y-%m", "%Y%m%d", "%Y"):
                try:
                    dt = datetime.strptime(token, fmt)
                    # normalize month/year-only to first day
                    if fmt == "%Y":
                        return dt.date().replace(month=1, day=1)
                    if fmt == "%Y-%m":
                        return dt.date().replace(day=1)
                    return dt.date()
                except ValueError:
                    continue

    # Fallback: return None if nothing worked
    return None


def zonal_mean_for_raster(raster_path: str, geometry):
    """
    Compute mean of raster values inside a given geometry.
    geometry is a shapely geometry (or list of them).
    """
    with rasterio.open(raster_path) as src:
        if geometry is None:
            # full raster
            data = src.read(1)
            nodata = src.nodata
        else:
            data, transform = mask(src, [geometry], crop=True)
            data = data[0]
            nodata = src.nodata

    arr = data.astype("float64")
    if nodata is not None:
        arr[arr == nodata] = np.nan

    if np.all(np.isnan(arr)):
        return np.nan

    return float(np.nanmean(arr))


def build_timeseries_csv(region_geojson_path: str,
                         out_folder: str,
                         var_code: str,
                         period,
                         unit: str = "year"):
    """
    Call wapor_map for a single variable and period, then compute
    zonal mean per raster and return a CSV (bytes).
    """
    # Download rasters for the region
    fps = wapor_map(
        region_geojson_path,
        var_code,
        period,
        out_folder,
        separate_unscale=True,
        unit_conversion=unit,
    )

    # Read region geometry
    gdf = gpd.read_file(region_geojson_path)
    # dissolve all geometries to a single polygon (or multi-polygon)
    geom = gdf.geometry.unary_union

    records = []
    for fp in fps:
        date = parse_date_from_filename(fp)
        mean_val = zonal_mean_for_raster(fp, geom)

        records.append({
            "raster_path": fp,
            "variable": var_code,
            "date": date.isoformat() if date is not None else None,
            "mean_value": mean_val,
            "unit": unit,
        })

    df = pd.DataFrame(records).sort_values("date")

    csv_buffer = io.StringIO()
    df.to_csv(csv_buffer, index=False)
    return csv_buffer.getvalue()


# ----------------- Streamlit App ----------------- #

def main():
    st.title("WaPOR v3 Downloader (Shapefile → CSV)")
    st.write(
        "Upload a **zipped shapefile** (`.zip`) or a **GeoJSON** file for your area of interest.\n"
        "The app will download the same WaPOR v3 data as your notebook "
        "(variable `L2-AETI-A`, 2018–2023) and return a CSV of area-averaged values."
    )

    uploaded = st.file_uploader(
        "Upload AOI file (zipped shapefile or GeoJSON)",
        type=["zip", "geojson", "json"]
    )

    # Simple, fixed configuration matching your notebook
    var_code = "L2-AETI-A"
    period = ["2020-01-01", "2020-12-31"]

    if st.button("Download CSV for this AOI") and uploaded is not None:
        progress = st.progress(0)
        status_text = st.empty()

        try:
            status_text.text("Saving uploaded file...")
            vector_path = save_uploaded_to_temp(uploaded)
            progress.progress(15)

            status_text.text("Converting AOI to GeoJSON...")
            region_geojson = to_geojson_path(vector_path)
            progress.progress(30)

            # Set up output folder for WaPOR rasters
            tmp_out = tempfile.mkdtemp()
            status_text.text("Downloading WaPOR v3 rasters with wapordl (this may take a while)...")
            progress.progress(55)

            # Decide unit from code (same logic as notebook)
            if "-E" in var_code:
                unit = "day"
            elif "-D" in var_code:
                unit = "dekad"
            elif "-M" in var_code:
                unit = "month"
            elif "-A" in var_code:
                unit = "year"
            else:
                unit = "none"

            csv_text = build_timeseries_csv(
                region_geojson_path=region_geojson,
                out_folder=tmp_out,
                var_code=var_code,
                period=period,
                unit=unit,
            )

            progress.progress(95)
            status_text.text("Preparing CSV for download...")

            st.download_button(
                label="⬇️ Download CSV",
                data=csv_text,
                file_name="wapor_timeseries.csv",
                mime="text/csv",
            )

            progress.progress(100)
            status_text.text("Done.")

        except Exception as e:
            st.error(f"Something went wrong: {e}")

    elif uploaded is None:
        st.info("Please upload an AOI file to enable the download.")


if __name__ == "__main__":
    main()
