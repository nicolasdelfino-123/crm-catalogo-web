import io
import zipfile
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from flask_bcrypt import generate_password_hash
from openpyxl import Workbook

from app import create_app
from models import SharedContact, User, db


@pytest.fixture()
def shared_app(tmp_path):
    app = create_app({
        "TESTING": True,
        "SQLALCHEMY_DATABASE_URI": f"sqlite:///{tmp_path / 'admin.db'}",
        "JWT_SECRET_KEY": "test-secret-key-with-at-least-32-characters",
        "CRM_SELLER_DATABASES": {"seller@example.com": f"sqlite:///{tmp_path / 'seller.db'}"},
    })
    with app.app_context():
        db.session.add(User(email="admin@example.com", name="Admin", is_admin=True,
                            password=generate_password_hash("adminpass").decode()))
        db.session.commit()
    result = app.test_cli_runner().invoke(args=["create-seller"], input="seller@example.com\nVendedor\npassword123\npassword123\n")
    assert result.exit_code == 0, result.output
    return app


def auth(client, email, password):
    response = client.post("/auth/login-persistent", json={"email": email, "password": password})
    assert response.status_code == 200
    return {"Authorization": "Bearer " + response.get_json()["access_token"]}


def excel(values):
    workbook = Workbook()
    workbook.active.title = "Contactos"
    for value in values:
        workbook.active.append([value])
    output = io.BytesIO()
    workbook.save(output)
    output.seek(0)
    return output


def test_shared_contact_search_is_shared_and_duplicates_are_blocked(shared_app):
    client = shared_app.test_client()
    admin = auth(client, "admin@example.com", "adminpass")
    seller = auth(client, "seller@example.com", "password123")
    assert client.get("/api/shared-contacts/counts").status_code == 401
    assert client.get("/api/shared-contacts/counts", headers=seller).get_json()["data"] == {"today": {"facebook": 0, "instagram": 0}}
    assert client.get("/api/shared-contacts/counts", headers=admin).get_json()["data"]["totals"] == {"facebook": 0, "instagram": 0}
    assert client.get("/api/shared-contacts/search?platform=instagram&q=usuario").status_code == 401
    created = client.post("/api/shared-contacts", headers=seller, json={"platform": "instagram", "name": " @Usuario "})
    assert created.status_code == 201
    found = client.get("/api/shared-contacts/search?platform=instagram&q=USUARIO", headers=admin).get_json()["data"]
    assert found["exact"]["name"] == "Usuario"
    assert client.post("/api/shared-contacts", headers=admin, json={"platform": "instagram", "name": "https://www.instagram.com/usuario/"}).status_code == 409
    assert client.get("/api/shared-contacts/search?platform=instagram&q=usuario2", headers=admin).get_json()["data"]["similar"]
    assert client.get("/api/shared-contacts/search?platform=facebook&q=usuario", headers=admin).get_json()["data"]["exact"] is None
    assert client.post("/api/shared-contacts", headers=seller, json={"platform": "facebook", "name": "a"}).status_code == 422
    assert client.post("/api/shared-contacts", headers=admin, json={"platform": "facebook", "name": "  María   Pérez  "}).status_code == 201
    assert client.get("/api/shared-contacts/search?platform=facebook&q=maria%20perez", headers=seller).get_json()["data"]["exact"]
    admin_counts = client.get("/api/shared-contacts/counts", headers=admin).get_json()["data"]
    assert admin_counts["totals"] == {"facebook": 1, "instagram": 1}
    daily = {person["name"]: person for person in admin_counts["today_by_user"]}
    assert daily["Vendedor"]["instagram"] == 1 and daily["Vendedor"]["facebook"] == 0
    assert daily["Admin"]["facebook"] == 1 and daily["Admin"]["instagram"] == 0
    assert client.get("/api/shared-contacts/counts", headers=seller).get_json()["data"] == {"today": {"facebook": 0, "instagram": 1}}


