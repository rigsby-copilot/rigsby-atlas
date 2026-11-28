from explorer.storage import initialize, record_track, get_edge_counts, get_stats


def test_track_recording_is_atomic_and_accumulates(tmp_path):
    db = tmp_path / "test.db"
    initialize(db)
    record_track("a", "one.gpx", {(1, 2, 0): 1, (2, 3, 0): 1}, 10, 0, db)
    record_track("b", "two.gpx", {(1, 2, 0): 1}, 8, 0, db)
    assert get_edge_counts(db) == {(1, 2, 0): 2, (2, 3, 0): 1}
    assert get_stats(db)["tracks_imported"] == 2
