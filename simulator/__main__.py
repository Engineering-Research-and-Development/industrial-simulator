"""Run the simulator server: ``python -m simulator [--host H] [--port P] [--scenario ID]``."""

from __future__ import annotations

import argparse
import logging
import os

import uvicorn

from .api import SimulationService, create_app
from .errors import SimulatorError
from .runs import list_runs, load_run
from .scenario import load_scenario, read_builtin_scenario, scenario_exists
from .storage import StorageConfig

log = logging.getLogger("simulator")


def _flag(value: str | None, default: bool) -> bool:
    return default if value in (None, "") else value.strip().lower() in ("1", "true", "yes", "on")


def main() -> None:
    env = os.environ.get
    parser = argparse.ArgumentParser(description="Industrial Digital Twin Simulator")
    parser.add_argument("--host", default=env("SIM_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(env("SIM_PORT", "8000")))
    parser.add_argument("--scenario", default=env("SIM_SCENARIO", "scenario_a_basic_line"),
                        help="scenario file to load at startup ('' for an empty simulation)")
    parser.add_argument("--data-dir", default=env("SIM_DATA_DIR") or None,
                        help="root of persistent storage: <dir>/scenarios, <dir>/checkpoints, <dir>/runs")
    parser.add_argument("--scenario-dir", default=env("SIM_SCENARIO_DIR") or None,
                        help="directory for scenario files (default: <data-dir>/scenarios or ./scenarios)")
    parser.add_argument("--checkpoint-dir", default=env("SIM_CHECKPOINT_DIR") or None,
                        help="directory for checkpoint files (default: <data-dir>/checkpoints or ./checkpoints)")
    parser.add_argument("--run-dir", default=env("SIM_RUN_DIR") or None,
                        help="directory for saved runs (default: <data-dir>/runs or ./runs)")
    parser.add_argument("--resume-run", default=env("SIM_RESUME_RUN") or None,
                        help="run id to restore at startup, or 'autosave' for the latest autosaved run")
    parser.add_argument("--autosave", default=_flag(env("SIM_AUTOSAVE"), True), action=argparse.BooleanOptionalAction,
                        help="save the current run as 'autosave-<scenario>' on shutdown (default: on)")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s:     %(name)s: %(message)s")

    storage = StorageConfig.resolve(data_dir=args.data_dir, scenario_dir=args.scenario_dir,
                                    checkpoint_dir=args.checkpoint_dir, run_dir=args.run_dir, env={}).prepare()
    log.info("storage: scenarios=%s checkpoints=%s runs=%s", storage.scenario_dir, storage.checkpoint_dir,
             storage.run_dir)

    sim, scenario_id, status = None, None, "idle"
    if args.scenario:
        try:
            sim = load_scenario(read_builtin_scenario(args.scenario, storage.scenario_dir))
            scenario_id = args.scenario
        except SimulatorError as exc:
            log.error("cannot load startup scenario '%s': %s – starting with an empty simulation", args.scenario, exc)
    if args.resume_run:
        try:
            rid = args.resume_run
            if rid == "autosave":
                autos = [r for r in list_runs(storage.run_dir) if r.get("valid") and r["id"].startswith("autosave-")]
                rid = autos[0]["id"] if autos else None
            if rid:
                sim, meta = load_run(rid, storage.run_dir)
                sid = meta.get("scenario_id")
                scenario_id = sid if sid and scenario_exists(sid, storage.scenario_dir) else None
                status = "paused" if sim.started else "idle"
                log.info("resumed run '%s' at sim time %.1fs", rid, sim.now)
        except SimulatorError as exc:
            log.error("cannot resume run '%s': %s", args.resume_run, exc)

    service = SimulationService(sim, storage=storage, scenario_id=scenario_id, autosave=args.autosave)
    if status != "idle":
        service.controller.replace_simulation(service.sim, status)
    uvicorn.run(create_app(service), host=args.host, port=args.port, log_level="info")


if __name__ == "__main__":
    main()
