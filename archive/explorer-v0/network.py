from pathlib import Path

import osmnx as ox

from .config import CITY, GRAPH_PATH


def load_network(refresh: bool = False):
    """Load the cached Bengaluru drive graph, downloading it if needed."""
    if GRAPH_PATH.exists() and not refresh:
        print(f"Loading cached road network: {GRAPH_PATH}")
        return ox.load_graphml(GRAPH_PATH)

    print(f"Downloading drivable road network for {CITY} from OpenStreetMap...")
    ox.settings.use_cache = True
    ox.settings.log_console = True

    graph = ox.graph_from_place(
        CITY,
        network_type="drive",
        simplify=True,
        retain_all=False,
    )
    ox.save_graphml(graph, GRAPH_PATH)
    print(f"Saved {graph.number_of_nodes():,} nodes and "
          f"{graph.number_of_edges():,} directed edges to {GRAPH_PATH}")
    return graph
