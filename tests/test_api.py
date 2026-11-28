import pytest
from fastapi.testclient import TestClient

from city_explorer.api.app import create_app
from city_explorer.storage.database import to_iso
from city_explorer.tools.synth import to_gpx

from conftest import day, path_edges

TOKEN = "test-token"
H = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture()
def client(engine):
    with TestClient(create_app(engine, token=TOKEN)) as c:
        yield c


def payload(obs):
    return {"observations": [
        {"id": o.id, "latitude": o.latitude, "longitude": o.longitude, "recorded_at": to_iso(o.recorded_at),
         "accuracy": o.accuracy, "speed": o.speed, "heading": o.heading} for o in obs]}


def test_auth_required(client):
    assert client.get("/health").status_code == 200
    assert client.get("/stats").status_code == 401
    assert client.get("/stats", headers={"Authorization": "Bearer nope"}).status_code == 401
    assert client.get("/stats", headers=H).status_code == 200
    assert client.get(f"/stats?token={TOKEN}").status_code == 200


def test_ride_flow_over_http(client, make_track):
    r = client.post("/rides/start", json={"ride_id": "s1"}, headers=H).json()
    assert r["created"] and r["ride"]["status"] == "RECORDING"
    obs = make_track(path_edges((1, 1), (1, 5)), ride_id="s1", start=day(0))
    first = client.post("/rides/s1/observations", json=payload(obs), headers=H).json()
    again = client.post("/rides/s1/observations", json=payload(obs), headers=H).json()
    assert first["stored"] == len(obs) and again["duplicates"] == len(obs)
    bad = client.post("/rides/s1/observations", json={"observations": [{"latitude": 1}]}, headers=H).json()
    assert bad["rejected"]
    stop = client.post("/rides/s1/stop", headers=H).json()
    assert stop["ride"]["status"] == "COMPLETED" and stop["summary"]["traversals"] == 4
    fam = client.get("/roads/familiarity", headers=H).json()
    assert len(fam["features"]) == 4
    edge = fam["features"][0]["properties"]["edge_id"]
    road = client.get(f"/roads/{edge}", headers=H).json()["properties"]
    assert road["traversal_count"] == 1 and road["surface"] is None
    path = client.get("/rides/s1/path", headers=H).json()
    assert len(path["observations"]) == len(obs)
    assert client.post("/rides/s1/pause", headers=H).status_code == 409
    assert client.delete("/rides/s1", headers=H).status_code == 200
    assert client.get("/rides/s1", headers=H).status_code == 404


def test_gpx_upload(client, make_track):
    gpx = to_gpx(make_track(path_edges((3, 1), (3, 4)), start=day(0)))
    res = client.post("/imports/gpx", files={"file": ("a.gpx", gpx, "application/gpx+xml")}, headers=H).json()
    assert not res["duplicate"] and res["summary"]["traversals"] == 3
    dup = client.post("/imports/gpx", files={"file": ("a.gpx", gpx, "application/gpx+xml")}, headers=H).json()
    assert dup["duplicate"]


def test_routing_endpoints(client):
    body = {"origin": {"lat": 12.953, "lon": 77.582}, "destination": {"lat": 12.953, "lon": 77.586}}
    plan = client.post("/routing/plan", json={**body, "mode": "exploration"}, headers=H).json()
    assert plan["edge_ids"] and plan["geometry"]["type"] == "LineString"
    cmp = client.post("/routing/compare", json=body, headers=H).json()
    assert set(cmp) == {"familiar", "exploration", "normal", "balanced"}


def test_live_deviation_events_over_websocket(client, engine, make_track):
    route = path_edges((2, 0), (2, 7))
    for i in range(3):  # make it a familiar route
        rid = f"h{i}"
        client.post("/rides/start", json={"ride_id": rid}, headers=H)
        client.post(f"/rides/{rid}/observations",
                    json=payload(make_track(route, ride_id=rid, start=day(i))), headers=H)
        client.post(f"/rides/{rid}/stop", headers=H)
    routes = client.get("/routes", headers=H).json()["routes"]
    assert len(routes) == 1 and routes[0]["familiar"]

    client.post("/rides/start", json={"ride_id": "live"}, headers=H)
    detour = make_track(path_edges((2, 0), (2, 5), (5, 5)), ride_id="live", start=day(10))
    with client.websocket_connect(f"/ws/rides/live?token={TOKEN}") as ws:
        assert ws.receive_json()["type"] == "subscribed"
        for k in range(0, len(detour), 5):
            client.post("/rides/live/observations", json=payload(detour[k:k + 5]), headers=H)
        seen = []
        client.post("/rides/live/pause", headers=H)  # sentinel event: everything before it is queued
        while True:
            ev = ws.receive_json()
            seen.append(ev)
            if ev["type"] == "ride_status":
                break
    types = {e["type"] for e in seen}
    assert {"location", "route_recognized", "navigation_state", "reentry"} <= types
    states = [e["state"] for e in seen if e["type"] == "navigation_state"]
    assert "DEVIATION_DETECTED" in states
    reentry = next(e for e in seen if e["type"] == "reentry")["plan"]
    assert reentry["reentry_position"] > 4 and reentry["path_edge_ids"]

    active = client.get("/navigation", headers=H).json()["sessions"]
    sid = active[0]["session_id"]
    out = client.post(f"/navigation/{sid}/continue-alternative", headers=H).json()
    assert out["session"]["state"] == "USER_CHOSE_ALTERNATIVE"


def test_explicit_navigation_with_destination(client, make_track):
    client.post("/rides/start", json={"ride_id": "n1"}, headers=H)
    obs = make_track(path_edges((1, 1), (1, 2)), ride_id="n1", start=day(0))
    client.post("/rides/n1/observations", json=payload(obs), headers=H)
    res = client.post("/navigation/start", json={"mode": "exploration", "destination": {"lat": 12.955, "lon": 77.586}},
                      headers=H)
    assert res.status_code == 200, res.text
    session = res.json()["session"]
    assert session["ride_id"] == "n1" and session["route_edge_ids"]
    client.post("/navigation/stop", json={"session_id": session["session_id"]}, headers=H)
    assert client.get("/navigation", headers=H).json()["sessions"] == []


def test_location_latest(client, make_track):
    empty = client.get("/location/latest", headers=H).json()
    assert empty == {"fix": None, "ride_active": False, "active_ride_id": None}

    client.post("/rides/start", json={"ride_id": "done"}, headers=H)
    client.post("/rides/done/observations",
                json=payload(make_track(path_edges((1, 1), (1, 3)), ride_id="done", start=day(0))), headers=H)
    client.post("/rides/done/stop", headers=H)
    live = make_track(path_edges((4, 1), (4, 3)), ride_id="live", start=day(1))
    client.post("/rides/start", json={"ride_id": "live"}, headers=H)
    client.post("/rides/live/observations", json=payload(live), headers=H)

    latest = client.get("/location/latest", headers=H).json()
    newest = max(live, key=lambda o: o.recorded_at)
    assert latest["ride_active"] and latest["active_ride_id"] == "live"
    assert latest["fix"]["id"] == newest.id and latest["fix"]["ride_id"] == "live"
    assert latest["fix"]["latitude"] == pytest.approx(newest.latitude)
    assert latest["fix"]["age_s"] > 0

    client.post("/rides/live/stop", headers=H)
    after = client.get("/location/latest", headers=H).json()
    assert not after["ride_active"] and after["active_ride_id"] is None
    assert after["fix"]["id"] == newest.id
    assert client.get("/location/latest").status_code == 401
