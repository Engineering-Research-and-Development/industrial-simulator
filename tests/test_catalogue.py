"""Data catalogue: one authoritative definition per product attribute, machine parameter, sensor
measurement and composite measurement; references from configuration; v1 -> v2 scenario migration."""

import copy
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from conftest import basic_sim, define
from simulator.api import SimulationService, create_app
from simulator.errors import ConflictError, NotFoundError, ValidationError
from simulator.industrial.catalogue import find_usages
from simulator.migrations import FORMAT_V2, MigrationError, migrate_scenario
from simulator.scenario import export_scenario, load_scenario, read_builtin_scenario

V1_SCENARIO_C = Path(__file__).parent / "fixtures" / "scenario_c_v1.json"
PA, MP, SM, CM = ("product-attributes", "machine-parameters", "sensor-measurements", "composite-measurements")


def v1_doc():
    return json.loads(V1_SCENARIO_C.read_text(encoding="utf-8"))


# ---------------------------------------------------------------- catalogue model
def test_kinds_are_distinct_and_measurements_share_one_namespace():
    sim = basic_sim()
    cat = sim.catalogue
    assert "pressure" in cat.ids(PA) and "pressure" in cat.ids(SM)       # attribute vs measurement: distinct
    with pytest.raises(ConflictError):
        define(sim, CM, "temp")                                          # sensor and composite share ids
    with pytest.raises(ConflictError):
        define(sim, PA, "purity")
    with pytest.raises(ValidationError, match="unknown field"):
        define(sim, PA, "x", effective="immediate")                     # parameter-only field
    with pytest.raises(ValidationError):
        define(sim, PA, "y", data_type="string", unit="kg")             # units only on numeric definitions
    with pytest.raises(NotFoundError):
        cat.get("attributes", "purity")


def test_usage_references_resolve_and_may_only_narrow():
    sim = basic_sim()
    pt = sim.update_product_type("ore", {"attributes": [{"attribute": "purity", "min": 0.5, "required": True}]})
    assert [a["attribute"] for a in pt.attributes] == ["purity"]
    with pytest.raises(ValidationError, match="widens"):
        sim.update_product_type("ore", {"attributes": [{"attribute": "purity", "max": 2}]})
    with pytest.raises(ValidationError, match="defined by the data catalogue"):
        sim.update_product_type("ore", {"attributes": [{"attribute": "purity", "type": "string"}]})
    with pytest.raises(ValidationError, match="not defined in the data catalogue"):
        sim.update_product_type("ore", {"attributes": [{"attribute": "density"}]})
    with pytest.raises(ValidationError, match="needs a default"):
        sim.industrial.create_type({"id": "f", "name": "f", "kind": "transformer",
                                    "profile": {"parameters": [{"parameter": "setpoint"}]}})


def test_recipe_parameters_must_be_machine_parameters():
    sim = basic_sim()
    base = {"id": "r", "name": "r", "processing_time_s": 5,
            "inputs": [{"product_type_id": "ore", "quantity": 1}],
            "outputs": [{"product_type_id": "metal", "quantity": 1}]}
    with pytest.raises(ValidationError, match="not a machine parameter"):
        sim.add_recipe({**base, "parameters": {"purity": 1}})
    sim.add_recipe({**base, "parameters": {"setpoint": 1200}})
    assert find_usages(sim, MP, "setpoint") == [{"entity": "recipe", "id": "r", "path": "parameters.setpoint"}]


def test_in_use_definitions_cannot_change_type_or_be_deleted():
    sim = basic_sim()
    sim.update_product_type("ore", {"attributes": [{"attribute": "purity", "min": 0.5}]})
    with pytest.raises(ConflictError, match="in use"):
        sim.catalogue.update(sim, PA, "purity", {"data_type": "string", "constraints": {}})
    with pytest.raises(ConflictError, match="referenced by"):
        sim.catalogue.delete(sim, PA, "purity")
    # narrowing the catalogue range below a usage's bound invalidates it -> rolled back
    with pytest.raises(ConflictError, match="invalidate"):
        sim.catalogue.update(sim, PA, "purity", {"constraints": {"min": 0, "max": 0.4}})
    assert sim.catalogue.get(PA, "purity").constraints["max"] == 1
    d = sim.catalogue.update(sim, PA, "purity", {"description": "Mass fraction", "status": "deprecated"})
    assert d.version == 2 and d.description == "Mass fraction"
    assert "purity" not in [x["id"] for x in sim.catalogue.list(PA, include_deprecated=False)]
    with pytest.raises(ValidationError, match="immutable"):
        sim.catalogue.update(sim, PA, "purity", {"id": "other"})
    sim.catalogue.delete(sim, PA, "color")                               # unused -> deletable
    assert "color" not in sim.catalogue.ids(PA)


