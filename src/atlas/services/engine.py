"""The Engine wires the deterministic core to storage. It is the single entry
point used by the API, the CLI, and any other consumer (Rigsby, an LLM agent,
scripts): ``Engine.create()`` and then call the service objects."""
from __future__ import annotations

import threading

from ..config import Settings, get_settings
from ..core.map_matching import MapMatcher
from ..core.network import RoadNetwork, load_network
from ..storage.database import Database
from ..storage.gps_repository import GPSRepository
from ..storage.ride_repository import RideRepository
from ..storage.road_repository import RoadRepository
from ..storage.route_repository import RouteRepository


class Engine:
    def __init__(self, network: RoadNetwork, settings: Settings | None = None, db: Database | None = None):
        from .exploration_service import ExplorationService
        from .familiar_navigation import NavigationService
        from .processing import RideProcessor
        from .routing_service import RoutingService
        from .tracking_service import TrackingService

        self.settings = settings or get_settings()
        self.network = network
        self.db = db or Database(self.settings.db_path)
        self.rides = RideRepository(self.db)
        self.gps = GPSRepository(self.db)
        self.roads = RoadRepository(self.db)
        self.routes = RouteRepository(self.db)
        self.matcher = MapMatcher(network, self.settings)
        self.processing_lock = threading.RLock()
        self.live_lock = threading.RLock()
        self._counts_cache: dict[str, int] | None = None

        self.processor = RideProcessor(self)
        self.routing = RoutingService(self)
        self.navigation = NavigationService(self)
        self.tracking = TrackingService(self)
        self.exploration = ExplorationService(self)

    @classmethod
    def create(cls, settings: Settings | None = None, verbose: bool = True) -> "Engine":
        settings = settings or get_settings()
        settings.ensure_dirs()
        network = load_network(settings, verbose=verbose)
        engine = cls(network, settings)
        engine.roads.refresh_familiarity(None, settings.recent_window_days)
        return engine

    def counts(self) -> dict[str, int]:
        if self._counts_cache is None:
            self._counts_cache = self.roads.counts()
        return self._counts_cache

    def invalidate_caches(self) -> None:
        self._counts_cache = None
        self.navigation.invalidate_routes()
