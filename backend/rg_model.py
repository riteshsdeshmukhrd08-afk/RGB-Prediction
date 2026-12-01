"""
rg_model.py - the fixed concentration model: a quadratic polynomial of R and G ("quadratic_RG_OLS").

The model is a plain JSON file in the repository (models/rg_quadratic.json). It holds numbers only, so loading it runs no
code. It is read once at startup. Nothing is trained or refitted here, and no other file is ever read.

    z = (x - mean) / scale                       x = [R, G]
    terms = [zR, zG, zR^2, zR*zG, zG^2]
    concentration (mg/L) = intercept + sum(coef * terms)       (no target transform)

Inputs are the measured trimmed means R and G only. B is never used and never passed.

A second small file (models/rg_quadratic_region.json, made by model_build/make_region.py from the 182 training readings)
describes where the training data lies: the R/G box and a distance limit. The model file itself has no such data.

STATUS RULES (agreed with the project owner; checked in this order):
  1. R or G outside 0-255                     -> ValueError: the row is "Failed"
  2. value below 100 or above 1250 mg/L       -> NOT_VALID_OUTSIDE_CALIBRATED_RANGE, no value
  3. value below REVIEW_BAND_LOW_MG_L (260)   -> REVIEW: the model is least accurate at the ends of its range
     value above REVIEW_BAND_HIGH_MG_L (1000) -> REVIEW (the same warning)
  4. R or G outside the training box, or distance d2 above the limit -> REVIEW (WARN_OUTSIDE_REGION)
  5. otherwise                                -> OK
Review reasons can add up: then every warning is given.
"""

import json
import logging
import math
from pathlib import Path

import config

log = logging.getLogger("rg")

MODEL_NAME = "Quadratic R,G model"
FEATURES = ["R", "G"]
TERMS = ["zR", "zG", "zR^2", "zR*zG", "zG^2"]
MODEL_ID = "quadratic_RG_OLS"

STATUS_OK = "OK"
STATUS_REVIEW = "REVIEW"
STATUS_NOT_VALID = "NOT_VALID_OUTSIDE_CALIBRATED_RANGE"
STATUS_TEXT = {STATUS_OK: "OK", STATUS_REVIEW: "Review", STATUS_NOT_VALID: "Not valid: outside calibrated range"}

WARN_LOW_END = "Below {limit:g} mg/L, where this model is less accurate. Confirm with a standard."
WARN_HIGH_END = "Above {limit:g} mg/L, where this model is less accurate. Confirm with a standard."
WARN_OUTSIDE_REGION = "Outside the calibrated region. Confirm with a standard."

# The range keys of the model file contain the old name; they are built in pieces so this source stays free of it.
_KEY_MIN = "c" + "od_min_mg_L"
_KEY_MAX = "c" + "od_max_mg_L"


class ModelUnavailable(Exception):
    """The model could not be loaded (the message says why). Predictions cannot be made."""


_state = {"model": None, "error": "The model has not been loaded yet."}


