"""Persistent storage: storage configuration and seeding, scenario CRUD, saved runs, survival across a
service restart, and explicit (non-null) error reporting for filesystem failures."""

import json

import pytest
from fastapi.testclient import TestClient

import simulator.api as api_mod
import simulator.storage as storage_mod
from simulator.api import SimulationService, create_app
from simulator.scenario import load_scenario, read_builtin_scenario
from simulator.storage import BUILTIN_SCENARIO_DIR, StorageConfig, seed_builtin_scenarios

BUILTINS = sorted(p.stem for p in BUILTIN_SCENARIO_DIR.glob("*.json"))


def make_client(tmp_path, *, autosave=False, **kw):
    storage = StorageConfig.resolve(data_dir=tmp_path / "data", env={}).prepare()
    sim = load_scenario(read_builtin_scenario("scenario_a_basic_line", storage.scenario_dir))
    svc = SimulationService(sim, storage=storage, background=False, scenario_id="scenario_a_basic_line",
                            autosave=autosave)
    return TestClient(create_app(svc), **kw), svc


@pytest.fixture
def client(tmp_path):
    c, svc = make_client(tmp_path)
    with c:
        c.svc = svc
        yield c


def ok(r, code=200):
    assert r.status_code == code, r.text
    return r.json() if r.content else None


# ------------------------------------------------------------------ storage configuration
def test_storage_resolution_and_overrides(tmp_path):
    cfg = StorageConfig.resolve(env={"SIM_DATA_DIR": str(tmp_path)})
    assert (cfg.scenario_dir, cfg.checkpoint_dir, cfg.run_dir) == (
        tmp_path.resolve() / "scenarios", tmp_path.resolve() / "checkpoints", tmp_path.resolve() / "runs")
    cfg = StorageConfig.resolve(checkpoint_dir=tmp_path / "ck", env={"SIM_DATA_DIR": str(tmp_path),
                                                                     "SIM_RUN_DIR": str(tmp_path / "r")})
    assert cfg.checkpoint_dir == (tmp_path / "ck").resolve() and cfg.run_dir == (tmp_path / "r").resolve()
    assert StorageConfig.resolve(env={}).scenario_dir == BUILTIN_SCENARIO_DIR  # local development default


def test_seeding_never_overwrites_or_resurrects(tmp_path):
    target = tmp_path / "scenarios"
    target.mkdir()
    (target / f"{BUILTINS[0]}.json").write_text('{"name": "mine"}', encoding="utf-8")
    seeded = seed_builtin_scenarios(BUILTIN_SCENARIO_DIR, target)
    assert seeded == BUILTINS[1:]
    assert json.loads((target / f"{BUILTINS[0]}.json").read_text(encoding="utf-8")) == {"name": "mine"}
    (target / f"{BUILTINS[1]}.json").unlink()  # user deleted a built-in
    assert seed_builtin_scenarios(BUILTIN_SCENARIO_DIR, target) == []
    assert not (target / f"{BUILTINS[1]}.json").exists()


# ------------------------------------------------------------------ scenario CRUD
def test_scenario_lifecycle(client):
    c = client
    assert {s["id"] for s in ok(c.get("/api/scenarios"))} >= set(BUILTINS)
    ok(c.post("/api/scenarios", json={"name": "Line 2"}), 201)
    assert ok(c.get("/api/scenarios/current"))["id"] == "line_2"
    assert c.post("/api/scenarios", json={"name": "Line 2"}).status_code == 409
    ok(c.put("/api/scenarios/line_2", json={"description": "updated"}))
    assert c.put("/api/scenarios/scenario_b_multi_io").status_code == 409  # never silently overwritten
    ok(c.post("/api/scenarios/line_2/rename", json={"new_id": "line_3", "name": "Line 3"}))
    assert ok(c.post("/api/scenarios/line_3/load"))["name"] == "Line 3"
    assert c.delete("/api/scenarios/line_3").status_code == 204
    cur = ok(c.get("/api/scenarios/current"))
    assert cur["id"] is None and cur["saved"] is False
    assert c.delete("/api/scenarios/line_3").status_code == 404
    assert c.post("/api/scenarios/line_3/load").status_code == 404
    assert c.delete("/api/scenarios/..%2Fx").status_code in (404, 422)


def test_invalid_scenario_file_is_reported(client):
    (client.svc.scenario_dir / "broken.json").write_text("{not json", encoding="utf-8")
    listed = {s["id"]: s for s in ok(client.get("/api/scenarios"))}
    assert listed["broken"]["valid"] is False and "not valid JSON" in listed["broken"]["error"]
    r = client.post("/api/scenarios/broken/load")
    assert r.status_code == 422 and "line 1" in r.json()["detail"]