def test_import_preview_and_import_skip_markers_and_duplicates(shared_app):
    client = shared_app.test_client()
    admin = auth(client, "admin@example.com", "adminpass")
    seller = auth(client, "seller@example.com", "password123")
    values = ["CUENTA", " a ", "relleno", " Ana   Pérez ", "ana perez", "Pedro Gómez", None]
    def form():
        return {"file": (excel(values), "facebook.xlsx"), "platform": "facebook", "exclude": "relleno"}
    preview = client.post("/api/shared-contacts/import/preview", headers=admin, data=form(), content_type="multipart/form-data")
    assert preview.status_code == 200
    report = preview.get_json()["data"]
    assert report["new_count"] == 2 and report["file_duplicates"] == 1
    assert report["skipped"] >= 2
    assert client.get("/api/shared-contacts/search?platform=facebook&q=Ana%20Perez", headers=seller).get_json()["data"]["exact"] is None
    imported = client.post("/api/shared-contacts/import", headers=admin, data=form(), content_type="multipart/form-data")
    assert imported.status_code == 200 and imported.get_json()["data"]["inserted"] == 2
    assert client.get("/api/shared-contacts/search?platform=facebook&q=Ana%20Perez", headers=seller).get_json()["data"]["exact"]
    assert client.get("/api/shared-contacts/counts", headers=admin).get_json()["data"]["totals"]["facebook"] == 2
    assert client.get("/api/shared-contacts/counts", headers=seller).get_json()["data"]["today"]["facebook"] == 0
    assert client.post("/api/shared-contacts/import/preview", headers=seller, data=form(), content_type="multipart/form-data").status_code == 403
    assert client.post("/api/shared-contacts/import", headers=seller, data=form(), content_type="multipart/form-data").status_code == 403
    again = client.post("/api/shared-contacts/import", headers=admin, data=form(), content_type="multipart/form-data")
    assert again.get_json()["data"]["inserted"] == 0 and again.get_json()["data"]["already_registered"] == 2
    assert client.post("/api/shared-contacts/import/preview", headers=admin, data={"file": (excel(["OTRA", "Persona"]), "wrong.xlsx"), "platform": "facebook"}, content_type="multipart/form-data").status_code == 422


def test_seller_reset_preserves_contacts_and_admin_history(shared_app):
    client = shared_app.test_client()
    admin = auth(client, "admin@example.com", "adminpass")
    seller = auth(client, "seller@example.com", "password123")
    assert client.post("/api/shared-contacts", headers=seller, json={"platform": "instagram", "name": "usuario1"}).status_code == 201
    assert client.post("/api/shared-contacts/counts/reset", headers=seller).status_code == 200
    assert client.get("/api/shared-contacts/counts", headers=seller).get_json()["data"]["today"]["instagram"] == 0
    assert client.get("/api/shared-contacts/search?platform=instagram&q=usuario1", headers=admin).get_json()["data"]["exact"]
    today = datetime.now(ZoneInfo("America/Argentina/Cordoba")).date()
    admin_data = client.get(f"/api/shared-contacts/counts?date={today}", headers=admin).get_json()["data"]
    assert admin_data["totals"]["instagram"] == 1
    assert next(p for p in admin_data["today_by_user"] if p["name"] == "Vendedor")["instagram"] == 1
    assert client.post("/api/shared-contacts", headers=seller, json={"platform": "instagram", "name": "usuario2"}).status_code == 201
    assert client.get("/api/shared-contacts/counts", headers=seller).get_json()["data"]["today"]["instagram"] == 1
    assert client.get(f"/api/shared-contacts/counts?date={today}", headers=seller).status_code == 403
    assert client.post("/api/shared-contacts/counts/reset", headers=admin).status_code == 403
    with shared_app.app_context():
        contact = db.session.execute(db.select(SharedContact).where(SharedContact.name == "usuario1")).scalar_one()
        contact.created_at -= timedelta(days=1)
        db.session.commit()
    yesterday = today - timedelta(days=1)
    history = client.get(f"/api/shared-contacts/counts?date={yesterday}", headers=admin).get_json()["data"]
    assert next(p for p in history["today_by_user"] if p["name"] == "Vendedor")["instagram"] == 1


