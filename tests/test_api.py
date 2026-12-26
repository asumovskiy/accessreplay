from time import time
from uuid import uuid4

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from accessreplay.api import create_app
from accessreplay.auth import Authentication

ASK = {
    "kind": "request",
    "resource": "billing",
    "action": "deploy",
    "minutes": 30,
    "reason": "release an update",
}


@pytest.fixture(scope="module")
def signing_key():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture
def client(store, dsn, tmp_path, signing_key):
    path = tmp_path / "issuer.pem"
    path.write_bytes(
        signing_key.public_key().public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
        )
    )
    auth = Authentication(path, "test-issuer", "accessreplay")
    with TestClient(create_app(dsn, auth, run_worker=False)) as c:
        yield c


@pytest.fixture
def headers(signing_key):
    def create(actor="nina", **claims):
        now = int(time())
        data = {
            "iss": "test-issuer",
            "aud": "accessreplay",
            "sub": actor,
            "iat": now,
            "exp": now + 600,
            "tenant": "north",
            **claims,
        }
        bearer = jwt.encode(data, signing_key, algorithm="RS256")
        return {"Authorization": "Bearer " + bearer, "Idempotency-Key": str(uuid4())}

    return create


def test_authenticates_issuer_tenant_and_lifetime(client, headers):
    assert client.get("/health").status_code == 200
    assert client.get("/").status_code == 404
    assert client.get("/api/workspace", headers={"X-Demo-Actor": "nina"}).status_code == 401
    for claims in [
        {"iss": "other"},
        {"aud": "other"},
        {"exp": int(time()) - 1},
        {"exp": int(time()) + 3700},
        {"tenant": "meridian_demo"},
    ]:
        assert client.get("/api/workspace", headers=headers(**claims)).status_code == 401
    assert client.get("/api/workspace", headers=headers("missing")).status_code == 403
    assert client.get("/api/workspace", headers=headers()).status_code == 200


def test_operator_claims_cannot_replace_directory_roles(client, headers):
    auth = headers("max", roles=["security", "auditor"])
    body = client.get("/api/workspace", headers=auth).json()
    assert [p["id"] for p in body["directory"]] == ["max"]
    assert body["policy"] is None
    for path in ["history", "integrity", "activity"]:
        assert client.get("/api/" + path, headers=auth).status_code == 403
    assert client.post("/api/commands", json=ASK, headers=auth).status_code == 403


def test_ticket_is_bound_to_principal_and_tenant(client, headers):
    h = headers()
    assert (
        client.post("/api/commands", json={**ASK, "subject": "leo"}, headers=h).status_code == 422
    )
    assert client.post("/api/commands", json=ASK, headers=h).json()["ticket"] == 2
    assert client.post("/api/commands", json=ASK, headers=h).json()["replayed"]
    assert client.get("/api/workspace", headers=headers(tenant="south")).json()["tickets"] == []
    assert client.get("/api/workspace", headers=headers("max")).json()["tickets"] == []
    assert (
        client.get("/api/workspace", headers=headers("mira")).json()["tickets"][0]["status"]
        == "pending"
    )
    assert client.get("/api/history", headers=headers(), params={"limit": 1}).json()["before"] == 2
    assert client.get("/api/integrity", headers=headers()).json()["verified"]


def test_review_and_replay_via_http(client, headers):
    result = client.post("/api/commands", headers=headers(), json=ASK).json()
    prior = result["at"]
    for reviewer, lane in [("timur", "reviewer"), ("mira", "security")]:
        payload = {
            "kind": "review",
            "ticket": 2,
            "expected": result["seq"],
            "lane": lane,
            "approve": True,
            "reason": "approved release",
        }
        response = client.post("/api/commands", json=payload, headers=headers(reviewer))
        assert response.status_code == 200
        result = response.json()
    assert result["status"] == "active"
    target = {"subject": "nina", "resource": "billing", "action": "deploy"}
    assert (
        client.post("/api/explain", headers=headers(), json=target).json()["decision"]["effect"]
        == "allow"
    )
    past = client.post("/api/explain", headers=headers(), json=target, params={"at": prior})
    assert past.json()["decision"]["effect"] == "approval"
    assert (
        client.post(
            "/api/commands", headers=headers(), json={"kind": "check", "target": target}
        ).json()["grant"]
        == 2
    )
    assert client.get("/api/activity", headers=headers()).json()["pending"] == 1
    shadow = client.post("/api/simulate?history=true", headers=headers(), json={"rules": []}).json()
    assert shadow["removed"] == 1 and shadow["verified"]
