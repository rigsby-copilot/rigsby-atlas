"""End-to-end engine behaviour: rides, idempotency, familiarity, route memory."""
import random

import pytest

from city_explorer.core.models import InvalidTransition, RideStatus
from city_explorer.ingestion.ride_manager import import_gpx
from city_explorer.tools.synth import to_gpx

from conftest import day, eid, path_edges

HOME_TO_OFFICE = path_edges((0, 0), (0, 4), (4, 4), (4, 7))
VARIANT = path_edges((0, 0), (4, 0), (4, 7))
REVERSE = path_edges((4, 7), (4, 4), (0, 4), (0, 0))


def ride(engine, make_track, edges, start, **kw):
    r, _ = engine.tracking.start_ride(started_at=start)
    obs = make_track(edges, ride_id=r.id, start=start, **kw)
    engine.tracking.add_observations(r.id, obs)
    engine.tracking.stop(r.id)
    return r.id, obs


def test_ride_lifecycle_transitions(engine):
    r, created = engine.tracking.start_ride()
    assert created and r.status == RideStatus.RECORDING
    assert engine.tracking.pause(r.id).status == RideStatus.PAUSED
    assert engine.tracking.resume(r.id).status == RideStatus.RECORDING
    stopped, _, _ = engine.tracking.stop(r.id)
    assert stopped.status == RideStatus.COMPLETED
    with pytest.raises(InvalidTransition):
        engine.tracking.pause(r.id)
    # Stop is idempotent.
    again, summary, _ = engine.tracking.stop(r.id)
    assert again.status == RideStatus.COMPLETED and summary is None


def test_start_ride_with_client_id_is_idempotent(engine):
    a, created_a = engine.tracking.start_ride(ride_id="phone-session-1")
    b, created_b = engine.tracking.start_ride(ride_id="phone-session-1")
    assert created_a and not created_b and a.id == b.id


def test_duplicate_and_out_of_order_uploads(engine, make_track):
    r, _ = engine.tracking.start_ride(started_at=day(0))
    obs = make_track(path_edges((1, 1), (1, 5)), ride_id=r.id, start=day(0))
    shuffled = obs[:]
    random.Random(1).shuffle(shuffled)
    half = len(shuffled) // 2
    res1, _ = engine.tracking.add_observations(r.id, shuffled[:half])
    res2, _ = engine.tracking.add_observations(r.id, shuffled)  # resend everything
    assert res1["stored"] == half
    assert res2["stored"] == len(obs) - half and res2["duplicates"] == half
    engine.tracking.stop(r.id)
    assert engine.gps.count(r.id) == len(obs)
    counts = engine.roads.counts()
    assert all(counts[e] == 1 for e in path_edges((1, 1), (1, 5)))


def test_late_observations_after_stop_reprocess_without_double_counting(engine, make_track):
    r, _ = engine.tracking.start_ride(started_at=day(0))
    obs = make_track(path_edges((1, 1), (1, 6)), ride_id=r.id, start=day(0))
    engine.tracking.add_observations(r.id, obs[: len(obs) // 2])
    engine.tracking.stop(r.id)
    assert engine.roads.counts().get(eid((1, 5), (1, 6)), 0) == 0
    res, events = engine.tracking.add_observations(r.id, obs[len(obs) // 2:])  # buffered upload
    assert res["status"] == "COMPLETED" and "reprocessed" in res
    counts = engine.roads.counts()
    assert counts[eid((1, 5), (1, 6))] == 1 and counts[eid((1, 1), (1, 2))] == 1


def test_reprocessing_is_idempotent(engine, make_track):
    rid, _ = ride(engine, make_track, path_edges((2, 1), (2, 6)), day(0))
    before = dict(engine.roads.counts())
    engine.processor.process_ride(rid)
    engine.processor.reprocess_all()
    assert engine.roads.counts() == before


def test_familiarity_accumulates_and_delete_ride_removes_it(engine, make_track):
    edges = path_edges((2, 1), (2, 4))
    ids = [ride(engine, make_track, edges, day(i))[0] for i in range(3)]
    fam = {f.edge_id: f for f in engine.roads.familiarity()}
    assert fam[edges[0]].traversal_count == 3
    assert fam[edges[0]].level == "Getting familiar"
    engine.tracking.delete(ids[0])
    assert engine.roads.counts()[edges[0]] == 2
    assert engine.rides.get(ids[0]) is None


def test_gpx_import_and_duplicate_import(engine, make_track):
    obs = make_track(path_edges((3, 1), (3, 5)), start=day(0))
    raw = to_gpx(obs).encode()
    first = import_gpx(engine, raw, "a.gpx")
    second = import_gpx(engine, raw, "a.gpx")
    assert not first.duplicate and second.duplicate and first.ride_id == second.ride_id
    assert engine.roads.counts()[eid((3, 1), (3, 2))] == 1


def test_single_journey_does_not_create_route(engine, make_track):
    ride(engine, make_track, HOME_TO_OFFICE, day(0))
    assert engine.routes.list_routes() == []


def test_repeated_journeys_create_and_strengthen_a_route(engine, make_track):
    ride(engine, make_track, HOME_TO_OFFICE, day(0), noise_m=3, seed=1)
    ride(engine, make_track, HOME_TO_OFFICE, day(1), noise_m=3, seed=2)
    routes = engine.routes.list_routes()
    assert len(routes) == 1 and routes[0].traversal_count == 2
    ride(engine, make_track, HOME_TO_OFFICE, day(2), noise_m=3, seed=3)
    route = engine.routes.list_routes()[0]
    assert route.traversal_count == 3
    assert engine.exploration.route_dict(route)["familiar"] is True


def test_reverse_direction_and_variants_are_distinct_routes(engine, make_track):
    for i in range(2):
        ride(engine, make_track, HOME_TO_OFFICE, day(i))
        ride(engine, make_track, REVERSE, day(i).replace(hour=18))
        ride(engine, make_track, VARIANT, day(10 + i))
    routes = engine.routes.list_routes()
    assert len(routes) == 3
    seqs = [r.ordered_edge_ids for r in routes]
    assert HOME_TO_OFFICE in seqs and REVERSE in seqs and VARIANT in seqs
    by_seq = {tuple(r.ordered_edge_ids): r for r in routes}
    # Same origin-destination pattern -> same group; reverse is a different group.
    assert by_seq[tuple(HOME_TO_OFFICE)].group_key == by_seq[tuple(VARIANT)].group_key
    assert by_seq[tuple(REVERSE)].group_key != by_seq[tuple(HOME_TO_OFFICE)].group_key


def test_partial_journey_is_recorded_as_partial(engine, make_track):
    ride(engine, make_track, HOME_TO_OFFICE, day(0))
    ride(engine, make_track, HOME_TO_OFFICE, day(1))
    ride(engine, make_track, HOME_TO_OFFICE[:7], day(2))  # first half only
    route = engine.routes.list_routes()[0]
    statuses = [t["completion_status"] for t in engine.routes.route_traversals(route.id)]
    assert statuses.count("partial") == 1 and route.traversal_count == 2


def test_rebuild_routes_reproduces_routes(engine, make_track):
    for i in range(3):
        ride(engine, make_track, HOME_TO_OFFICE, day(i))
    before = [(r.ordered_edge_ids, r.traversal_count) for r in engine.routes.list_routes()]
    engine.processor.rebuild_routes()
    after = [(r.ordered_edge_ids, r.traversal_count) for r in engine.routes.list_routes()]
    assert before == after
