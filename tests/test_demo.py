import pytest
from fastapi.testclient import TestClient

from accessreplay.api import create_app
from accessreplay.auth import Authentication
from accessreplay.demo import seed


def test_demo_mode_requires_a_loopback_client_and_origin(store, dsn):
    with store.connect() as db:
        seed(db)
    auth = Authentication(None, "", "", demo=True)
    with TestClient(
        create_app(dsn, auth), base_url="http://127.0.0.1", client=("192.0.2.2", 2400)
    ) as remote:
        assert remote.get("/api/workspace").status_code == 403
        assert remote.get("/api/demo/actors").status_code == 403
    with TestClient(
        create_app(dsn, auth), base_url="http://127.0.0.1", client=("127.0.0.1", 2401)
    ) as local:
        assert local.get("/api/workspace", headers={"Host": "other.example"}).status_code == 400
        assert (
            local.post(
                "/api/commands", json={}, headers={"Origin": "https://example.com"}
            ).status_code
            == 403
        )
        response = local.get("/api/workspace")
        assert response.headers["Cache-Control"] == "no-store"
        assert response.json()["demo"] is True
        assert len(local.get("/api/demo/actors").json()["people"]) == 8


def test_missing_public_key_does_not_enable_the_demo():
    with pytest.raises(ValueError, match="issuer"):
        Authentication(None, "", "")
