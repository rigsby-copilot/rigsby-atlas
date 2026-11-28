import argparse
from pathlib import Path

from .config import GRAPH_PATH, OUTPUT_DIR
from .familiarity import familiarity_style
from .gps import parse_gpx
from .matcher import match_track
from .network import load_network
from .storage import already_imported, get_stats, initialize, record_track
from .visualization import create_map


def cmd_download(args):
    graph = load_network(refresh=args.refresh)
    print(f"Network ready: {graph.number_of_nodes():,} nodes, "
          f"{graph.number_of_edges():,} directed edges")


def cmd_import(args):
    initialize()
    graph = load_network()
    for filename in args.files:
        path = Path(filename)
        track = parse_gpx(path)
        if already_imported(track.sha256):
            print(f"Skipped {path}: this exact GPX file was already imported")
            continue

        counts, matched, ignored = match_track(
            graph, track, max_snap_distance_m=args.max_snap_distance
        )
        record_track(
            track.sha256,
            path.name,
            counts,
            matched,
            ignored,
        )
        print(
            f"Imported {path}: {matched} points matched, {ignored} ignored, "
            f"{sum(counts.values())} traversal(s) counted across {len(counts)} edges"
        )


def cmd_map(args):
    initialize()
    graph = load_network()
    output = Path(args.output) if args.output else OUTPUT_DIR / "bengaluru.html"
    path = create_map(graph, output)
    print(f"Map written to {path}")


def cmd_stats(args):
    initialize()
    stats = get_stats()
    print("City Explorer statistics")
    print("------------------------")
    print(f"GPX files imported:       {stats['tracks_imported']:,}")
    print(f"Road edges traversed:     {stats['roads_traversed']:,}")
    print(f"Recorded edge passes:     {stats['total_edge_traversals']:,}")
    print(f"Well-known edges (10+):   {stats['well_known_edges']:,}")


def build_parser():
    parser = argparse.ArgumentParser(
        prog="city-explorer",
        description="Track your familiarity with city roads from GPX files.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    download = sub.add_parser("download-network", help="Download/cache Bengaluru roads")
    download.add_argument("--refresh", action="store_true")
    download.set_defaults(func=cmd_download)

    importer = sub.add_parser("import-gpx", help="Import one or more GPX tracks")
    importer.add_argument("files", nargs="+")
    importer.add_argument("--max-snap-distance", type=float, default=35.0)
    importer.set_defaults(func=cmd_import)

    map_parser = sub.add_parser("map", help="Generate the interactive HTML map")
    map_parser.add_argument("--output")
    map_parser.set_defaults(func=cmd_map)

    stats = sub.add_parser("stats", help="Show traversal statistics")
    stats.set_defaults(func=cmd_stats)
    return parser


def main():
    parser = build_parser()
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
