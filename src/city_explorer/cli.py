"""city-explorer command-line interface."""
from __future__ import annotations

import argparse
import json
import random
import socket
import sys
import time
from pathlib import Path

from .config import get_settings


def _engine(verbose=True):
    from .services.engine import Engine
    return Engine.create(verbose=verbose)


def _latlon(text: str) -> tuple[float, float]:
    lat, lon = (float(x) for x in text.split(","))
    return lat, lon


def cmd_download(args):
    from .core.network import load_network
    from .storage.database import Database
    from .storage.road_repository import RoadRepository
    s = get_settings()
    s.ensure_dirs()
    network = load_network(s, refresh=args.refresh)
    if args.store_edges:
        n = RoadRepository(Database(s.db_path)).sync_edges(network.edges)
        print(f"Stored {n:,} road edges in {s.db_path}")


def cmd_serve(args):
    import uvicorn
    from .api.app import create_app
    from .api.deps import load_or_create_token
    s = get_settings()
    s.ensure_dirs()
    token = load_or_create_token(s.token_path)
    engine = _engine()
    app = create_app(engine, token=token)
    ssl = {}
    scheme = "http"
    if args.https:
        cert, key = _self_signed_cert(s.tls_dir)
        ssl = {"ssl_certfile": str(cert), "ssl_keyfile": str(key)}
        scheme = "https"
    ip = _lan_ip()
    print("\nCity Explorer is running.")
    print(f"  Map:        {scheme}://localhost:{args.port}/?token={token}")
    print(f"  Phone page: {scheme}://{ip}:{args.port}/collector?token={token}")
    print(f"  API token:  {token}   (also in {s.token_path})")
    if not args.https:
        print("  Note: phone browsers only allow GPS over HTTPS; use --https for the /collector page.")
    print()
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning", **ssl)


def _lan_ip() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("10.255.255.255", 1))
            return sock.getsockname()[0]
    except OSError:
        return "127.0.0.1"


def _self_signed_cert(directory: Path):
    import datetime
    import ipaddress
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    directory.mkdir(parents=True, exist_ok=True)
    cert_path, key_path = directory / "cert.pem", directory / "key.pem"
    ips_path = cert_path.with_suffix(".ips")
    ip = _lan_ip()
    # Reuse the certificate unless the laptop's LAN address changed.
    if cert_path.exists() and key_path.exists() and ips_path.exists() and ip in ips_path.read_text().split():
        return cert_path, key_path
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "city-explorer.local")])
    now = datetime.datetime.now(datetime.timezone.utc)
    sans = [x509.DNSName("localhost"), x509.IPAddress(ipaddress.ip_address("127.0.0.1")),
            x509.IPAddress(ipaddress.ip_address(ip))]
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - datetime.timedelta(days=1))
            .not_valid_after(now + datetime.timedelta(days=825))
            .add_extension(x509.SubjectAlternativeName(sans), critical=False).sign(key, hashes.SHA256()))
    key_path.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                           serialization.NoEncryption()))
    key_path.chmod(0o600)
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    cert_path.with_suffix(".ips").write_text(f"127.0.0.1 {ip}\n")
    return cert_path, key_path


def cmd_import(args):
    from .ingestion.ride_manager import import_gpx
    engine = _engine()
    for name in args.files:
        path = Path(name)
        try:
            result = import_gpx(engine, path.read_bytes(), path.stem)
        except ValueError as exc:
            print(f"Skipped {path}: {exc}")
            continue
        if result.duplicate:
            print(f"Skipped {path}: already imported as ride {result.ride_id}")
            continue
        s = result.summary
        print(f"Imported {path}: {s['matched']}/{s['observations']} points matched, "
              f"{s['traversals']} road traversals ({s['inferred_traversals']} inferred), "
              f"{s['distance_m'] / 1000:.2f} km")
        for r in s["routes"]:
            print(f"  route {r['route_id']}: {r['status']}")
        if s.get("warning"):
            print(f"  warning: {s['warning']}")