def test_csv_and_bad_files_do_not_change_shared_data(shared_app):
    client = shared_app.test_client()
    admin = auth(client, "admin@example.com", "adminpass")
    upload = {"file": (io.BytesIO("CUENTA\n @nuevo\n a\n @otro\n".encode()), "instagram.csv"), "platform": "instagram"}
    response = client.post("/api/shared-contacts/import", headers=admin, data=upload, content_type="multipart/form-data")
    assert response.status_code == 200 and response.get_json()["data"]["inserted"] == 2
    broken = {"file": (io.BytesIO(b"not an excel file"), "contactos.xlsx"), "platform": "facebook"}
    assert client.post("/api/shared-contacts/import", headers=admin, data=broken, content_type="multipart/form-data").status_code == 422
    assert client.get("/api/shared-contacts/search?platform=facebook&q=nuevo", headers=admin).get_json()["data"]["exact"] is None
    assert client.get("/api/shared-contacts/search?platform=instagram&q=nuevo", headers=admin).get_json()["data"]["exact"] is not None


def test_ods_import_from_admin_is_visible_to_seller(shared_app):
    client = shared_app.test_client()
    admin = auth(client, "admin@example.com", "adminpass")
    seller = auth(client, "seller@example.com", "password123")
    xml = '''<?xml version="1.0" encoding="UTF-8"?>
    <office:document-content xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0"
      xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0"
      xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0">
      <office:body><office:spreadsheet><table:table table:name="Contactos">
        <table:table-row><table:table-cell><text:p>CUENTA</text:p></table:table-cell></table:table-row>
        <table:table-row><table:table-cell><text:p>María Pérez</text:p></table:table-cell></table:table-row>
        <table:table-row><table:table-cell><text:p>a</text:p></table:table-cell></table:table-row>
        <table:table-row table:number-rows-repeated="1048570"><table:table-cell/></table:table-row>
      </table:table></office:spreadsheet></office:body></office:document-content>'''
    def form():
        file = io.BytesIO()
        with zipfile.ZipFile(file, "w") as archive:
            archive.writestr("content.xml", xml)
        file.seek(0)
        return {"file": (file, "contactos.ods"), "platform": "facebook"}
    preview = client.post("/api/shared-contacts/import/preview", headers=admin, data=form(), content_type="multipart/form-data")
    assert preview.status_code == 200 and preview.get_json()["data"]["new_count"] == 1
    imported = client.post("/api/shared-contacts/import", headers=admin, data=form(), content_type="multipart/form-data")
    assert imported.status_code == 200 and imported.get_json()["data"]["inserted"] == 1
    assert client.get("/api/shared-contacts/search?platform=facebook&q=maria%20perez", headers=seller).get_json()["data"]["exact"]


def test_simultaneous_registration_keeps_one_shared_contact(shared_app):
    client = shared_app.test_client()
    admin = auth(client, "admin@example.com", "adminpass")
    seller = auth(client, "seller@example.com", "password123")
    barrier = Barrier(2)

    def register(headers):
        with shared_app.test_client() as request_client:
            barrier.wait(timeout=5)
            return request_client.post("/api/shared-contacts", headers=headers,
                                       json={"platform": "instagram", "name": "MismoUsuario"}).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(register, (admin, seller)))
    assert sorted(results) == [201, 409]


