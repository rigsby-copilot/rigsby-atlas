"""Familiar route detection (spec 3.4).

Routes are ordered sequences of *directed* edge ids, so A->B and B->A are
naturally different routes. Similarity between two edge sequences is
length-weighted so that a handful of tiny intersection edges cannot
dominate the comparison.

A single journey never creates a route: a route is created only when at
least ``route_min_repeats`` mutually similar journeys exist, and it is
reported as *familiar* once its traversal count reaches
``route_familiar_threshold``.
"""
from __future__ import annotations

from dataclasses import dataclass

from .geo import haversine_m
from .network import RoadNetwork


@dataclass(frozen=True)
class Overlap:
    coverage: float  # share of the reference sequence covered by the candidate
    precision: float  # share of the candidate that lies on the reference


def overlap(network: RoadNetwork, candidate: list[str], reference: list[str]) -> Overlap:
    cand, ref = set(candidate), set(reference)
    if not cand or not ref:
        return Overlap(0.0, 0.0)
    length = lambda ids: sum(network.edge(e).length for e in ids if network.has_edge(e))  # noqa: E731
    common = length(cand & ref)
    ref_len, cand_len = length(ref), length(cand)
    return Overlap(
        coverage=common / ref_len if ref_len else 0.0,
        precision=common / cand_len if cand_len else 0.0,
    )


def is_same_route(o: Overlap, settings) -> bool:
    return o.coverage >= settings.route_match_coverage and o.precision >= settings.route_match_precision


def is_partial(o: Overlap, settings) -> bool:
    """The journey stays mostly on the route but covers only part of it."""
    return o.coverage >= settings.route_partial_coverage and o.precision >= 0.8


def mutually_similar(network, a: list[str], b: list[str], settings) -> bool:
    return is_same_route(overlap(network, a, b), settings) and is_same_route(overlap(network, b, a), settings)


def consensus_sequence(network: RoadNetwork, sequences: list[list[str]]) -> list[str]:
    """The medoid sequence: the observed journey most similar to all others.

    Using a real observed sequence (rather than a synthetic merge) guarantees
    the stored route is a connected path the user has actually driven.
    """
    if len(sequences) == 1:
        return list(sequences[0])
    best, best_score = sequences[-1], -1.0
    for i, s in enumerate(sequences):
        score = sum(overlap(network, t, s).coverage for j, t in enumerate(sequences) if j != i)
        if score > best_score + 1e-9:
            best, best_score = s, score
    return list(best)


def endpoints_close(a_origin, a_dest, b_origin, b_dest, radius_m: float) -> bool:
    return (
        haversine_m(*a_origin, *b_origin) <= radius_m
        and haversine_m(*a_dest, *b_dest) <= radius_m
    )


def find_contiguous_match(route: list[str], recent: list[str]) -> int | None:
    """If ``recent`` appears in order within ``route``, return its last position.

    Used for live recognition: the most recent matched edges of a ride must be
    an ordered subsequence of the route (gaps of skipped edges allowed).
    """
    if not recent:
        return None
    pos = -1
    for edge_id in recent:
        try:
            pos = route.index(edge_id, pos + 1)
        except ValueError:
            return None
    return pos
