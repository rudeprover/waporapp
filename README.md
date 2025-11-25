# WaPOR v3 Streamlit Downloader

A minimal Streamlit app that:
- Takes an AOI (zipped Shapefile or GeoJSON)
- Downloads WaPOR v3 rasters for a fixed variable and period
- Computes zonal means over the AOI
- Returns a CSV time series

## Run locally

```bash
pip install -r requirements.txt
streamlit run app.py
