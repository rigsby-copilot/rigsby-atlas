from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = ROOT / "data"
NETWORK_DIR = DATA_DIR / "networks"
TRACK_DIR = DATA_DIR / "tracks"
OUTPUT_DIR = ROOT / "output"
DB_PATH = DATA_DIR / "explorer.db"

CITY = "Bengaluru, Karnataka, India"
GRAPH_PATH = NETWORK_DIR / "bengaluru_drive.graphml"

# Approximate city centre, used only as the initial map viewport.
BENGALURU_CENTER = (12.9716, 77.5946)

for directory in (DATA_DIR, NETWORK_DIR, TRACK_DIR, OUTPUT_DIR):
    directory.mkdir(parents=True, exist_ok=True)