def test_followups_are_scoped_to_selected_workspace(shared_app):
    client = shared_app.test_client()
    admin = auth(client, "admin@example.com", "adminpass")
    seller = auth(client, "seller@example.com", "password123")
    with shared_app.app_context():
        seller_id = User.query.filter_by(email="seller@example.com").one().id
    selected = {**admin, "X-CRM-Workspace": str(seller_id)}
    payload = {"platform": "instagram", "name": "prospecto", "status": "demo", "comment": "Retomar la demo", "followup_date": "2027-01-10"}
    assert client.post("/api/shared-contacts/followups", headers=seller, json=payload).status_code == 201
    assert client.get("/api/shared-contacts/followups", headers=admin).get_json()["data"] == []
    seller_list = client.get("/api/shared-contacts/followups", headers=seller).get_json()["data"]
    assert len(seller_list) == 1 and seller_list[0]["created_by"] == "Vendedor"
    assert seller_list[0]["contact_date"] == datetime.now(ZoneInfo("America/Argentina/Cordoba")).date().isoformat()
    assert client.get("/api/shared-contacts/followups", headers=selected).get_json()["data"] == seller_list
    followup_id = seller_list[0]["id"]
    updated = {**payload, "comment": "Hablar el lunes", "contact_date": "2027-01-02"}
    assert client.put("/api/shared-contacts/activity-calendar/2027-01-02", headers=seller, json={"hidden": True}).status_code == 200
    assert client.put(f"/api/shared-contacts/followups/{followup_id}", headers=admin, json=updated).status_code == 404
    assert client.put(f"/api/shared-contacts/followups/{followup_id}", headers=selected, json=updated).status_code == 200
    assert client.get("/api/shared-contacts/followups", headers=seller).get_json()["data"][0]["comment"] == "Hablar el lunes"
    assert client.get("/api/shared-contacts/followups", headers=seller).get_json()["data"][0]["contact_date"] == "2027-01-02"
    calendar = "/api/shared-contacts/activity-calendar?month=2027-01&mode=contactados"
    assert client.get(calendar, headers=seller).get_json()["data"]["days"] == [{"date": "2027-01-02", "count": 1, "hidden": False}]
    assert client.get(calendar, headers=selected).get_json()["data"]["days"][0]["count"] == 1
    assert client.get(calendar, headers=admin).get_json()["data"]["days"] == []
    next_calendar = "/api/shared-contacts/activity-calendar?month=2027-01&mode=recontactos"
    assert client.get(next_calendar, headers=seller).get_json()["data"]["days"][0]["date"] == "2027-01-10"
    assert client.get("/api/shared-contacts/activity-summary?week=2027-W01&mode=recontactos", headers=seller).get_json()["data"]["total"] == 1
    assert client.put(f"/api/shared-contacts/followups/{followup_id}", headers=seller, json={**updated, "contact_date": "2027-01-10"}).status_code == 200
    assert any(day["date"] == "2027-01-10" for day in client.get(calendar, headers=seller).get_json()["data"]["days"])
    assert client.get("/api/shared-contacts/search?platform=instagram&q=prospecto", headers=admin).get_json()["data"]["exact"]
    assert client.get("/api/shared-contacts/followups", headers={**seller, "X-CRM-Workspace": str(seller_id)}).status_code == 403
    assert client.delete(f"/api/shared-contacts/followups/{followup_id}", headers=admin).status_code == 404
    assert client.delete(f"/api/shared-contacts/followups/{followup_id}", headers=selected).status_code == 200
    assert client.get("/api/shared-contacts/followups", headers=seller).get_json()["data"] == []
    assert client.get("/api/shared-contacts/search?platform=instagram&q=prospecto", headers=admin).get_json()["data"]["exact"]


def test_cors_preflight_succeeds_without_auth_but_requests_remain_protected(shared_app):
    client = shared_app.test_client()
    for path in ("/api/workspaces", "/api/dashboard/summary", "/api/shared-contacts/followups"):
        response = client.options(path, headers={"Origin": "http://localhost:5173", "Access-Control-Request-Method": "GET", "Access-Control-Request-Headers": "authorization,content-type,x-crm-workspace"})
        assert response.status_code == 200
        assert response.headers["Access-Control-Allow-Origin"] == "http://localhost:5173"
        assert client.get(path).status_code == 401


