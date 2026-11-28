from collections import Counter
from pyproj import Transformer
import osmnx as ox

from .gps import ParsedTrack


def _compress_consecutive(items):
    result = []
    previous = object()
    for item in items:
        if item != previous:
            result.append(item)
            previous = item
    return result


def match_track(
    graph,
    track: ParsedTrack,
    max_snap_distance_m: float = 35.0,
) -> tuple[dict[tuple[int, int, int], int], int, int]:
    """
    Snap GPX points to nearest directed OSM edges.

    Consecutive duplicate edge matches are compressed. Re-entering an edge
    later in the same track counts as another traversal. GPX segment boundaries
    and points too far from the road network break a traversal run.
    """
    projected = ox.project_graph(graph)
    transformer = Transformer.from_crs(
        "EPSG:4326", projected.graph["crs"], always_xy=True
    )

    xs, ys = transformer.transform(
        [p.longitude for p in track.points],
        [p.latitude for p in track.points],
    )

    edge_ids, distances = ox.distance.nearest_edges(
        projected, X=xs, Y=ys, return_dist=True
    )

    matched_sequence = []
    matched_points = 0
    ignored_points = 0
    previous_segment = None

    for point, edge, distance in zip(track.points, edge_ids, distances):
        if previous_segment is not None and point.segment_index != previous_segment:
            matched_sequence.append(None)
        previous_segment = point.segment_index

        if float(distance) > max_snap_distance_m:
            matched_sequence.append(None)
            ignored_points += 1
        else:
            matched_sequence.append(tuple(int(value) for value in edge))
            matched_points += 1

    runs = []
    current = []
    for edge in matched_sequence:
        if edge is None:
            if current:
                runs.append(current)
                current = []
        else:
            current.append(edge)
    if current:
        runs.append(current)

    counts: Counter = Counter()
    for run in runs:
        counts.update(_compress_consecutive(run))

    return dict(counts), matched_points, ignored_points