def cmd_stats(args):
    engine = _engine(verbose=False)
    st = engine.exploration.stats()
    c = st["coverage"]
    print("City Explorer statistics")
    print("------------------------")
    print(f"Rides:                 {st['rides']:,}  ({st['observations']:,} GPS observations)")
    print(f"Explored:              {c['explored_road_km']:,} of {c['total_road_km']:,} km "
          f"({c['explored_fraction'] * 100:.2f}%)")
    print(f"Directed edges used:   {st['edges_travelled']:,}  ({st['edge_traversals']:,} passes)")
    print(f"Well-known edges:      {st['well_known_edges']:,}")
    print(f"Routes:                {st['routes']} ({st['familiar_routes']} familiar)")
    if args.json:
        print(json.dumps(st, indent=2))


def cmd_routes(args):
    engine = _engine(verbose=False)
    for r in engine.routes.list_routes():
        d = engine.exploration.route_dict(r, with_geometry=False)
        print(f"{r.id}  {d['name'] or '(unnamed)':20}  {d['traversal_count']:>3}x  {d['length_m'] / 1000:5.2f} km  "
              f"{'familiar' if d['familiar'] else ''}")


def cmd_reprocess(args):
    engine = _engine()
    if args.routes_only:
        print(f"Rebuilt routes: {engine.processor.rebuild_routes()}")
    else:
        print(f"Reprocessed {engine.processor.reprocess_all()} rides from raw observations")


def cmd_token(args):
    from .api.deps import load_or_create_token
    print(load_or_create_token(get_settings().token_path))


def cmd_synth(args):
    """Generate a synthetic GPX along a planned route (for testing/demos)."""
    from .core.routing import NavigationMode
    from .tools.synth import synth_track, to_gpx
    engine = _engine(verbose=False)
    path = engine.routing.plan(_latlon(args.origin), _latlon(args.destination), NavigationMode(args.mode))
    obs = synth_track(engine.network, path.edge_ids, speed_mps=args.speed, interval_s=args.interval,
                      noise_m=args.noise, seed=args.seed)
    Path(args.out).write_text(to_gpx(obs, name=args.name))
    print(f"Wrote {args.out}: {len(obs)} points, {path.length_m / 1000:.2f} km (synthetic)")


def cmd_simulate(args):
    """Replay a GPX file to a running server as a live ride, including
    simulated network outages (buffer + retry) and out-of-order delivery."""
    import httpx
    from .ingestion.gpx_importer import parse_gpx_file
    from .storage.database import to_iso
    token = args.token or _read_token()
    headers = {"Authorization": f"Bearer {token}"}
    client = httpx.Client(base_url=args.url, headers=headers, timeout=30, verify=False)
    ride_id = f"sim{int(time.time())}"
    parsed = parse_gpx_file(args.gpx, ride_id)
    import uuid
    obs = parsed.observations
    for o in obs:
        o.id = str(uuid.uuid4())
    client.post("/rides/start", json={"ride_id": ride_id, "started_at": to_iso(obs[0].recorded_at)}).raise_for_status()
    print(f"Simulating ride {ride_id} with {len(obs)} points (open the map to watch)")
    rng = random.Random(args.seed)
    buffer = []
    offline_until = -1
    for i, o in enumerate(obs):
        buffer.append({"id": o.id, "latitude": o.latitude, "longitude": o.longitude,
                       "recorded_at": to_iso(o.recorded_at), "accuracy": o.accuracy or 8.0,
                       "speed": o.speed, "heading": o.heading})
        if args.outage_every and i and i % args.outage_every == 0:
            offline_until = i + args.outage_length
            print(f"  [offline for {args.outage_length} points: buffering]")
        if i >= offline_until and len(buffer) >= args.batch:
            batch = buffer[:]
            if args.shuffle:
                rng.shuffle(batch)
            r = client.post(f"/rides/{ride_id}/observations", json={"observations": batch})
            r.raise_for_status()
            if args.resend and rng.random() < 0.2:
                client.post(f"/rides/{ride_id}/observations", json={"observations": batch})  # duplicate delivery
            buffer.clear()
        time.sleep(args.delay)
    if buffer:
        client.post(f"/rides/{ride_id}/observations", json={"observations": buffer}).raise_for_status()
    res = client.post(f"/rides/{ride_id}/stop").json()
    print(json.dumps(res["summary"], indent=2))


