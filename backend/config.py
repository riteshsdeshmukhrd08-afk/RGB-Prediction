"""
config.py - settings read from the environment (.env file).

Other files do `import config` and use e.g. `config.MAX_FILES`.
Secrets (Mongo password, Cloudinary keys) live only in .env and are never printed.
"""

import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent          # the backend folder
load_dotenv(BASE_DIR / ".env")                       # does nothing if .env is missing


def _int_env(name, default):
    try:
        return max(1, int(os.getenv(name, default)))
    except ValueError:
        return default


# MongoDB
MONGODB_URI = os.getenv("MONGODB_URI", "")
MONGODB_DB = os.getenv("MONGODB_DB", "rgb_measure")

# Cloudinary: either CLOUDINARY_URL, or the three separate values (read in storage.py)
CLOUDINARY_URL = os.getenv("CLOUDINARY_URL", "")
CLOUDINARY_CLOUD_NAME = os.getenv("CLOUDINARY_CLOUD_NAME", "")
CLOUDINARY_API_KEY = os.getenv("CLOUDINARY_API_KEY", "")
CLOUDINARY_API_SECRET = os.getenv("CLOUDINARY_API_SECRET", "")

# CORS: comma-separated list of allowed website addresses
FRONTEND_ORIGINS = [o.strip().rstrip("/") for o in os.getenv("FRONTEND_ORIGIN", "http://localhost:5173").split(",")
                    if o.strip()]

# Limits
MAX_FILE_MB = _int_env("MAX_FILE_MB", 20)
MAX_FILES = _int_env("MAX_FILES", 200)
WORKERS = _int_env("WORKERS", 2)                  # photos measured at the same time
MAX_PDF_PAGES = _int_env("MAX_PDF_PAGES", 50)

# Folder that holds concentration_model.json (a relative path is relative to the backend folder)
MODEL_DIR = (BASE_DIR / os.getenv("MODEL_DIR", "model")).resolve()

# The prediction model: ONE JSON file in the repository (a quadratic polynomial of R and G, numbers only), read once at
# startup, plus a small file with the region of the training data. Both paths are read from .env at deploy time (a
# relative path is relative to the backend folder); no request can set them.
MODEL_FILE_PATH = (BASE_DIR / os.getenv("MODEL_FILE_PATH", "models/rg_quadratic.json")).resolve()
MODEL_REGION_PATH = (BASE_DIR / os.getenv("MODEL_REGION_PATH", "models/rg_quadratic_region.json")).resolve()
# Predictions below / above these values are marked Review: the model's error is largest at both ends of its range.
REVIEW_BAND_LOW_MG_L = 260.0
REVIEW_BAND_HIGH_MG_L = 1000.0

# LEGACY (not used by the app): the earlier ANN file and its SHA-256 pin, kept only for ann_v1_1.py and its tests.
MODEL_BUNDLE_PATH = (BASE_DIR / os.getenv("MODEL_BUNDLE_PATH", "models/ann_v1_1.joblib")).resolve()
MODEL_BUNDLE_SHA256 = "4e8f68f35e0dddd0af85533c835dc573324539d30fb2b1eea94aa98b4970aa55"

# Which concentration model gives the predictions: "quadratic" (default; the fixed model, cannot be trained)
# or "linear" (the model trained in the app from a CSV or XLSX). Read when a request is handled.
MODEL_TYPES = ("quadratic", "linear")
MODEL_TYPE = os.getenv("MODEL_TYPE", "quadratic").strip().lower() or "quadratic"
if MODEL_TYPE not in MODEL_TYPES:
    raise ValueError(f"MODEL_TYPE must be 'quadratic' or 'linear', got {MODEL_TYPE!r} (check backend/.env)")
