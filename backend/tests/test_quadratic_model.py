"""
The quadratic model (rg_model.py): loading, the polynomial checked by hand, the status rules, 503 when the model
is unavailable, MODEL_TYPE, and the compare endpoint. Expected values are worked out here from the numbers in the
JSON file, not taken from the code under test.
"""

import json
import math

import pandas as pd
import pytest

import config
import measure_service
import rg_model
from conftest import make_photo_png, train, upload

MODEL = json.loads(config.MODEL_FILE_PATH.read_text(encoding="utf-8"))
REGION = json.loads(config.MODEL_REGION_PATH.read_text(encoding="utf-8"))
MEAN_R, MEAN_G = MODEL["mean"]
SCALE_R, SCALE_G = MODEL["scale"]
B0 = MODEL["intercept"]
C_ZR, C_ZG, C_ZR2, C_ZRG, C_ZG2 = MODEL["coef"]


@pytest.fixture
def loaded():
    assert rg_model.load(), rg_model.status()
    return rg_model.get()


def by_hand(zr, zg):
    """intercept + coef . [zR, zG, zR^2, zR*zG, zG^2], written out term by term."""
    return B0 + C_ZR * zr + C_ZG * zg + C_ZR2 * zr ** 2 + C_ZRG * zr * zg + C_ZG2 * zg ** 2


def at_z(zr, zg):
    return MEAN_R + zr * SCALE_R, MEAN_G + zg * SCALE_G


class Fixed:
    """Replaces the polynomial with one value, to test the status rules at exact concentrations."""
    def __init__(self, monkeypatch, value):
        monkeypatch.setattr(rg_model, "_evaluate", lambda m, R, G: value)


INSIDE = (MEAN_R, MEAN_G)                      # the middle of the training data: inside the region


# ------------------------------------------------------------------ the file and the polynomial
def test_the_file_has_the_model_the_task_describes():
    assert MODEL["model"] == "quadratic_RG_OLS" and MODEL["inputs"] == ["R", "G"]
    assert MODEL["terms"] == ["zR", "zG", "zR^2", "zR*zG", "zG^2"]
    assert B0 == 634.5216108302475 and MODEL["validation"]["n_rows"] == 182
    assert REGION["n_rows"] == 182 and REGION["features"] == ["R", "G"]


def test_loads_and_reports(loaded):
    assert rg_model.status() == {"model": "loaded"}
    info = rg_model.info()
    assert info == {"model_type": "quadratic", "model_name": "Quadratic R,G model", "features": ["R", "G"],
                    "expected_error_mg_L": MODEL["validation"]["grouped_cv_mean"]["RMSE"],
                    "nominal_range_mg_L": [100.0, 1250.0], "review_below_mg_L": 260.0, "review_above_mg_L": 1000.0,
                    "trainable": False}


@pytest.mark.parametrize("zr,zg,expected", [
    (0, 0, 634.5216108302475),                                                    # the intercept alone
    (1, 0, 634.5216108302475 - 260.50268778010843 - 22.62852485040364),           # intercept + zR + zR^2
    (0, 1, 634.5216108302475 + 53.574286633624595 - 16.54421191838636),           # intercept + zG + zG^2
    (1, 1, 634.5216108302475 - 260.50268778010843 + 53.574286633624595 - 22.62852485040364
           - 1.168623739075386 - 16.54421191838636),                              # all five terms
    (-1, 2, 634.5216108302475 + 260.50268778010843 + 2 * 53.574286633624595 - 22.62852485040364
            + 2 * 1.168623739075386 - 4 * 16.54421191838636),
])
def test_polynomial_matches_the_hand_calculation(loaded, zr, zg, expected, monkeypatch):
    assert by_hand(zr, zg) == pytest.approx(expected, abs=1e-9)                   # the hand sums agree with each other
    r, g = at_z(zr, zg)
    assert rg_model._evaluate(loaded["model"], r, g) == pytest.approx(expected, abs=1e-8)
    assert round(expected, 1) == pytest.approx(351.4 if (zr, zg) == (1, 0) else round(expected, 1))


def test_polynomial_for_realistic_readings(loaded):
    for (r, g), value in [((190.54, 165.49), 660.9), ((185.85, 163.78), 699.8), ((192.28, 168.24), 658.0)]:
        zr, zg = (r - MEAN_R) / SCALE_R, (g - MEAN_G) / SCALE_G
        assert rg_model.predict(r, g)["raw_model_output"] == pytest.approx(by_hand(zr, zg), abs=0.05)
        assert rg_model.predict(r, g)["predicted_concentration_mg_L"] == value