def test_followup_contact_date_migrates_existing_records(shared_app):
    from sqlalchemy import text
    client = shared_app.test_client()
    admin = auth(client, "admin@example.com", "adminpass")
    payload = {"platform": "instagram", "name": "migracion", "status": "demo", "comment": "Nota"}
    assert client.post("/api/shared-contacts/followups", headers=admin, json=payload).status_code == 201
    with shared_app.app_context():
        with db.engine.begin() as connection:
            connection.execute(text("UPDATE lead_followup SET created_at = '2027-01-03 01:00:00'"))
            connection.execute(text("ALTER TABLE lead_followup DROP COLUMN contact_date"))
    restarted = create_app({"TESTING": True, "SQLALCHEMY_DATABASE_URI": shared_app.config["SQLALCHEMY_DATABASE_URI"], "JWT_SECRET_KEY": shared_app.config["JWT_SECRET_KEY"], "CRM_SELLER_DATABASES": shared_app.config["CRM_SELLER_DATABASES"]})
    with restarted.test_client() as next_client:
        next_admin = auth(next_client, "admin@example.com", "adminpass")
        assert next_client.get("/api/shared-contacts/followups", headers=next_admin).get_json()["data"][0]["contact_date"] == "2027-01-02"


def test_admin_contact_counts_support_week_and_month(shared_app):
    client = shared_app.test_client()
    admin = auth(client, "admin@example.com", "adminpass")
    seller = auth(client, "seller@example.com", "password123")
    for name in ("uno", "dos", "tres"):
        assert client.post("/api/shared-contacts", headers=seller, json={"platform": "instagram", "name": name}).status_code == 201
    with shared_app.app_context():
        for name, timestamp in (("uno", datetime(2026, 12, 28, 3)), ("dos", datetime(2027, 1, 3, 2, 59)), ("tres", datetime(2027, 1, 4, 3))):
            SharedContact.query.filter_by(name=name).one().created_at = timestamp
        db.session.commit()
    def seller_count(query):
        data = client.get(f"/api/shared-contacts/counts?{query}", headers=admin).get_json()["data"]
        return next(user["instagram"] for user in data["today_by_user"] if user["name"] == "Vendedor")
    assert seller_count("week=2026-W53") == 2
    assert seller_count("month=2027-01") == 2
    assert seller_count("date=2027-01-02") == 1
    assert client.get("/api/shared-contacts/counts?week=2026-W53", headers=seller).status_code == 403
    assert client.get("/api/shared-contacts/counts?week=2027-W54", headers=admin).status_code == 422
    assert client.get("/api/shared-contacts/counts?month=2027-13", headers=admin).status_code == 422


