from harness.api.static import frontend_file


def test_frontend_file_stays_inside_dist(tmp_path):
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "favicon.ico").write_text("icon")
    (tmp_path / "secret.json").write_text("key")
    (dist / "link.json").symlink_to(tmp_path / "secret.json")
    dist = dist.resolve()

    assert frontend_file(dist, "favicon.ico") == dist / "favicon.ico"
    assert frontend_file(dist, "../secret.json") is None
    assert frontend_file(dist, str(tmp_path / "secret.json")) is None
    assert frontend_file(dist, "link.json") is None
    assert frontend_file(dist, "") is None
    assert frontend_file(dist, "some/client/route") is None
