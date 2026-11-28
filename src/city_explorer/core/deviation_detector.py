"""Deviation state machine (spec 3.5 / 3.6).

    AWAITING_POSITION -> FOLLOWING_FAMILIAR_ROUTE
    FOLLOWING_FAMILIAR_ROUTE -> DEVIATION_SUSPECTED       (first off-route evidence)
    DEVIATION_SUSPECTED -> FOLLOWING_FAMILIAR_ROUTE       (back on route: false alarm)
    DEVIATION_SUSPECTED -> DEVIATION_DETECTED             (confirmed over N obs and D metres)
    DEVIATION_DETECTED -> REENTRY_ROUTE_COMPUTED | REENTRY_UNAVAILABLE
    REENTRY_ROUTE_COMPUTED -> RETURNING_TO_FAMILIAR_ROUTE (user moves along re-entry path)
    RETURNING / COMPUTED / UNAVAILABLE -> FOLLOWING_FAMILIAR_ROUTE (rejoined route)
    any active state -> ROUTE_CANCELLED | USER_CHOSE_ALTERNATIVE (user action)
    USER_CHOSE_ALTERNATIVE -> FOLLOWING_FAMILIAR_ROUTE   (user happens to rejoin)
    FOLLOWING_FAMILIAR_ROUTE -> ROUTE_COMPLETED

The detector only decides states. Re-entry planning is done by the caller
when ``needs_reentry_plan`` is raised, keeping this class pure and testable.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum

from .geo import haversine_m
from .models import GPSObservation
from .route_alignment import AlignmentResult, Evidence


class NavState(str, Enum):
    AWAITING_POSITION = "AWAITING_POSITION"
    FOLLOWING_FAMILIAR_ROUTE = "FOLLOWING_FAMILIAR_ROUTE"
    DEVIATION_SUSPECTED = "DEVIATION_SUSPECTED"
    DEVIATION_DETECTED = "DEVIATION_DETECTED"
    REENTRY_ROUTE_COMPUTED = "REENTRY_ROUTE_COMPUTED"
    RETURNING_TO_FAMILIAR_ROUTE = "RETURNING_TO_FAMILIAR_ROUTE"
    REENTRY_UNAVAILABLE = "REENTRY_UNAVAILABLE"
    ROUTE_CANCELLED = "ROUTE_CANCELLED"
    USER_CHOSE_ALTERNATIVE = "USER_CHOSE_ALTERNATIVE"
    ROUTE_COMPLETED = "ROUTE_COMPLETED"


DEVIATED_STATES = {
    NavState.DEVIATION_DETECTED,
    NavState.REENTRY_ROUTE_COMPUTED,
    NavState.RETURNING_TO_FAMILIAR_ROUTE,
    NavState.REENTRY_UNAVAILABLE,
}
TERMINAL_STATES = {NavState.ROUTE_CANCELLED, NavState.ROUTE_COMPLETED}


@dataclass
class Transition:
    previous: NavState
    current: NavState
    reason: str


@dataclass
class DeviationDetector:
    settings: object
    state: NavState = NavState.AWAITING_POSITION
    off_count: int = 0
    off_distance_m: float = 0.0
    on_count: int = 0
    reentry_off_count: int = 0
    reentry_off_distance_m: float = 0.0
    _last_reentry_off_obs: GPSObservation | None = None
    needs_reentry_plan: bool = False
    history: list[Transition] = field(default_factory=list)
    _last_off_obs: GPSObservation | None = None

    def _go(self, new: NavState, reason: str) -> Transition | None:
        if new == self.state:
            return None
        t = Transition(self.state, new, reason)
        self.state = new
        self.history.append(t)
        return t

    def wants_wide_search(self) -> bool:
        return self.state in DEVIATED_STATES or self.state in (
            NavState.USER_CHOSE_ALTERNATIVE, NavState.AWAITING_POSITION)

    def update(
        self,
        obs: GPSObservation,
        alignment: AlignmentResult,
        route_complete: bool,
        on_reentry_path: bool = False,
    ) -> Transition | None:
        s = self.settings
        ev = alignment.evidence
        if self.state in TERMINAL_STATES:
            return None

        if ev == Evidence.ON_ROUTE:
            self.off_count, self.off_distance_m, self._last_off_obs = 0, 0.0, None
            self.on_count += 1
            if route_complete:
                return self._go(NavState.ROUTE_COMPLETED, "reached the end of the route")
            if self.state in (NavState.AWAITING_POSITION, NavState.DEVIATION_SUSPECTED):
                return self._go(NavState.FOLLOWING_FAMILIAR_ROUTE, "on route")
            if self.state in DEVIATED_STATES or self.state == NavState.USER_CHOSE_ALTERNATIVE:
                if self.on_count >= s.rejoin_confirm_observations:
                    self.needs_reentry_plan = False
                    return self._go(NavState.FOLLOWING_FAMILIAR_ROUTE, "rejoined the route")
            return None

        if ev != Evidence.NO_INFO:
            self.on_count = 0
        if ev in (Evidence.NO_INFO, Evidence.NEAR_ROUTE):
            return None

        # ---- OFF_ROUTE evidence
        if self.state == NavState.USER_CHOSE_ALTERNATIVE:
            return None
        if self.state == NavState.AWAITING_POSITION:
            # Not on the route at all yet: treat as an immediate deviation so a
            # path to the route is planned.
            self.needs_reentry_plan = True
            return self._go(NavState.DEVIATION_DETECTED, "start position is not on the route")

        if self._last_off_obs is not None:
            self.off_distance_m += haversine_m(
                self._last_off_obs.latitude, self._last_off_obs.longitude, obs.latitude, obs.longitude)
        self._last_off_obs = obs
        self.off_count += 1

        if self.state == NavState.FOLLOWING_FAMILIAR_ROUTE:
            return self._go(NavState.DEVIATION_SUSPECTED, "off-route evidence")

        confirmed = (
            self.off_count >= s.deviation_confirm_observations
            and self.off_distance_m >= s.deviation_confirm_distance_m
        )
        if self.state == NavState.DEVIATION_SUSPECTED and confirmed:
            self.needs_reentry_plan = True
            return self._go(
                NavState.DEVIATION_DETECTED,
                f"confirmed after {self.off_count} observations / {self.off_distance_m:.0f} m off route",
            )

        if self.state in (NavState.REENTRY_ROUTE_COMPUTED, NavState.RETURNING_TO_FAMILIAR_ROUTE):
            if on_reentry_path:
                self._reset_reentry_off()
                if self.state == NavState.REENTRY_ROUTE_COMPUTED:
                    return self._go(NavState.RETURNING_TO_FAMILIAR_ROUTE, "following the re-entry path")
                return None
            # Off both the route and the re-entry path: replan only with the
            # same evidence standard as the original deviation.
            if self._last_reentry_off_obs is not None:
                self.reentry_off_distance_m += haversine_m(
                    self._last_reentry_off_obs.latitude, self._last_reentry_off_obs.longitude,
                    obs.latitude, obs.longitude)
            self._last_reentry_off_obs = obs
            self.reentry_off_count += 1
            if (self.reentry_off_count >= s.deviation_confirm_observations
                    and self.reentry_off_distance_m >= s.replan_min_distance_m):
                self._reset_reentry_off()
                self.needs_reentry_plan = True
                return self._go(NavState.DEVIATION_DETECTED, "left the re-entry path; replanning")
            return None

        if self.state == NavState.REENTRY_UNAVAILABLE and self.off_count % 10 == 0:
            self.needs_reentry_plan = True  # periodically retry
        return None

    def _reset_reentry_off(self) -> None:
        self.reentry_off_count = 0
        self.reentry_off_distance_m = 0.0
        self._last_reentry_off_obs = None

    def reentry_planned(self, success: bool, reason: str = "") -> Transition | None:
        self.needs_reentry_plan = False
        self._reset_reentry_off()
        if success:
            return self._go(NavState.REENTRY_ROUTE_COMPUTED, reason or "re-entry path computed")
        return self._go(NavState.REENTRY_UNAVAILABLE, reason or "no reachable re-entry point")

    def cancel(self) -> Transition | None:
        self.needs_reentry_plan = False
        return self._go(NavState.ROUTE_CANCELLED, "cancelled by user")

    def continue_alternative(self) -> Transition | None:
        self.needs_reentry_plan = False
        self.on_count = 0
        return self._go(NavState.USER_CHOSE_ALTERNATIVE, "user chose to continue on the alternative")