def _read_token() -> str:
    import os
    if os.environ.get("CITY_EXPLORER_TOKEN"):
        return os.environ["CITY_EXPLORER_TOKEN"]
    p = get_settings().token_path
    if not p.exists():
        sys.exit("No API token found; start the server once or pass --token")
    return p.read_text().strip()


def build_parser():
    p = argparse.ArgumentParser(prog="city-explorer", description="Personal road familiarity and navigation engine")
    sub = p.add_subparsers(dest="command", required=True)

    d = sub.add_parser("download-network", help="Download/cache and index the Bengaluru road network")
    d.add_argument("--refresh", action="store_true", help="re-download from OpenStreetMap")
    d.add_argument("--store-edges", action="store_true", help="also copy road edges into SQLite")
    d.set_defaults(func=cmd_download)

    s = sub.add_parser("serve", help="Run the API, live map and phone collector")
    s.add_argument("--host", default=get_settings().host)
    s.add_argument("--port", type=int, default=get_settings().port)
    s.add_argument("--https", action="store_true", help="serve HTTPS with a self-signed certificate")
    s.set_defaults(func=cmd_serve)

    i = sub.add_parser("import-gpx", help="Import GPX ride files")
    i.add_argument("files", nargs="+")
    i.set_defaults(func=cmd_import)

    st = sub.add_parser("stats", help="Exploration statistics")
    st.add_argument("--json", action="store_true")
    st.set_defaults(func=cmd_stats)

    sub.add_parser("routes", help="List recognised routes").set_defaults(func=cmd_routes)

    rp = sub.add_parser("reprocess", help="Rebuild everything derived from raw GPS observations")
    rp.add_argument("--routes-only", action="store_true")
    rp.set_defaults(func=cmd_reprocess)

    sub.add_parser("token", help="Print the API token").set_defaults(func=cmd_token)

    sy = sub.add_parser("synth-gpx", help="Write a synthetic GPX along a planned route")
    sy.add_argument("--from", dest="origin", required=True, help="lat,lon")
    sy.add_argument("--to", dest="destination", required=True, help="lat,lon")
    sy.add_argument("--mode", default="normal", choices=["normal", "familiar", "balanced", "exploration"])
    sy.add_argument("--speed", type=float, default=8.0)
    sy.add_argument("--interval", type=float, default=2.0)
    sy.add_argument("--noise", type=float, default=4.0)
    sy.add_argument("--seed", type=int, default=None)
    sy.add_argument("--name", default="Synthetic ride")
    sy.add_argument("--out", required=True)
    sy.set_defaults(func=cmd_synth)

    sm = sub.add_parser("simulate", help="Replay a GPX as a live ride against a running server")
    sm.add_argument("gpx")
    sm.add_argument("--url", default="http://127.0.0.1:8000")
    sm.add_argument("--token")
    sm.add_argument("--delay", type=float, default=0.2, help="seconds between points")
    sm.add_argument("--batch", type=int, default=3)
    sm.add_argument("--outage-every", type=int, default=0, help="simulate a network outage every N points")
    sm.add_argument("--outage-length", type=int, default=20)
    sm.add_argument("--shuffle", action="store_true", help="deliver each batch out of order")
    sm.add_argument("--resend", action="store_true", help="randomly deliver batches twice")
    sm.add_argument("--seed", type=int, default=0)
    sm.set_defaults(func=cmd_simulate)
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        args.func(args)
    except KeyboardInterrupt:
        sys.exit(130)


if __name__ == "__main__":
    main()