# ---------------------------------------------------------------- migration
def test_v1_scenario_migrates_to_catalogue_references():
    doc, report = migrate_scenario(v1_doc())
    assert report["migrated"] and not report["conflicts"]
    assert doc["format"] == FORMAT_V2
    builtin = read_builtin_scenario("scenario_c_industrial_furnaces")
    ids = lambda c: {k: sorted(x["id"] for x in v) for k, v in c.items()}  # noqa: E731
    assert ids(doc["catalogue"]) == ids(builtin["catalogue"])
    furnace = next(t for t in doc["asset_types"] if t["id"] == "furnace")
    assert all("measurement" in s and "unit" not in s for s in furnace["profile"]["sensors"])
    assert all("parameter" in p and "type" not in p for p in furnace["profile"]["parameters"])
    sim = load_scenario(v1_doc())
    assert sim.migration_report["migrated"]
    assert len(sim.catalogue.ids(SM)) == 2
    again = export_scenario(sim)
    assert again["format"] == FORMAT_V2
    assert export_scenario(load_scenario(again)) == again


def test_undeclared_v1_names_are_inferred_with_warnings():
    doc = v1_doc()
    doc["recipes"][0]["parameters"] = {"power": 80}
    out, report = migrate_scenario(doc)
    power = next(d for d in out["catalogue"]["machine_parameters"] if d["id"] == "power")
    assert power["data_type"] == "number"
    assert any("power" in w for w in report["warnings"])


def test_v2_documents_are_not_migrated():
    doc = read_builtin_scenario("scenario_c_industrial_furnaces")
    out, report = migrate_scenario(doc)
    assert out is doc and not report["migrated"]


def test_conflicting_v1_definitions_abort_with_a_report():
    doc = v1_doc()
    furnace = next(t for t in doc["asset_types"] if t["id"] == "furnace")
    other = copy.deepcopy(furnace)
    other["id"] = "furnace2"
    for s in other["profile"]["sensors"]:
        if s["id"] == "temp":
            s["unit"] = "degF"
    doc["asset_types"].append(other)
    with pytest.raises(MigrationError) as exc:
        migrate_scenario(doc)
    conflicts = exc.value.report["conflicts"]
    assert [(c["kind"], c["id"]) for c in conflicts] == [(SM, "temp")]
    assert any("furnace2" in d for d in conflicts[0]["details"])


# ---------------------------------------------------------------- API
@pytest.fixture
def client(tmp_path):
    svc = SimulationService(load_scenario(read_builtin_scenario("scenario_c_industrial_furnaces")),
                            checkpoint_dir=tmp_path / "ckpt", background=False)
    with TestClient(create_app(svc)) as c:
        yield c


def test_catalogue_api(client):
    c = client
    summary = c.get("/api/catalogue").json()
    assert set(summary["kinds"]) == {PA, MP, SM, CM}
    temp = c.get(f"/api/catalogue/{SM}/temp").json()
    assert temp["unit"] == "degC" and any(u["entity"] == "asset_type" for u in temp["usages"])
    assert c.get(f"/api/catalogue/{SM}/nope").status_code == 404
    assert c.get("/api/catalogue/sensors").status_code == 404
    r = c.post(f"/api/catalogue/{MP}", json={"id": "zone", "name": "Zone", "data_type": "string"})
    assert r.status_code == 201 and r.json()["version"] == 1
    assert c.post(f"/api/catalogue/{MP}", json={"id": "zone", "name": "Zone"}).status_code == 409
    assert c.put(f"/api/catalogue/{SM}/temp", json={"unit": "degF"}).status_code == 409
    assert c.delete(f"/api/catalogue/{SM}/temp").status_code == 409
    assert c.put(f"/api/catalogue/{MP}/zone", json={"description": "Plant zone"}).json()["version"] == 2
    assert c.get(f"/api/catalogue/{MP}/zone/usages").json() == []
    assert c.delete(f"/api/catalogue/{MP}/zone").status_code == 204


def test_scenario_import_reports_migration(client):
    r = client.post("/api/scenario", json=v1_doc())
    assert r.status_code == 200, r.text
    assert r.json()["migration"]["migrated"]
    bad = v1_doc()
    bad["product_types"][0]["attributes"] = [{"name": "temp x", "type": "number"}]
    r = client.post("/api/scenario", json=bad)
    assert r.status_code == 422 and r.json()["migration"]["conflicts"]