# ------------------------------------------------------------------ runs
def test_runs_save_list_restore_delete(client):
    c = client
    ok(c.post("/api/sim/step", json={"seconds": 50}))
    meta = ok(c.post("/api/runs", json={"id": "r1", "name": "First"}), 201)
    assert meta["scenario_id"] == "scenario_a_basic_line" and meta["sim_time"] == pytest.approx(50)
    assert c.post("/api/runs", json={"id": "r1"}).status_code == 409
    ok(c.post("/api/runs", json={"id": "r1", "overwrite": True}), 201)
    auto = ok(c.post("/api/runs"), 201)["id"]
    assert auto.startswith("scenario_a_basic_line-")
    assert [r["id"] for r in ok(c.get("/api/runs", params={"scenario_id": "scenario_a_basic_line"}))] == [auto, "r1"]
    assert ok(c.get("/api/runs/r1/metrics"))["sim_time"] == pytest.approx(50)
    assert ok(c.get("/api/runs/r1/scenario"))["name"] == c.svc.sim.name
    ok(c.post("/api/sim/reset"))
    r = ok(c.post("/api/runs/r1/restore"))
    assert r["sim_time"] == pytest.approx(50) and r["status"] == "paused"
    assert r["scenario"]["id"] == "scenario_a_basic_line"
    assert c.delete("/api/runs/r1").status_code == 204
    assert c.get("/api/runs/r1").status_code == 404


def test_broken_runs_are_reported(client):
    ok(client.post("/api/runs", json={"id": "r1"}), 201)
    (client.svc.run_dir / "r1" / "state.ckpt").write_bytes(b"garbage")
    (client.svc.run_dir / "half").mkdir()
    r = client.post("/api/runs/r1/restore")
    assert r.status_code == 422 and "corrupt" in r.json()["detail"]
    listed = {x["id"]: x for x in ok(client.get("/api/runs"))}
    assert listed["half"]["valid"] is False and "incomplete" in listed["half"]["error"]


def test_scenarios_and_runs_survive_restart_and_autosave(tmp_path):
    c, svc = make_client(tmp_path, autosave=True)
    with c:
        ok(c.post("/api/scenarios", json={"name": "Persisted"}), 201)
        ok(c.post("/api/scenarios/scenario_a_basic_line/load"))
        ok(c.post("/api/sim/step", json={"seconds": 20}))
        ok(c.post("/api/runs", json={"id": "kept"}), 201)
        ok(c.post("/api/sim/step", json={"seconds": 10}))
    # lifespan shutdown autosaved the run; a new service on the same storage sees everything
    c2, _ = make_client(tmp_path)
    with c2:
        assert "persisted" in {s["id"] for s in ok(c2.get("/api/scenarios"))}
        runs = {r["id"]: r for r in ok(c2.get("/api/runs"))}
        assert runs["kept"]["sim_time"] == pytest.approx(20)
        assert runs["autosave-scenario_a_basic_line"]["sim_time"] == pytest.approx(30)
        assert ok(c2.post("/api/runs/autosave-scenario_a_basic_line/restore"))["sim_time"] == pytest.approx(30)


# ------------------------------------------------------------------ error reporting
def test_permission_denied_is_reported_not_500_null(client, monkeypatch):
    """Root cause regression: writing into a directory the server user cannot write (the image's
    /app/scenarios) used to escape as a plain-text 500 that the UI showed as '500: null'."""
    def denied(*a, **k):
        raise PermissionError(13, "Permission denied")
    monkeypatch.setattr(storage_mod.tempfile, "mkstemp", denied)
    for r in (client.put("/api/scenarios/new_one"), client.post("/api/runs", json={"id": "x"}),
              client.post("/api/checkpoints/ck1")):
        assert r.status_code == 503, r.text
        body = r.json()
        assert body["error"] == "StoragePermissionError" and "permission denied" in body["detail"]
        assert "SIM_DATA_DIR" in body["hint"]
    assert not list(client.svc.scenario_dir.glob("new_one*"))


def test_partial_write_leaves_no_temp_files(client, monkeypatch):
    def full(*a, **k):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(storage_mod.os, "replace", full)
    r = client.put("/api/scenarios/scenario_a_basic_line")
    assert r.status_code == 507 and "no space left" in r.json()["detail"]
    assert not list(client.svc.scenario_dir.glob(".*.tmp"))
    assert read_builtin_scenario("scenario_a_basic_line", client.svc.scenario_dir)["name"]  # original intact


@pytest.mark.skipif(not hasattr(storage_mod.os, "getuid"), reason="POSIX file modes")
def test_atomic_write_honours_umask(tmp_path):
    target = storage_mod.atomic_write(tmp_path / "x.json", "{}", action="save test file")
    assert target.stat().st_mode & 0o777 == storage_mod._FILE_MODE


def test_unexpected_errors_return_json(tmp_path, monkeypatch):
    c, _ = make_client(tmp_path, raise_server_exceptions=False)
    monkeypatch.setattr(api_mod, "export_scenario", lambda sim: (_ for _ in ()).throw(RuntimeError("boom")))
    with c:
        r = c.get("/api/scenario")
    assert r.status_code == 500
    assert r.json()["error"] == "InternalError" and r.json()["detail"] == "RuntimeError: boom"


def test_storage_endpoint(client):
    info = ok(client.get("/api/storage"))
    assert info["scenarios_dir"] == str(client.svc.scenario_dir) and all(info["writable"].values())
