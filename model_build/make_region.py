"""
Offline helper (the web app never runs this): computes the "training region" of the quadratic model from its training
readings and writes backend/models/rg_quadratic_region.json.

The region is what the app uses to mark a reading as Review when R and G lie far from the data:
  * box:      the smallest and largest R and G of the training readings
  * distance: Mahalanobis d2 = (x - mean) . cov_inv . (x - mean), with the sample covariance (ddof=1);
              the limit is the 99 % point of the chi-square distribution with 2 degrees of freedom (9.2103)

Usage:  python model_build/make_region.py "path/to/training_readings.csv"
The CSV needs the columns R and G. Nothing is trained or changed in the model file.
"""

import hashlib
import json
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd

src = Path(sys.argv[1])
df = pd.read_csv(src).dropna(subset=["R", "G"])
X = df[["R", "G"]].to_numpy(float)
mean = X.mean(axis=0)
cov_inv = np.linalg.inv(np.cov(X.T))
out = {
    "source_file": src.name,
    "source_sha256": hashlib.sha256(src.read_bytes()).hexdigest(),
    "n_rows": int(len(X)),
    "features": ["R", "G"],
    "mean": mean.tolist(),
    "cov_inv": cov_inv.tolist(),
    "d2_threshold": -2 * math.log(0.01),          # chi-square, 2 degrees of freedom, 99 %
    "min": X.min(axis=0).tolist(),
    "max": X.max(axis=0).tolist(),
    "method": "sample covariance (ddof=1); limit = chi-square 99 % point, 2 degrees of freedom",
}
target = Path(__file__).resolve().parent.parent / "backend" / "models" / "rg_quadratic_region.json"
target.write_text(json.dumps(out, indent=2) + "\n", encoding="utf-8")
print("wrote", target, "from", out["n_rows"], "rows")