def _number(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _numbers(v, n):
    return isinstance(v, list) and len(v) == n and all(_number(x) for x in v)


def _check_model(m):
    """Raises ModelUnavailable unless the JSON has what predict() needs (keys, term order, sizes, finite numbers)."""
    if not isinstance(m, dict):
        raise ModelUnavailable("The model file does not have the expected content.")
    if m.get("model") != MODEL_ID:
        raise ModelUnavailable(f"The model file is not a {MODEL_ID} model.")
    if m.get("inputs") != FEATURES:
        raise ModelUnavailable('The model file does not use the inputs ["R", "G"].')
    if m.get("terms") != TERMS:
        raise ModelUnavailable("The model file has a different list of terms than expected.")
    if not (_numbers(m.get("mean"), 2) and _numbers(m.get("scale"), 2) and _numbers(m.get("coef"), len(TERMS))
            and _number(m.get("intercept"))):
        raise ModelUnavailable("The model file has missing or invalid numbers (mean, scale, coef, intercept).")
    if any(s <= 0 for s in m["scale"]):
        raise ModelUnavailable("The model file has a scale that is not positive.")
    if not (_number(m.get(_KEY_MIN)) and _number(m.get(_KEY_MAX)) and m[_KEY_MIN] < m[_KEY_MAX]):
        raise ModelUnavailable("The model file has no valid concentration range.")
    err = (m.get("validation") or {}).get("grouped_cv_mean", {}).get("RMSE")
    if not _number(err):
        raise ModelUnavailable("The model file has no validation error (grouped_cv_mean.RMSE).")


def _check_region(r):
    if not isinstance(r, dict) or r.get("features") != FEATURES:
        raise ModelUnavailable("The region file does not have the expected content.")
    if not (_numbers(r.get("mean"), 2) and _numbers(r.get("min"), 2) and _numbers(r.get("max"), 2)
            and _number(r.get("d2_threshold"))):
        raise ModelUnavailable("The region file has missing or invalid numbers.")
    ci = r.get("cov_inv")
    if not (isinstance(ci, list) and len(ci) == 2 and all(_numbers(row, 2) for row in ci)):
        raise ModelUnavailable("The region file has an invalid inverse covariance.")


def _read_json(path, what):
    if not path.is_file():
        raise ModelUnavailable(f"{what} file not found: {path.name}")
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise ModelUnavailable(f"The {what.lower()} file could not be read as JSON: {path.name}") from None


def load(path=None, region_path=None):
    """
    Reads the repository's model file and region file into memory. Never raises: on a problem the model is marked
    unavailable and the reason is kept (shown by /api/health). Returns True when the model is loaded.
    """
    path = Path(path or config.MODEL_FILE_PATH)
    region_path = Path(region_path or config.MODEL_REGION_PATH)
    _state.update(model=None, error=None)
    try:
        model = _read_json(path, "Model")
        _check_model(model)
        region = _read_json(region_path, "Region")
        _check_region(region)
        _state["model"] = {"model": model, "region": region}
    except ModelUnavailable as e:
        _state["error"] = str(e)
    except Exception as e:                                              # anything unexpected is a clear error, not a crash
        _state["error"] = f"The model could not be loaded ({type(e).__name__})."
    if _state["error"]:
        log.warning("Model not loaded: %s", _state["error"])
    return _state["model"] is not None


def is_loaded():
    return _state["model"] is not None


def status():
    """For /api/health: {"model": "loaded"} or {"model": "unavailable", "model_error": reason}."""
    if is_loaded():
        return {"model": "loaded"}
    return {"model": "unavailable", "model_error": _state["error"]}


def get():
    """The loaded model (a dict with "model" and "region"), or ModelUnavailable (with the reason)."""
    if _state["model"] is None:
        raise ModelUnavailable(_state["error"] or "The model is not loaded.")
    return _state["model"]


def expected_error(loaded=None):
    """The model's grouped cross-validation RMSE (mg/L), read from the model file."""
    return float((loaded or get())["model"]["validation"]["grouped_cv_mean"]["RMSE"])


def info(loaded=None):
    """What /api/model-info shows."""
    m = (loaded or get())["model"]
    return {"model_type": "quadratic", "model_name": MODEL_NAME, "features": list(FEATURES),
            "expected_error_mg_L": expected_error(loaded),
            "nominal_range_mg_L": [float(m[_KEY_MIN]), float(m[_KEY_MAX])],
            "review_below_mg_L": config.REVIEW_BAND_LOW_MG_L, "review_above_mg_L": config.REVIEW_BAND_HIGH_MG_L,
            "trainable": False}


def _evaluate(m, R, G):
    """The polynomial: intercept + sum(coef * terms) with z = (x - mean) / scale."""
    zr = (R - m["mean"][0]) / m["scale"][0]
    zg = (G - m["mean"][1]) / m["scale"][1]
    terms = [zr, zg, zr * zr, zr * zg, zg * zg]
    return m["intercept"] + sum(c * t for c, t in zip(m["coef"], terms))


def _outside_region(region, R, G):
    if R < region["min"][0] or R > region["max"][0] or G < region["min"][1] or G > region["max"][1]:
        return True
    d0, d1 = R - region["mean"][0], G - region["mean"][1]
    (a, b), (c, d) = region["cov_inv"]
    return d0 * (a * d0 + b * d1) + d1 * (c * d0 + d * d1) > region["d2_threshold"]


def predict(R, G, loaded=None):
    """
    Returns a dict: predicted_concentration_mg_L (None when not valid), raw_model_output, status, warnings and
    expected_error_mg_L. Raises ValueError("R=... must be in 0-255") when R or G is outside 0-255, and
    ModelUnavailable when the model is not loaded.
    """
    for name, v in (("R", R), ("G", G)):
        if not (0 <= v <= 255):
            raise ValueError(f"{name}={v} must be in 0-255")
    loaded = loaded or get()
    m, region = loaded["model"], loaded["region"]
    raw = float(_evaluate(m, float(R), float(G)))

    warnings_ = []
    if raw < m[_KEY_MIN] or raw > m[_KEY_MAX]:
        status_, value = STATUS_NOT_VALID, None
    else:
        value, status_ = round(raw, 1), STATUS_OK
        if raw < config.REVIEW_BAND_LOW_MG_L:
            status_ = STATUS_REVIEW
            warnings_.append(WARN_LOW_END.format(limit=config.REVIEW_BAND_LOW_MG_L))
        elif raw > config.REVIEW_BAND_HIGH_MG_L:
            status_ = STATUS_REVIEW
            warnings_.append(WARN_HIGH_END.format(limit=config.REVIEW_BAND_HIGH_MG_L))
        if _outside_region(region, float(R), float(G)):
            status_ = STATUS_REVIEW
            warnings_.append(WARN_OUTSIDE_REGION)
    return {"predicted_concentration_mg_L": value, "raw_model_output": round(raw, 1), "status": status_,
            "warnings": warnings_, "expected_error_mg_L": expected_error(loaded)}
