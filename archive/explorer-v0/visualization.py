import folium
import osmnx as ox

from .config import BENGALURU_CENTER, OUTPUT_DIR
from .familiarity import familiarity_style
from .storage import get_edge_counts


def create_map(graph, output_path=None):
    output_path = output_path or OUTPUT_DIR / "bengaluru.html"
    edge_counts = get_edge_counts()

    # Use OSMnx edge geometries so curved roads are drawn accurately.
    _, edges = ox.convert.graph_to_gdfs(graph, nodes=True, edges=True)
    fmap = folium.Map(
        location=BENGALURU_CENTER,
        zoom_start=12,
        tiles="OpenStreetMap",
        control_scale=True,
    )

    # Add roads as individual features. This is intentionally simple for the
    # first MVP; large-city rendering can later be optimized with GeoJSON/vector tiles.
    for (u, v, key), row in edges.iterrows():
        passes = edge_counts.get((int(u), int(v), int(key)), 0)
        color, label = familiarity_style(passes)
        geometry = row.geometry
        if geometry is None:
            continue
        coords = [(lat, lon) for lon, lat in geometry.coords]
        name = row.get("name", "Unnamed road")
        if isinstance(name, list):
            name = ", ".join(str(item) for item in name)
        tooltip = (
            f"{name} · {passes} pass(es) · {label}"
        )
        folium.PolyLine(
            coords,
            color=color,
            weight=3 if passes else 2,
            opacity=0.85 if passes else 0.35,
            tooltip=tooltip,
        ).add_to(fmap)

    legend = """
    <div style="
      position: fixed; bottom: 24px; left: 24px; z-index: 9999;
      background: white; padding: 12px 14px; border-radius: 8px;
      box-shadow: 0 1px 8px rgba(0,0,0,.25); font: 13px sans-serif;">
      <b>Road familiarity</b><br>
      <span style="color:#9CA3AF">●</span> 0 · Unexplored<br>
      <span style="color:#3B82F6">●</span> 1–2 · Encountered<br>
      <span style="color:#EAB308">●</span> 3–5 · Getting familiar<br>
      <span style="color:#F97316">●</span> 6–9 · Familiar<br>
      <span style="color:#16A34A">●</span> 10+ · Well known
    </div>
    """
    fmap.get_root().html.add_child(folium.Element(legend))
    fmap.save(str(output_path))
    return output_path