def test_activity_calendar_shows_only_selected_users_manual_contacts(shared_app):
    client = shared_app.test_client()
    admin = auth(client, "admin@example.com", "adminpass")
    seller = auth(client, "seller@example.com", "password123")
    with shared_app.app_context():
        seller_id = User.query.filter_by(email="seller@example.com").one().id
    selected = {**admin, "X-CRM-Workspace": str(seller_id)}
    for headers, name in ((seller, "vendedor"), (seller, "otro"), (admin, "propio")):
        assert client.post("/api/shared-contacts", headers=headers, json={"platform": "instagram", "name": name}).status_code == 201
    assert client.post("/api/shared-contacts", headers=seller, json={"platform": "facebook", "name": "Contacto Facebook"}).status_code == 201
    with shared_app.app_context():
        SharedContact.query.filter_by(name="vendedor").one().created_at = datetime(2027, 1, 2, 2, 59)
        SharedContact.query.filter_by(name="otro").one().created_at = datetime(2027, 1, 3, 3)
        SharedContact.query.filter_by(name="propio").one().created_at = datetime(2027, 1, 4, 3)
        SharedContact.query.filter_by(name="Contacto Facebook").one().created_at = datetime(2027, 1, 2, 1)
        db.session.commit()
    path = "/api/shared-contacts/activity-calendar?month=2027-01"
    expected = [{"date": "2027-01-01", "count": 2, "hidden": False}, {"date": "2027-01-03", "count": 1, "hidden": False}]
    assert client.get(path, headers=seller).get_json()["data"]["days"] == expected
    assert client.get(path, headers=selected).get_json()["data"]["days"] == expected
    assert client.get(path, headers=admin).get_json()["data"]["days"] == [{"date": "2027-01-04", "count": 1, "hidden": False}]
    assert client.get("/api/shared-contacts/activity-summary?month=2027-01", headers=seller).get_json()["data"]["total"] == 3
    assert client.get("/api/shared-contacts/activity-summary?week=2026-W53", headers=selected).get_json()["data"]["total"] == 3
    assert client.get("/api/shared-contacts/activity-summary?month=2027-01", headers=admin).get_json()["data"]["total"] == 1
    assert client.get("/api/shared-contacts/activity-summary?week=2027-W55&month=2027-01", headers=admin).status_code == 422
    assert client.put("/api/shared-contacts/activity-calendar/2027-01-01", headers=selected, json={"hidden": True}).status_code == 200
    assert client.get(path, headers=seller).get_json()["data"]["days"][0] == {"date": "2027-01-01", "count": 2, "hidden": True}
    assert client.get(path, headers=admin).get_json()["data"]["days"][0]["hidden"] is False
    assert client.put("/api/shared-contacts/activity-calendar/2027-01-01", headers=seller, json={"hidden": False}).status_code == 200
    assert client.get(path, headers=selected).get_json()["data"]["days"][0]["hidden"] is False
    assert client.post("/api/shared-contacts/activity-calendar/2027-01-01/reset", headers=selected).status_code == 200
    assert client.get(path, headers=seller).get_json()["data"]["days"] == [{"date": "2027-01-03", "count": 1, "hidden": False}]
    assert client.get("/api/shared-contacts/activity-summary?month=2027-01", headers=seller).get_json()["data"]["total"] == 1
    assert client.get("/api/shared-contacts/search?platform=instagram&q=vendedor", headers=admin).get_json()["data"]["exact"]
    assert client.get(path, headers=admin).get_json()["data"]["days"][0]["count"] == 1
    assert client.get(path, headers={**seller, "X-CRM-Workspace": str(seller_id)}).status_code == 403
    assert client.get("/api/shared-contacts/activity-calendar?month=2027-13", headers=admin).status_code == 422


def test_admin_can_reset_and_restore_period_without_deleting_contacts(shared_app):
    client = shared_app.test_client()
    admin = auth(client, "admin@example.com", "adminpass")
    seller = auth(client, "seller@example.com", "password123")
    with shared_app.app_context():
        seller_id = User.query.filter_by(email="seller@example.com").one().id
    today = datetime.now(ZoneInfo("America/Argentina/Cordoba")).date().isoformat()
    payload = {"user_id": seller_id, "start": today, "end": today}
    assert client.post("/api/shared-contacts", headers=seller, json={"platform": "instagram", "name": "antes"}).status_code == 201
    assert client.post("/api/shared-contacts/counts/period-reset", headers=seller, json=payload).status_code == 403
    assert client.post("/api/shared-contacts/counts/period-reset", headers=admin, json=payload).status_code == 200
    def seller_total():
        rows = client.get(f"/api/shared-contacts/counts?date={today}", headers=admin).get_json()["data"]["today_by_user"]
        return next(row["instagram"] for row in rows if row["id"] == seller_id)
    assert seller_total() == 0
    assert client.get("/api/shared-contacts/search?platform=instagram&q=antes", headers=admin).get_json()["data"]["exact"]
    assert client.post("/api/shared-contacts", headers=seller, json={"platform": "instagram", "name": "despues"}).status_code == 201
    assert seller_total() == 1
    assert client.delete("/api/shared-contacts/counts/period-reset", headers=seller, json=payload).status_code == 403
    assert client.delete("/api/shared-contacts/counts/period-reset", headers=admin, json=payload).status_code == 200
    assert seller_total() == 2
    assert client.delete("/api/shared-contacts/counts/period-reset", headers=admin, json=payload).status_code == 404