def test_no_target_transform_and_b_is_never_an_input():
    import inspect
    assert list(inspect.signature(rg_model.predict).parameters) == ["R", "G", "loaded"]
    assert "B" not in MODEL["inputs"]


# ------------------------------------------------------------------ status rules
@pytest.mark.parametrize("value,status,shown", [
    (99.9, "NOT_VALID_OUTSIDE_CALIBRATED_RANGE", False), (-5.0, "NOT_VALID_OUTSIDE_CALIBRATED_RANGE", False),
    (1250.1, "NOT_VALID_OUTSIDE_CALIBRATED_RANGE", False), (2000.0, "NOT_VALID_OUTSIDE_CALIBRATED_RANGE", False),
    (100.0, "REVIEW", True), (259.9, "REVIEW", True), (260.0, "OK", True), (500.0, "OK", True), (1000.0, "OK", True),
    (1000.1, "REVIEW", True), (1250.0, "REVIEW", True)])
def test_status_for_a_value_inside_the_region(loaded, monkeypatch, value, status, shown):
    Fixed(monkeypatch, value)
    res = rg_model.predict(*INSIDE, loaded)
    assert res["status"] == status and (res["predicted_concentration_mg_L"] is not None) == shown
    if status == "REVIEW":
        assert len(res["warnings"]) == 1 and "less accurate" in res["warnings"][0]
    if status == "OK":
        assert res["warnings"] == []


def test_review_warnings_name_the_limit(loaded, monkeypatch):
    Fixed(monkeypatch, 150.0)
    assert rg_model.predict(*INSIDE, loaded)["warnings"] == ["Below 260 mg/L, where this model is less accurate. Confirm with a standard."]
    Fixed(monkeypatch, 1100.0)
    assert rg_model.predict(*INSIDE, loaded)["warnings"] == ["Above 1000 mg/L, where this model is less accurate. Confirm with a standard."]


def test_not_valid_has_no_value_and_no_review_warning(loaded, monkeypatch):
    Fixed(monkeypatch, 50.0)
    res = rg_model.predict(100, 100, loaded)                                      # far outside the region too
    assert res["status"] == "NOT_VALID_OUTSIDE_CALIBRATED_RANGE"
    assert res["predicted_concentration_mg_L"] is None and res["warnings"] == []


@pytest.mark.parametrize("rg", [(137.0, 163.0), (239.0, 163.0), (191.0, 154.0), (191.0, 172.0)])
def test_outside_the_training_box_is_review(loaded, monkeypatch, rg):
    Fixed(monkeypatch, 500.0)
    assert rg[0] < REGION["min"][0] or rg[0] > REGION["max"][0] or rg[1] < REGION["min"][1] or rg[1] > REGION["max"][1]
    res = rg_model.predict(*rg, loaded)
    assert res["status"] == "REVIEW" and res["warnings"] == ["Outside the calibrated region. Confirm with a standard."]
    assert res["predicted_concentration_mg_L"] == 500.0


def test_the_distance_check_alone_gives_review(loaded, monkeypatch):
    Fixed(monkeypatch, 500.0)
    corner = (REGION["max"][0], REGION["max"][1])                                 # a corner of the box, far from the data (R and G fall together)
    d = [corner[0] - REGION["mean"][0], corner[1] - REGION["mean"][1]]
    (a, b), (c, e) = REGION["cov_inv"]
    d2 = d[0] * (a * d[0] + b * d[1]) + d[1] * (c * d[0] + e * d[1])
    assert d2 > REGION["d2_threshold"] and corner[0] <= REGION["max"][0] and corner[1] <= REGION["max"][1]   # the premise: inside the box, so only the distance fails
    assert rg_model.predict(*corner, loaded)["warnings"] == ["Outside the calibrated region. Confirm with a standard."]
    assert rg_model.predict(*INSIDE, loaded)["status"] == "OK"
    assert REGION["d2_threshold"] == pytest.approx(-2 * math.log(0.01))           # chi-square 99 %, 2 degrees of freedom


def test_review_reasons_add_up(loaded, monkeypatch):
    Fixed(monkeypatch, 1100.0)
    res = rg_model.predict(100, 100, loaded)
    assert res["status"] == "REVIEW"
    assert res["warnings"] == ["Above 1000 mg/L, where this model is less accurate. Confirm with a standard.",
                               "Outside the calibrated region. Confirm with a standard."]


