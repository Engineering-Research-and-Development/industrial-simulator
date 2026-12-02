import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from simulator.engine import Simulation  # noqa: E402
from simulator.industrial.catalogue import Catalogue  # noqa: E402

# Data catalogue shared by the tests (scenario-level single source of truth for names, types and units).
TEST_CATALOGUE = {
    "product_attributes": [
        {"id": "purity", "name": "Purity", "data_type": "number", "constraints": {"min": 0, "max": 1}},
        {"id": "temperature", "name": "Temperature", "data_type": "number", "unit": "degC"},
        {"id": "pressure", "name": "Pressure", "data_type": "number", "unit": "bar"},
        {"id": "grade", "name": "Grade", "data_type": "string"},
        {"id": "ore_purity", "name": "Ore purity", "data_type": "number"},
        {"id": "batch_code", "name": "Batch code", "data_type": "string"},
        {"id": "source_cycle", "name": "Source cycle", "data_type": "string"},
        {"id": "color", "name": "Color", "data_type": "string"},
        {"id": "weight", "name": "Weight", "data_type": "number", "unit": "kg"},
    ],
    "machine_parameters": [
        {"id": "setpoint", "name": "Setpoint", "data_type": "number", "unit": "degC",
         "constraints": {"min": 0, "max": 2000}},
    ],
    "sensor_measurements": [
        {"id": "temp", "name": "Temperature", "data_type": "number", "unit": "degC"},
        {"id": "pressure", "name": "Pressure", "data_type": "number", "unit": "bar"},
    ],
    "composite_measurements": [
        {"id": "health", "name": "Health", "data_type": "number"},
    ],
}


def port(asset_id: str, p: str) -> dict:
    return {"asset_id": asset_id, "port": p}


def define(sim: Simulation, kind: str, def_id: str, data_type: str = "number", **fields) -> None:
    """Add a definition to the data catalogue of ``sim`` (``kind`` like ``"sensor-measurements"``)."""
    sim.catalogue.create(sim, kind, {"id": def_id, "name": def_id, "data_type": data_type, **fields})


def basic_sim(seed: int = 1) -> Simulation:
    sim = Simulation(seed=seed)
    sim.catalogue = Catalogue.from_dict(TEST_CATALOGUE)
    for t in ("ore", "coal", "metal", "slag", "widget"):
        sim.add_product_type({"id": t, "name": t.title()})
    return sim


def line(sim: Simulation, *, batch=1, interval=10.0, length=10.0, speed=1.0, cap_per_m=1.0,
         sink_cfg=None, producer_cfg=None) -> None:
    """producer(ore) -> conveyor -> sink"""
    sim.add_asset("producer", "P", {"product_type_id": "ore", "batch_quantity": batch, "interval": interval,
                                    **(producer_cfg or {})}, asset_id="p")
    sim.add_asset("sink", "S", sink_cfg or {}, asset_id="s")
    sim.add_conveyor("C", port("p", "out"), port("s", "in0"),
                     {"length_m": length, "speed_m_s": speed, "capacity_per_m": cap_per_m}, asset_id="c")


@pytest.fixture
def sim() -> Simulation:
    return basic_sim()
