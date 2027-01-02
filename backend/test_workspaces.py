from flask_bcrypt import generate_password_hash

from app import create_app
from models import Client, User, db


def test_separate_workspaces_and_authorization(tmp_path):
    app = create_app({
        "TESTING": True,
        "SQLALCHEMY_DATABASE_URI": f"sqlite:///{tmp_path / 'admin.db'}",
        "JWT_SECRET_KEY": "test-secret-key-with-at-least-32-characters",
        "CRM_SELLER_DATABASES": {"aureliano@example.com": f"sqlite:///{tmp_path / 'seller.db'}", "other@example.com": f"sqlite:///{tmp_path / 'other.db'}"},
        "CRM_SHARED_SALES_EMAILS": "aureliano@example.com",
    })
    with app.app_context():
        db.session.add(User(email="admin@example.com", name="Admin", password=generate_password_hash("adminpass").decode(), is_admin=True))
        db.session.add(Client(name="Cliente privado", business_name="Privado", email="secreto@example.com", sales_process="Conversación de ejemplo"))
        db.session.commit()
    result = app.test_cli_runner().invoke(args=["create-seller"], input="aureliano@example.com\nAureliano\npassword123\npassword123\n")
    assert result.exit_code == 0, result.output
    result = app.test_cli_runner().invoke(args=["create-seller"], input="other@example.com\nOtro\npassword123\npassword123\n")
    assert result.exit_code == 0, result.output
    client = app.test_client()

    def login(email, password):
        response = client.post("/auth/login-persistent", json={"email": email, "password": password})
        assert response.status_code == 200
        return {"Authorization": "Bearer " + response.get_json()["access_token"]}

    admin = login("admin@example.com", "adminpass")
    seller = login("aureliano@example.com", "password123")
    other = login("other@example.com", "password123")
    spaces = client.get("/api/workspaces", headers=admin).get_json()["data"]
    assert len(spaces) == 2 and spaces[0]["name"] == "Aureliano"
    selected = {**admin, "X-CRM-Workspace": str(spaces[0]["id"])}

    def names(headers):
        response = client.get("/api/clients", headers=headers)
        assert response.status_code == 200
        return [item["name"] for item in response.get_json()["data"]["items"]]

    assert names(admin) == ["Cliente privado"]
    assert names(seller) == []
    assert names(selected) == []
    assert client.get("/api/clients/1", headers=seller).status_code == 404
    assert client.get("/api/clients/1/sales-process", headers=seller).status_code == 404
    shared_response = client.get("/api/shared-sales-conversations", headers=seller)
    assert shared_response.status_code == 200
    shared = shared_response.get_json()["data"]
    assert len(shared) == 1 and shared[0]["conversation_content"] == "Conversación de ejemplo"
    assert "email" not in shared[0] and "payment_amount" not in shared[0] and "status" not in shared[0]
    assert client.get("/api/sales-conversations", headers=admin).get_json()["data"][0]["status"] == "active"
    with app.app_context():
        db.session.get(Client, 1).status = "cancelled"
        db.session.commit()
    assert "status" not in client.get("/api/shared-sales-conversations", headers=seller).get_json()["data"][0]
    assert client.get("/api/sales-conversations", headers=admin).get_json()["data"][0]["status"] == "cancelled"
    assert client.put("/api/clients/1/sales-process", headers=seller, json={"content": "cambio"}).status_code == 404
    assert client.put("/api/shared-sales-conversations", headers=seller, json={"content": "cambio"}).status_code == 405
    assert client.get("/api/shared-sales-conversations", headers=admin).status_code == 403
    assert client.get("/api/shared-sales-conversations", headers=other).status_code == 403
    assert client.get("/user/me", headers=other).get_json()["can_view_shared_sales"] is False
    assert client.get("/api/exports/business-master-report", headers=seller).get_json()["data"]["clients"] == []
    assert client.get("/api/clients", headers={**seller, "X-CRM-Workspace": str(spaces[0]["id"])}).status_code == 403
    assert client.get("/api/workspaces", headers=seller).status_code == 403
    created = client.post("/api/clients", headers=seller, json={"name": "Venta de Aureliano", "business_name": "Negocio", "sale_date": "2026-07-01", "signup_date": "2026-07-01", "country": "Argentina", "currency": "ARS"})
    assert created.status_code == 201
    assert names(selected) == ["Venta de Aureliano"]
    assert names(admin) == ["Cliente privado"]
    assert client.patch("/api/clients/1", headers=selected, json={"name": "Venta compartida"}).status_code == 200
    assert names(seller) == ["Venta compartida"]
    assert names(admin) == ["Cliente privado"]
    assert client.put("/api/clients/1/sales-process", headers=seller, json={"content": "Texto propio"}).status_code == 200
    assert client.get("/api/shared-sales-conversations", headers=seller).get_json()["data"][0]["conversation_content"] == "Conversación de ejemplo"
    note = client.post("/api/pending-notes", headers=seller, json={"text": "Llamar", "priority": "urgent", "client_id": 1})
    assert note.status_code == 201
    assert note.get_json()["data"]["client_name"] == "Venta compartida"
    assert note.get_json()["data"]["priority"] == "urgent"
    assert client.get("/api/pending-notes", headers=selected).get_json()["data"][0]["text"] == "Llamar"
    assert client.get("/api/pending-notes", headers=admin).get_json()["data"] == []
    with app.app_context():
        account = User.query.filter_by(email="aureliano@example.com").one()
        account.is_active = False
        db.session.commit()
    assert client.get("/api/clients", headers=seller).status_code == 401
    assert client.get("/api/clients", headers=selected).status_code == 404