@pytest.mark.parametrize("rg", [(300, 163), (191, 300), (-1, 163), (191, 255.5), (float("nan"), 163)])
def test_r_or_g_outside_0_255_raises(loaded, rg):
    with pytest.raises(ValueError, match="must be in 0-255"):
        rg_model.predict(*rg, loaded)


def test_failed_row_when_r_is_300_and_the_job_goes_on(loaded, tmp_path, monkeypatch):
    path = tmp_path / "p.png"
    path.write_bytes(make_photo_png())
    m = {"trim_R": 300.0, "trim_G": 163.0, "trim_B": 40.0, "valid_pixels": 5000, "status": "ok", "clip_frac": 0.0,
         "std_R": 1.0, "std_G": 1.0, "std_B": 1.0, "roi_w": 90}
    monkeypatch.setattr(measure_service, "measure_photo", lambda p: (m, None))
    row, qc = measure_service.analyze_image(path, None, "quadratic")
    assert row["status"] == "failed" and row["error"] == "R=300.0 must be in 0-255" and qc is None
    assert row["predicted_concentration_mg_L"] is None


def test_model_not_loaded_raises(monkeypatch):
    monkeypatch.setitem(rg_model._state, "model", None)
    monkeypatch.setitem(rg_model._state, "error", "gone")
    with pytest.raises(rg_model.ModelUnavailable, match="gone"):
        rg_model.predict(191, 163)


# ------------------------------------------------------------------ the model is unavailable
def broken(tmp_path, monkeypatch, kind):
    """Points the config at a damaged copy of the model (call BEFORE the client starts). Returns the expected reason."""
    model_copy, region_copy = dict(MODEL), dict(REGION)
    reason = "not found"
    if kind == "missing":
        monkeypatch.setattr(config, "MODEL_FILE_PATH", tmp_path / "nothing.json")
        return reason
    if kind == "invalid_json":
        bad = tmp_path / "m.json"
        bad.write_text("{ not json", encoding="utf-8")
        monkeypatch.setattr(config, "MODEL_FILE_PATH", bad)
        return "JSON"
    if kind == "wrong_model":
        model_copy["model"] = "something_else"; reason = "quadratic_RG_OLS"
    elif kind == "wrong_terms":
        model_copy["terms"] = ["zG", "zR", "zR^2", "zR*zG", "zG^2"]; reason = "terms"
    elif kind == "wrong_inputs":
        model_copy["inputs"] = ["R", "G", "B"]; reason = "inputs"
    elif kind == "short_coef":
        model_copy["coef"] = model_copy["coef"][:4]; reason = "numbers"
    elif kind == "zero_scale":
        model_copy["scale"] = [0.0, 1.0]; reason = "scale"
    elif kind == "no_range":
        del model_copy[rg_model._KEY_MAX]; reason = "range"
    elif kind == "no_validation":
        model_copy["validation"] = {}; reason = "validation"
    if kind == "region_missing":
        monkeypatch.setattr(config, "MODEL_REGION_PATH", tmp_path / "nothing.json")
        return "Region file not found"
    f = tmp_path / "m.json"
    f.write_text(json.dumps(model_copy), encoding="utf-8")
    monkeypatch.setattr(config, "MODEL_FILE_PATH", f)
    return reason


KINDS = ["missing", "invalid_json", "wrong_model", "wrong_terms", "wrong_inputs", "short_coef", "zero_scale",
         "no_range", "no_validation", "region_missing"]


@pytest.fixture(params=KINDS)
def bad_model(request, tmp_path, monkeypatch):
    return broken(tmp_path, monkeypatch, request.param)


def test_unavailable_model_is_reported_and_jobs_get_503(bad_model, client):
    health = client.get("/api/health")
    assert health.status_code == 200
    body = health.json()
    assert body["model"] == "unavailable" and bad_model in body["model_error"] and body["model_type"] == "quadratic"
    r = upload(client, [("tube.png", make_photo_png())])
    assert r.status_code == 503 and bad_model in r.json()["detail"]
    assert client.get("/api/model-info").status_code == 503
    assert client.get("/api/jobs").status_code == 200                              # the rest of the app works


