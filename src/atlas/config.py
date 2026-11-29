"""Central, overridable configuration.

Every threshold the spec calls "configurable" lives here. Values can be
overridden with environment variables prefixed ``ATLAS_`` (e.g.
``ATLAS_MAX_SNAP_DISTANCE_M=50``) or by constructing ``Settings``
directly in code/tests.

Where Atlas keeps its data (the road network, your rides in atlas.db, the API token, TLS files):
``ATLAS_HOME`` if set; else ``data/`` in a source checkout (the repository's layout); else, when
installed with pip, ``$XDG_DATA_HOME/atlas`` (``~/.local/share/atlas``).
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field, fields
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def default_home() -> Path:
    """The data folder: ATLAS_HOME, else the checkout's data/, else ~/.local/share/atlas (pip installs)."""
    if home := os.environ.get("ATLAS_HOME", "").strip():
        return Path(home).expanduser()
    if (ROOT / "pyproject.toml").is_file() and (ROOT / "src" / "atlas").is_dir():
        return ROOT / "data"
    xdg = os.environ.get("XDG_DATA_HOME", "").strip()
    return (Path(xdg).expanduser() if xdg else Path.home() / ".local" / "share") / "atlas"


def _env(name: str, default, cast):
    raw = os.environ.get(f"ATLAS_{name.upper()}")
    if raw is None:
        return default
    if cast is tuple:
        return tuple(int(x) for x in raw.split(","))
    if cast is bool:
        return raw.lower() in ("1", "true", "yes", "on")
    return cast(raw)


@dataclass
class Settings:
    # ---- Paths -----------------------------------------------------------
    # The others default to places in data_dir (see default_home); set any of them to override.
    data_dir: Path = field(default_factory=default_home)
    db_path: Path | None = None
    network_dir: Path | None = None
    graphml_path: Path | None = None
    network_cache_path: Path | None = None
    token_path: Path | None = None
    tls_dir: Path | None = None

    # ---- Geography -------------------------------------------------------
    city: str = "Bengaluru, Karnataka, India"
    network_type: str = "drive"
    map_center: tuple = (12.9716, 77.5946)

    # ---- Familiarity -----------------------------------------------------
    # Lower bounds of each familiarity band (Unexplored is implicitly 0).
    familiarity_thresholds: tuple = (1, 3, 6, 10)
    recent_window_days: int = 90

    # ---- Map matching ----------------------------------------------------
    max_snap_distance_m: float = 35.0
    # Observations with worse horizontal accuracy are kept raw but not matched.
    max_accuracy_m: float = 60.0
    # Penalty (in metres-equivalent) for a candidate whose bearing disagrees
    # with the direction of travel by 180 degrees (scaled by angle).
    heading_penalty_m: float = 25.0
    # Bonus for staying on / continuing to a connected edge.
    continuity_bonus_m: float = 8.0
    # Movement slower than this (m/s) gives no usable direction of travel.
    min_speed_for_heading_mps: float = 1.0

    # ---- Traversal extraction -------------------------------------------
    # An unmatched/missing stretch longer than this splits a traversal run.
    max_gap_seconds: float = 60.0
    # Fill short gaps between non-adjacent matched edges with a network path.
    gap_fill_enabled: bool = True
    gap_fill_max_m: float = 600.0
    gap_fill_max_ratio: float = 2.5

    # ---- Route memory ----------------------------------------------------
    route_min_journey_m: float = 800.0
    route_match_coverage: float = 0.8
    route_match_precision: float = 0.6
    route_partial_coverage: float = 0.4
    # Journeys needed before a recurring sequence becomes a stored route.
    route_min_repeats: int = 2
    # Traversals needed before a stored route is considered "familiar".
    route_familiar_threshold: int = 3
    route_endpoint_radius_m: float = 300.0
    # A stationary stretch longer than this splits a ride into journeys.
    journey_split_stop_seconds: float = 600.0

    # ---- Deviation detection --------------------------------------------
    off_route_distance_m: float = 30.0
    deviation_confirm_observations: int = 3
    deviation_confirm_distance_m: float = 40.0
    rejoin_confirm_observations: int = 2
    # Distance travelled off both the route and the re-entry path before replanning.
    replan_min_distance_m: float = 100.0
    # How far ahead of current progress an edge may be and still count as
    # "on route" (allows for skipped short edges).
    alignment_lookahead_edges: int = 25
    alignment_lookbehind_edges: int = 3
    route_recognition_min_edges: int = 4
    route_recognition_min_m: float = 300.0
    auto_recognize_routes: bool = True

    # ---- Re-entry planning ----------------------------------------------
    reentry_max_candidates: int = 40
    reentry_lookahead_m: float = 6000.0
    # Time spent off the familiar route is weighted by this factor so that
    # rejoining earlier is preferred when costs are similar.
    reentry_offroute_weight: float = 1.3

    # ---- Routing ---------------------------------------------------------
    exploration_max_detour_ratio: float = 1.5
    balanced_max_detour_ratio: float = 1.25
    familiar_max_detour_ratio: float = 1.6

    # ---- Server ----------------------------------------------------------
    host: str = "0.0.0.0"
    port: int = 8000

    def __post_init__(self):
        self.data_dir = Path(self.data_dir)
        self.db_path = self.db_path or self.data_dir / "atlas.db"
        self.network_dir = self.network_dir or self.data_dir / "networks"
        self.graphml_path = self.graphml_path or self.network_dir / "bengaluru_drive.graphml"
        self.network_cache_path = self.network_cache_path or self.network_dir / "bengaluru_drive.network.pkl"
        self.token_path = self.token_path or self.data_dir / "api_token.txt"
        self.tls_dir = self.tls_dir or self.data_dir / "tls"
        for f in fields(self):
            if f.name.endswith(("_dir", "_path")):
                continue
            current = getattr(self, f.name)
            cast = type(current)
            setattr(self, f.name, _env(f.name, current, cast))
        db = os.environ.get("ATLAS_DB_PATH")
        if db:
            self.db_path = Path(db)

    def ensure_dirs(self) -> None:
        for d in (self.data_dir, self.network_dir, self.db_path.parent):
            d.mkdir(parents=True, exist_ok=True)


_settings: Settings | None = None


def get_settings() -> Settings:
    global _settings
    if _settings is None:
        _settings = Settings()
    return _settings


def set_settings(settings: Settings) -> None:
    global _settings
    _settings = settings