def test_rejects_using_main_database_for_seller(tmp_path):
    import pytest
    uri = f"sqlite:///{tmp_path / 'same.db'}"
    with pytest.raises(RuntimeError, match="base propia"):
        create_app({"TESTING": True, "SQLALCHEMY_DATABASE_URI": uri,
                    "JWT_SECRET_KEY": "test-secret-key-with-at-least-32-characters",
                    "CRM_SELLER_DATABASES": {"seller@example.com": uri}})


def test_unconfigured_seller_cannot_fall_back_to_admin_database(tmp_path):
    app = create_app({"TESTING": True,
                      "SQLALCHEMY_DATABASE_URI": f"sqlite:///{tmp_path / 'admin.db'}",
                      "JWT_SECRET_KEY": "test-secret-key-with-at-least-32-characters"})
    with app.app_context():
        db.session.add(User(email="seller@example.com", name="Vendedor", is_admin=False,
                            password=generate_password_hash("password123").decode()))
        db.session.add(Client(name="Privado", business_name="Privado"))
        db.session.commit()
    client = app.test_client()
    login = client.post("/auth/login-persistent", json={"email": "seller@example.com", "password": "password123"})
    token = login.get_json()["access_token"]
    response = client.get("/api/clients", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 503
    assert b"Privado" not in response.data


def test_prospecting_channels_are_separate_and_keep_existing_activity(tmp_path):
    app = create_app({"TESTING": True,
        "SQLALCHEMY_DATABASE_URI": f"sqlite:///{tmp_path / 'admin.db'}",
        "JWT_SECRET_KEY": "test-secret-key-with-at-least-32-characters",
        "CRM_SELLER_DATABASES": {"aureliano@example.com": f"sqlite:///{tmp_path / 'seller.db'}"}})
    with app.app_context():
        db.session.add(User(email="admin@example.com", name="Admin", is_admin=True,
                            password=generate_password_hash("adminpass").decode()))
        db.session.commit()
    created = app.test_cli_runner().invoke(args=["create-seller"], input="aureliano@example.com\nAureliano\npassword123\npassword123\n")
    assert created.exit_code == 0, created.output
    client = app.test_client()
    def login(email, password):
        response = client.post("/auth/login-persistent", json={"email": email, "password": password})
        return {"Authorization": "Bearer " + response.get_json()["access_token"]}
    admin = login("admin@example.com", "adminpass")
    seller = login("aureliano@example.com", "password123")
    space = client.get("/api/workspaces", headers=admin).get_json()["data"][0]["id"]
    selected = {**admin, "X-CRM-Workspace": str(space)}

    initial = client.get("/api/prospecting", headers=seller).get_json()["data"]
    assert initial["seller_workspace"] is True and initial["custom_channels"] == [] and initial["legacy_channels"] == []
    assert client.post("/api/prospecting/channels", headers=admin, json={"name": "Canal"}).status_code == 403
    added = client.post("/api/prospecting/channels", headers=seller, json={"name": "Instagram Aureliano"})
    assert added.status_code == 201
    key = added.get_json()["data"]["key"]
    assert client.post("/api/prospecting/channels", headers=seller, json={"name": "instagram aureliano"}).status_code == 409
    assert client.get("/api/prospecting", headers=selected).get_json()["data"]["custom_channels"] == [{"key": key, "name": "Instagram Aureliano"}]
    assert client.get("/api/prospecting", headers=admin).get_json()["data"]["custom_channels"] == []
    saved = client.put("/api/prospecting/daily", headers=seller, json={"activity_date": "2026-07-01", "channels": [
        {"channel": key, "contacts": 4, "prices_sent": 2, "sales": 1},
        {"channel": "instagram_nicodelfino", "contacts": 3, "prices_sent": 0, "sales": 0}]})
    assert saved.status_code == 200
    result = client.get("/api/prospecting", headers=seller).get_json()["data"]
    assert result["legacy_channels"] == ["instagram_nicodelfino"]
    assert not any(goal["weekday"] == -1 for goal in result["goals"])
    assert any(log["channel"] == key and log["quantity"] == 4 for log in result["logs"])
    assert client.get("/api/prospecting", headers=admin).get_json()["data"]["logs"] == []
    weekly = [{"weekday": day, "channel": key, "target": day} for day in range(7)]
    assert client.put("/api/prospecting/goals", headers=seller, json={"week_start": "2026-06-29", "goals": weekly}).status_code == 200
    assert client.post("/api/prospecting/channels", headers=seller, json={"name": "WhatsApp"}).status_code == 201
    assert client.put("/api/prospecting/channels", headers=seller, json={"key": key, "name": "WhatsApp"}).status_code == 409
    assert client.put("/api/prospecting/channels", headers=admin, json={"key": key, "name": "Otro"}).status_code == 403
    renamed = client.put("/api/prospecting/channels", headers=selected, json={"key": key, "name": "Instagram nuevo"})
    assert renamed.status_code == 200
    new_key = renamed.get_json()["data"]["key"]
    result = client.get("/api/prospecting", headers=seller).get_json()["data"]
    assert any(log["channel"] == new_key and log["quantity"] == 4 for log in result["logs"])
    assert any(outcome["channel"] == new_key and outcome["prices_sent"] == 2 and outcome["sales"] == 1 for outcome in result["outcomes"])
    assert sorted(goal["target"] for goal in result["weekly_goals"] if goal["channel"] == new_key) == list(range(7))
    assert not any(item["channel"] == key for section in ("logs", "outcomes", "weekly_goals") for item in result[section])
    legacy = client.put("/api/prospecting/channels", headers=seller, json={"key": "instagram_nicodelfino", "name": "Instagram anterior"})
    assert legacy.status_code == 200
    result = client.get("/api/prospecting", headers=selected).get_json()["data"]
    assert result["legacy_channels"] == []
    assert any(log["channel"] == legacy.get_json()["data"]["key"] and log["quantity"] == 3 for log in result["logs"])
    assert client.get("/api/prospecting", headers=admin).get_json()["data"]["logs"] == []
