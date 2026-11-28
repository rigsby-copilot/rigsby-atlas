from city_explorer.core.map_matching import MapMatcher
from city_explorer.core.traversals import extract_traversals, split_journeys

from conftest import day, eid, path_edges


def matched_edges(network, settings, obs):
    matches, _ = MapMatcher(network, settings).match_sequence(obs)
    return matches


def test_direction_of_travel_selects_correct_directed_edge(network, settings, make_track):
    east = make_track(path_edges((2, 1), (2, 5)))
    west = make_track(path_edges((2, 5), (2, 1)))
    east_ids = {m.edge_id for m in matched_edges(network, settings, east)}
    west_ids = {m.edge_id for m in matched_edges(network, settings, west)}
    assert east_ids <= set(path_edges((2, 0), (2, 7))) | {None}
    assert west_ids <= set(path_edges((2, 7), (2, 0))) | {None}
    assert eid((2, 2), (2, 3)) in east_ids
    assert eid((2, 3), (2, 2)) in west_ids


def test_direction_without_heading_uses_neighbouring_points(network, settings, make_track):
    west = make_track(path_edges((2, 5), (2, 1)), include_heading=False)
    ids = {m.edge_id for m in matched_edges(network, settings, west)}
    assert eid((2, 4), (2, 3)) in ids and eid((2, 3), (2, 4)) not in ids


def test_consecutive_observations_count_once_per_edge(network, settings, make_track):
    edges = path_edges((1, 1), (1, 5))
    obs = make_track(edges, speed_mps=4.0, interval_s=1.0)  # ~27 points per edge
    trav = extract_traversals(network, obs, matched_edges(network, settings, obs), settings)
    assert [t.edge_id for t in trav] == edges


def test_sparse_sampling_gaps_are_filled_with_inferred_edges(network, settings, make_track):
    edges = path_edges((1, 1), (1, 6))
    obs = make_track(edges, speed_mps=10.0, interval_s=25.0)  # 250 m between fixes
    trav = extract_traversals(network, obs, matched_edges(network, settings, obs), settings)
    assert [t.edge_id for t in trav] == edges
    assert any(t.inferred for t in trav)


def test_single_noisy_blip_is_removed(network, settings, make_track):
    edges = path_edges((3, 1), (3, 4))
    obs = make_track(edges, speed_mps=5.0, interval_s=2.0)
    # Push one mid-edge point onto the parallel road ~110 m north.
    mid = len(obs) // 2
    obs[mid].latitude += 0.00095
    obs[mid].heading = None
    trav = extract_traversals(network, obs, matched_edges(network, settings, obs), settings)
    assert [t.edge_id for t in trav] == edges


def test_revisiting_an_edge_later_counts_again(network, settings, make_track):
    loop = path_edges((1, 1), (1, 2), (2, 2), (2, 1), (1, 1))
    obs = make_track(loop + loop, speed_mps=6.0)
    trav = extract_traversals(network, obs, matched_edges(network, settings, obs), settings)
    first = eid((1, 1), (1, 2))
    assert sum(1 for t in trav if t.edge_id == first) == 2


def test_far_from_road_observations_stay_unmatched(network, settings, make_track):
    obs = make_track(path_edges((1, 1), (1, 3)))
    obs[3].latitude += 0.01  # ~1.1 km away from everything
    m = matched_edges(network, settings, obs)
    assert m[3].edge_id is None and m[3].reason == "no_road_nearby"


def test_long_stop_splits_journeys(network, settings, make_track):
    a = make_track(path_edges((1, 1), (1, 5)), start=day(0))
    b = make_track(path_edges((1, 5), (4, 5)), start=a[-1].recorded_at)
    # Insert a 15-minute stationary period between them.
    from datetime import timedelta
    from city_explorer.core.models import GPSObservation
    stay = [GPSObservation(f"s{i}", "r", a[-1].latitude, a[-1].longitude,
                           a[-1].recorded_at + timedelta(seconds=30 * i), accuracy=5, speed=0)
            for i in range(1, 31)]
    shift = stay[-1].recorded_at - b[0].recorded_at + timedelta(seconds=2)
    for o in b:
        o.recorded_at += shift
    obs = a + stay + b
    matches = matched_edges(network, settings, obs)
    trav = extract_traversals(network, obs, matches, settings)
    journeys = split_journeys(network, "r", obs, trav, settings)
    assert len(journeys) == 2
    assert journeys[0].edge_ids[-1] == eid((1, 4), (1, 5))
    assert journeys[1].edge_ids[0] == eid((1, 5), (2, 5))
