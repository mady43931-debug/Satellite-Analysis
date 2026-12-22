Satellite solar power forecasting
=================================

Submission contents
  Satellite_Analysis.pptx    Final presentation
  analysis.py               Complete reproducible analysis
  Satellite_Analysis.ipynb  Google Colab notebook
  AD_Challenge.zip          Original datasets supplied with the assignment
  Technical_Decision_Log.md Technical decisions, evidence and limitations
  results/                  Generated metrics, predictions and diagnostic plots

Run on Windows
  1. Extract this submission ZIP to a folder.
  2. Open that folder in File Explorer.
  3. Click the address bar, type powershell, and press Enter.
  4. Run

     py analysis.py --archive AD_Challenge.zip --out results

  If py is unavailable, install Python 3 from python.org and use
     python analysis.py --archive AD_Challenge.zip --out results

No third-party Python packages are required. The script reads the original
CSV and XLSX directly from the ZIP. It writes results.json, test_predictions.csv,
forecast.svg and errors.svg. Open the SVG files in a browser.

The forecast is a rolling one-step prediction of the next five-minute mean.

Google Colab
  1. Extract the submission ZIP.
  2. Open https://colab.research.google.com and upload Satellite_Analysis.ipynb.
  3. Run the cells in order. When prompted, upload AD_Challenge.zip.
  4. The notebook displays metrics and plots and offers a results download.
The supplied data end on May 27. See the decision log for assumptions and limits.
Add your team names to the presentation cover before submission if required.