def test_unavailable_model_makes_compare_report_it_not_crash(bad_model, client):
    df = pd.DataFrame({"concentration_ppm": [500.0], "R": [190.0], "G": [165.0]})
    r = client.post("/api/compare", files={"file": ("k.csv", df.to_csv(index=False).encode(), "text/csv")})
    assert r.status_code == 200
    body = r.json()
    assert body["models"]["quadratic"]["available"] is False and body["models"]["quadratic"]["n_valid"] == 0
    assert any("not available" in w for w in body["warnings"])


def test_the_loader_reads_only_the_repository_files():
    import inspect
    import main
    assert "rg_model.load()" in inspect.getsource(main.lifespan)                  # loaded at startup, by no route
    src = inspect.getsource(rg_model)
    assert "config.MODEL_FILE_PATH" in src and "config.MODEL_REGION_PATH" in src
    assert "joblib" not in src and "pickle" not in src and "sklearn" not in src      # numbers only: no code is loaded


# ------------------------------------------------------------------ MODEL_TYPE
def test_quadratic_mode_refuses_training_with_409(client):
    r = train(client, "t.csv", b"concentration_ppm,R,G\n1,2,3\n")
    assert r.status_code == 409
    assert r.json()["detail"] == ("The prediction model is fixed and cannot be trained here. "
                                  "Set MODEL_TYPE=linear to train the linear model.")


def test_model_info_endpoint(client, loaded):
    r = client.get("/api/model-info")
    assert r.status_code == 200 and r.json() == rg_model.info(loaded)


def test_linear_mode_needs_no_quadratic_model(client, monkeypatch):
    monkeypatch.setattr(config, "MODEL_TYPE", "linear")
    body = client.get("/api/health").json()
    assert body["model_type"] == "linear" and body["model"] == "missing"
    info = client.get("/api/model-info").json()
    assert info["model_type"] == "linear" and info["trainable"] is True


def test_an_old_model_type_value_is_refused():
    import importlib
    import os
    old = os.environ.get("MODEL_TYPE")
    os.environ["MODEL_TYPE"] = "ann"
    try:
        with pytest.raises(ValueError, match="MODEL_TYPE"):
            importlib.reload(config)
    finally:
        if old is None:
            del os.environ["MODEL_TYPE"]
        else:
            os.environ["MODEL_TYPE"] = old
        importlib.reload(config)


# ------------------------------------------------------------------ compare, jobs
def test_compare_hand_calculated(client, loaded):
    pts = [(190.54, 165.49), (185.85, 163.78), (192.28, 168.24)]
    offsets = [10.0, -20.0, 30.0]                                                  # known = prediction + offset
    rows = [{"file_name": f"f{i}.jpg", "concentration_ppm": rg_model.predict(r, g, loaded)["predicted_concentration_mg_L"] + off,
             "R": r, "G": g} for i, ((r, g), off) in enumerate(zip(pts, offsets))]
    rows.append({"file_name": "low.jpg", "concentration_ppm": 0.0, "R": 238, "G": 170})        # -2.6: not valid
    r = client.post("/api/compare", files={"file": ("k.csv", pd.DataFrame(rows).to_csv(index=False).encode(), "text/csv")})
    assert r.status_code == 200
    q = r.json()["models"]["quadratic"]
    assert q["n_rows"] == 4 and q["n_valid"] == 3 and q["n_unpredicted"] == 1
    assert q["mae"] == pytest.approx(20.0, abs=1e-3)                                # (10 + 20 + 30) / 3
    assert q["rmse"] == pytest.approx(((100 + 400 + 900) / 3) ** 0.5, abs=1e-3)     # 21.6025
    assert q["model_name"] == "Quadratic R,G model" and r.json()["models"]["linear"]["available"] is False
    last = r.json()["rows"][3]
    assert last["quadratic_predicted"] is None and last["quadratic_status"] == "NOT_VALID_OUTSIDE_CALIBRATED_RANGE"


def test_a_job_completes_with_no_linear_model_file(client):
    assert not config.MODEL_DIR.exists()
    r = upload(client, [("tube.png", make_photo_png())])
    assert r.status_code == 202
    job_id = r.json()["job_id"]
    assert client.get(f"/api/jobs/{job_id}").json()["status"] == "done"
    row = client.get(f"/api/jobs/{job_id}/results").json()["results"][0]
    assert row["status"] == "ok" and row["expected_error_mg_L"] == pytest.approx(19.9959, abs=1e-3)
    expected = rg_model.predict(row["R"], row["G"])
    assert row["predicted_concentration_mg_L"] == expected["predicted_concentration_mg_L"]
    assert row["model_status"] == expected["status"]
