import calendar
import pytest
from datetime import date, datetime, timedelta
from app import create_app
from models import db, Client, ClientAction, Payment, User, ClientCredential, SellingDay, MonthlySalesActivity


def test_business_master_report_is_read_only_and_excludes_archived(client, app):
    with app.app_context():
        db.session.add_all([
            Client(name="Activo", business_name="Tienda", sale_date=date(2026, 1, 1), signup_date=date(2026, 1, 2), status="active", email="privado@example.com"),
            Client(name="Archivado", business_name="Otro", archived_at=datetime(2026, 1, 3)),
        ])
        db.session.commit()
    response = client.get('/api/exports/business-master-report')
    assert response.status_code == 200
    data = response.get_json()['data']
    assert data['archived_clients'] == 1
    assert [c['name'] for c in data['clients']] == ['Activo']
    assert 'email' not in data['clients'][0]
    assert 'analysis' in data and 'payments' in data and 'expenses' in data
    with app.app_context():
        assert Client.query.count() == 2


def test_sales_report_combines_all_months_and_excludes_archived_clients(client, app):
    with app.app_context():
        db.session.add_all([
            Client(name="Venta", business_name="Negocio", sale_date=date(2026, 8, 9)),
            Client(name="Archivado", business_name="Otro", sale_date=date(2026, 8, 10), archived_at=datetime(2026, 8, 11)),
            SellingDay(selling_date=date(2026, 8, 8)),
            MonthlySalesActivity(month_start=date(2026, 9, 1), messages_sent=25),
        ])
        db.session.commit()
    report = client.get("/api/dashboard/sales-report").get_json()["data"]
    assert report == [
        {"month": "2026-09", "selling_days": [], "sales": [], "messages_sent": 25},
        {"month": "2026-08", "selling_days": ["2026-08-08"], "sales": [{"date": "2026-08-09", "name": "Venta", "business_name": "Negocio"}], "messages_sent": 0},
    ]


def test_selling_days_are_persistent_editable_and_filtered_by_month(client, app):
    assert client.get("/api/dashboard/selling-days?month=2026-08").get_json()["data"] == []

    marked = client.put(
        "/api/dashboard/selling-days/2026-08-09", json={"sold": True},
    )
    assert marked.status_code == 200
    # Repetir la misma operación es idempotente y no duplica el día.
    assert client.put(
        "/api/dashboard/selling-days/2026-08-09", json={"sold": True},
    ).status_code == 200
    august = client.get("/api/dashboard/selling-days?month=2026-08").get_json()["data"]
    assert august == [{"date": "2026-08-09"}]
    assert client.get("/api/dashboard/selling-days?month=2026-09").get_json()["data"] == []
    with app.app_context():
        assert SellingDay.query.count() == 1

    unmarked = client.put(
        "/api/dashboard/selling-days/2026-08-09", json={"sold": False},
    )
    assert unmarked.status_code == 200
    assert client.get("/api/dashboard/selling-days?month=2026-08").get_json()["data"] == []


def test_selling_days_validate_month_date_and_boolean(client):
    assert client.get("/api/dashboard/selling-days?month=agosto").status_code == 422
    assert client.put("/api/dashboard/selling-days/hoy", json={"sold": True}).status_code == 422
    assert client.put(
        "/api/dashboard/selling-days/2026-08-09", json={"sold": "yes"},
    ).status_code == 422


def test_monthly_messages_are_persistent_and_editable(client, app):
    empty = client.get(
        "/api/dashboard/monthly-sales-activity?month=2026-08",
    ).get_json()["data"]
    assert empty == {"month": "2026-08", "messages_sent": 0, "exists": False}

    created = client.put(
        "/api/dashboard/monthly-sales-activity/2026-08",
        json={"messages_sent": 125},
    ).get_json()["data"]
    assert created == {"month": "2026-08", "messages_sent": 125, "exists": True}
    edited = client.put(
        "/api/dashboard/monthly-sales-activity/2026-08",
        json={"messages_sent": 180},
    ).get_json()["data"]
    assert edited["messages_sent"] == 180
    assert client.get(
        "/api/dashboard/monthly-sales-activity?month=2026-09",
    ).get_json()["data"]["messages_sent"] == 0
    with app.app_context():
        assert MonthlySalesActivity.query.count() == 1


def test_monthly_messages_reject_invalid_values(client):
    for value in (-1, 1.5, "10", True):
        response = client.put(
            "/api/dashboard/monthly-sales-activity/2026-08",
            json={"messages_sent": value},
        )
        assert response.status_code == 422
    assert client.put(
        "/api/dashboard/monthly-sales-activity/agosto",
        json={"messages_sent": 10},
    ).status_code == 422


def test_cancelled_client_pending_items_are_hidden_from_dashboard_and_calendar(client, app):
    yesterday = date.today() - timedelta(days=1)
    with app.app_context():
        customer = Client(
            name="Cancelado con pendientes", business_name="Cancelado SA",
            signup_date=date.today() - timedelta(days=60), next_renewal_date=yesterday,
            country="Argentina", currency="ARS", payment_amount=27000, status="cancelled",
        )
        db.session.add(customer)
        db.session.flush()
        payment = Payment(
            client=customer, amount=27000, currency="ARS", payment_type="monthly",
            due_date=yesterday, status="overdue",
        )
        action = ClientAction(
            client=customer, title="Acción vencida cancelada", due_date=yesterday,
            status="pending", priority="urgent",
        )
        db.session.add_all([payment, action])
        db.session.commit()

    summary = client.get("/api/dashboard/summary").get_json()["data"]
    assert not any(item.get("client_name") == "Cancelado con pendientes" for item in summary["details"]["pending_payments"])
    assert not any(item.get("client_name") == "Cancelado con pendientes" for item in summary["details"]["overdue_actions"])
    overdue = client.get("/api/actions?view=calendar&scope=overdue&status=pending&month=" + date.today().strftime("%Y-%m")).get_json()["data"]
    assert not any(item.get("client_name") == "Cancelado con pendientes" for item in overdue)


def test_calendar_collection_mode_includes_paid_and_pending_monthlies(client, app):
    month_start = date.today().replace(day=1)
    paid_due = month_start
    pending_due = month_start + timedelta(days=min(10, calendar.monthrange(month_start.year, month_start.month)[1] - 1))
    with app.app_context():
        paid_client = Client(name="Cobro pagado", business_name="Pagado SA", signup_date=month_start - timedelta(days=60), country="Argentina", currency="ARS", status="active")
        pending_client = Client(name="Cobro pendiente", business_name="Pendiente SA", signup_date=month_start - timedelta(days=60), country="Argentina", currency="ARS", status="active")
        db.session.add_all([paid_client, pending_client])
        db.session.flush()
        db.session.add_all([
            Payment(client=paid_client, amount=12000, currency="ARS", payment_type="monthly", due_date=paid_due, paid_at=datetime.now(), status="paid"),
            Payment(client=pending_client, amount=18000, currency="ARS", payment_type="monthly", due_date=pending_due, status="pending"),
        ])
        db.session.commit()
    month = month_start.strftime("%Y-%m")
    items = client.get(f"/api/actions?view=calendar&scope=all&month={month}&status=pending&collections=all").get_json()["data"]
    statuses = {item["client_name"]: item["status"] for item in items if item.get("action_type") == "collection_payment"}
    assert statuses["Cobro pagado"] == "paid"
    assert statuses["Cobro pendiente"] == ("overdue" if pending_due < date.today() else "pending")
    collection_ids = [item["id"] for item in items if item.get("action_type") in ("collection_payment", "collection_projection")]
    assert len(collection_ids) == len(set(collection_ids))
from routes import advance_service_stage, sync_overdue_monthly_payments, sync_service_stages


def test_monthly_payment_is_created_as_pending_on_its_due_date(app):
    today = date.today()
    with app.app_context():
        customer = Client(
            name="Cobro de hoy", business_name="Hoy SA", signup_date=today - timedelta(days=31),
            country="Argentina", currency="ARS", payment_amount=25000, status="active",
        )
        db.session.add(customer)
        db.session.flush()
        # Fuerza un alta cuyo primer aniversario mensual sea exactamente hoy.
        customer.signup_date = date(today.year - (1 if today.month == 1 else 0), 12 if today.month == 1 else today.month - 1, min(today.day, 28))
        expected_due_date = date(today.year, today.month, min(customer.signup_date.day, 28))
        sync_overdue_monthly_payments([customer], expected_due_date)
        payment = Payment.query.filter_by(client_id=customer.id, due_date=expected_due_date).one()
        assert payment.status == "pending"


def test_current_month_payment_is_created_before_its_due_date(app):
    reference_date = date(2026, 8, 1)
    with app.app_context():
        customer = Client(
            name="Pago anticipado", business_name="Anticipado SA",
            signup_date=date(2026, 7, 20), country="Argentina", currency="ARS",
            payment_amount=32000, status="active",
        )
        db.session.add(customer)
        db.session.flush()
        sync_overdue_monthly_payments([customer], reference_date)
        payment = Payment.query.filter_by(
            client_id=customer.id, due_date=date(2026, 8, 20),
        ).one()
        assert payment.status == "pending"
        assert payment.amount == 32000


def test_monthly_generation_respects_configured_renewal_day(app):
    with app.app_context():
        customer = Client(
            name="Vence el treinta", business_name="Día configurado SA",
            signup_date=date(2026, 6, 12), next_renewal_date=date(2026, 7, 30),
            country="Argentina", currency="ARS", payment_amount=44000, status="active",
        )
        db.session.add(customer)
        db.session.flush()
        sync_overdue_monthly_payments([customer], date(2026, 8, 1))
        august_payment = Payment.query.filter_by(
            client_id=customer.id, due_date=date(2026, 8, 30),
        ).one()
        assert august_payment.status == "pending"


def test_initial_payment_misassigned_to_first_renewal_is_repaired(app):
    signup = date(2026, 7, 30)
    renewal = date(2026, 8, 30)
    with app.app_context():
        customer = Client(
            name="Primer mes", business_name="Primer mes SA", signup_date=signup,
            next_renewal_date=renewal, country="Argentina", currency="ARS",
            payment_amount=30000, status="active",
        )
        db.session.add(customer)
        db.session.flush()
        first_payment = Payment(
            client=customer, amount=10000, currency="ARS", payment_type="monthly",
            due_date=renewal, paid_at=datetime(2026, 7, 30, 12, 0), status="paid",
            notes="Primer mes",
        )
        db.session.add(first_payment)
        db.session.flush()
        sync_overdue_monthly_payments([customer], date(2026, 8, 4))
        assert first_payment.due_date == signup
        august_payment = Payment.query.filter_by(client_id=customer.id, due_date=renewal).one()
        assert august_payment.status == "pending"
        assert august_payment.amount == 30000


def test_creating_client_materializes_current_month_payment_immediately(client):
    today = date.today()
    previous_year = today.year - 1 if today.month == 1 else today.year
    previous_month_number = 12 if today.month == 1 else today.month - 1
    previous_day = min(30, calendar.monthrange(previous_year, previous_month_number)[1])
    previous_month = date(previous_year, previous_month_number, previous_day)
    expected_day = min(previous_day, calendar.monthrange(today.year, today.month)[1])
    expected_due_date = date(today.year, today.month, expected_day)
    response = client.post("/api/clients", json={
        "name": "Alta con mensualidad", "business_name": "Mensualidad inmediata SA",
        "sale_date": previous_month.isoformat(), "signup_date": previous_month.isoformat(),
        "next_renewal_date": expected_due_date.isoformat(), "status": "active",
        "country": "Argentina", "currency": "ARS", "payment_amount": 51000,
    })
    assert response.status_code == 201
    payments = response.get_json()["data"]["payments"]
    assert any(
        payment["due_date"] == expected_due_date.isoformat() and payment["status"] == "pending"
        for payment in payments
    )


def test_calendar_can_mark_projected_monthly_payment_as_paid(client, app):
    today = date.today()
    with app.app_context():
        customer = Client(
            name="Pago calendario", business_name="Calendario SA", signup_date=today,
            country="Argentina", currency="ARS", payment_amount=18000, status="active",
        )
        db.session.add(customer)
        db.session.commit()
        customer_id = customer.id
    response = client.post(f"/api/clients/{customer_id}/monthly-payments/{today.isoformat()}/pay")
    assert response.status_code == 200
    data = response.get_json()["data"]
    assert data["status"] == "paid"
    assert data["due_date"] == today.isoformat()
    detail = client.get(f"/api/clients/{customer_id}").get_json()["data"]
    assert any(payment["status"] == "paid" and payment["due_date"] == today.isoformat() for payment in detail["payments"])

@pytest.fixture()
def app():
    app = create_app({"TESTING": True, "AUTH_DISABLED": True, "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:", "JWT_SECRET_KEY": "test-secret-key-with-at-least-32-chars"})
    with app.app_context(): db.create_all()
    return app


@pytest.fixture()
def client(app):
    return app.test_client()

def test_health(client): assert client.get("/api/health").status_code == 200


def test_pending_notes_priority_order_and_validation(client):
    low = client.post("/api/pending-notes", json={"text": "Baja", "priority": "low"}).get_json()["data"]
    medium = client.post("/api/pending-notes", json={"text": "Media"}).get_json()["data"]
    urgent = client.post("/api/pending-notes", json={"text": "Urgente", "priority": "urgent"}).get_json()["data"]
    assert medium["priority"] == "medium"
    assert [note["id"] for note in client.get("/api/pending-notes").get_json()["data"]] == [urgent["id"], medium["id"], low["id"]]
    assert client.patch(f'/api/pending-notes/{low["id"]}', json={"priority": "invalid"}).status_code == 422
    client.patch(f'/api/pending-notes/{urgent["id"]}', json={"completed": True})
    assert [note["id"] for note in client.get("/api/pending-notes").get_json()["data"]] == [medium["id"], low["id"], urgent["id"]]


def test_pending_notes_client_assignment(client, app):
    with app.app_context():
        customers = [Client(name=name, business_name=name, status=status) for name, status in [("Activo", "active"), ("Cancelado", "cancelled"), ("Archivado", "active")]]
        customers[2].archived_at = datetime.utcnow()
        db.session.add_all(customers)
        db.session.commit()
        active_id, cancelled_id, archived_id = [customer.id for customer in customers]
    options = client.get("/api/pending-notes/clients").get_json()["data"]
    assert {row["id"] for row in options} == {active_id, cancelled_id}
    assert next(row for row in options if row["id"] == active_id)["service_stage"] == client.get(f"/api/clients/{active_id}").get_json()["data"]["service_stage"]
    created = client.post("/api/pending-notes", json={"text": "Urgente con cliente", "priority": "urgent", "client_id": active_id})
    assert created.status_code == 201
    assert created.get_json()["data"]["priority"] == "urgent"
    assert created.get_json()["data"]["client_id"] == active_id
    assert client.post("/api/pending-notes", json={"text": "No válido", "priority": "urgent", "client_id": archived_id}).status_code == 422
    note = client.post("/api/pending-notes", json={"text": "Llamar"}).get_json()["data"]
    path = f'/api/pending-notes/{note["id"]}'
    saved = client.patch(path, json={"client_id": cancelled_id}).get_json()["data"]
    assert saved["client_name"] == "Cancelado"
    assert next(item for item in client.get("/api/pending-notes").get_json()["data"] if item["id"] == note["id"])["client_id"] == cancelled_id
    assert client.patch(path, json={"client_id": archived_id}).status_code == 422
    assert client.patch(path, json={"client_id": None}).get_json()["data"]["client_id"] is None


def test_pending_notes_lifecycle_and_order(client):
    first = client.post("/api/pending-notes", json={"text": "  Hablar con Luisa  ", "color": "yellow"})
    assert first.status_code == 201
    note = first.get_json()["data"]
    assert note["text"] == "Hablar con Luisa"
    second = client.post("/api/pending-notes", json={"text": "Renovar dominio"}).get_json()["data"]
    path = f'/api/pending-notes/{note["id"]}'
    assert client.patch(path, json={"completed": True}).status_code == 200
    notes = client.get("/api/pending-notes").get_json()["data"]
    assert [row["id"] for row in notes] == [second["id"], note["id"]]
    edited = client.patch(path, json={"text": "Llamar mañana", "color": "pink", "completed": False}).get_json()["data"]
    assert edited["text"] == "Llamar mañana" and edited["color"] == "pink"
    assert client.get("/api/pending-notes").get_json()["data"][0] == edited
    assert client.delete(path).status_code == 200
    assert client.patch(path, json={"completed": True}).status_code == 404
    assert len(client.get("/api/pending-notes").get_json()["data"]) == 1


@pytest.mark.parametrize("payload", [None, [], {"text": " "}, {"text": 123}, {"text": "a" * 10001},
    {"text": "Nota", "color": "red"}, {"text": "Nota", "color": []}, {"text": "Nota", "completed": "true"}])
def test_pending_notes_validate_input(client, payload):
    assert client.post("/api/pending-notes", json=payload).status_code == 422
    assert client.get("/api/pending-notes").get_json()["data"] == []


def test_pending_notes_invalid_edit_does_not_change_text(client):
    note = client.post("/api/pending-notes", json={"text": "Original"}).get_json()["data"]
    assert client.patch(f'/api/pending-notes/{note["id"]}', json={"text": "Cambio", "completed": 1}).status_code == 422
    assert client.get("/api/pending-notes").get_json()["data"][0]["text"] == "Original"


def test_pending_notes_manual_order_is_persistent_and_preserves_groups(client):
    notes = [client.post("/api/pending-notes", json={"text": text}).get_json()["data"] for text in ("Uno", "Dos", "Tres")]
    ids = [note["id"] for note in notes]
    response = client.put("/api/pending-notes/order", json={"completed": False, "ids": ids[::-1]})
    assert response.status_code == 200
    assert [note["id"] for note in client.get("/api/pending-notes").get_json()["data"]] == ids[::-1]
    new = client.post("/api/pending-notes", json={"text": "Cuatro"}).get_json()["data"]
    assert client.get("/api/pending-notes").get_json()["data"][-1]["id"] == new["id"]
    for note_id in ids[:2]:
        client.patch(f"/api/pending-notes/{note_id}", json={"completed": True})
    assert client.put("/api/pending-notes/order", json={"completed": True, "ids": ids[:2]}).status_code == 200
    saved = client.get("/api/pending-notes").get_json()["data"]
    assert [note["id"] for note in saved] == [ids[2], new["id"], *ids[:2]]
    assert [note["completed"] for note in saved] == [False, False, True, True]


@pytest.mark.parametrize("payload, status", [
    ({"completed": False, "ids": []}, 409),
    ({"completed": False, "ids": [999]}, 409),
    ({"completed": False, "ids": [1, 1]}, 422),
    ({"completed": False, "ids": [True]}, 422),
    ({"completed": False, "ids": "1"}, 422),
    ({"completed": "false", "ids": [1]}, 422),
])
def test_pending_notes_invalid_order_is_atomic(client, payload, status):
    client.post("/api/pending-notes", json={"text": "Original"})
    before = client.get("/api/pending-notes").get_json()["data"]
    assert client.put("/api/pending-notes/order", json=payload).status_code == status
    assert client.get("/api/pending-notes").get_json()["data"] == before


def test_cancelled_clients_are_excluded_from_weekly_renewals(client, app):
    monday = date.today() - timedelta(days=date.today().weekday())
    renewal_date = monday + timedelta(days=2)
    with app.app_context():
        db.session.add_all([
            Client(
                name="Cliente activo", business_name="Activo",
                signup_date=monday, next_renewal_date=renewal_date,
                country="Argentina", currency="ARS", status="active",
            ),
            Client(
                name="Cliente cancelado", business_name="Cancelado",
                signup_date=monday, next_renewal_date=renewal_date,
                country="Argentina", currency="ARS", status="cancelled",
            ),
        ])
        db.session.commit()

    summary = client.get("/api/dashboard/summary").get_json()["data"]
    assert summary["renewals_week"] == 1
    assert [item["name"] for item in summary["details"]["renewals_week"]] == ["Cliente activo"]

    weekly = client.get(f"/api/dashboard/renewals?start={monday.isoformat()}").get_json()["data"]
    assert [item["name"] for item in weekly] == ["Cliente activo"]


def test_dashboard_includes_traffic_light_counts_and_clients(client, app):
    with app.app_context():
        db.session.add_all([
            Client(name="Rojo", business_name="Uno", website_url="https://uno.example.com", country="Argentina", currency="ARS", traffic_light="red"),
            Client(name="Amarillo", business_name="Dos", country="Argentina", currency="ARS", traffic_light="yellow"),
            Client(name="Verde", business_name="Tres", country="Argentina", currency="ARS", traffic_light="green"),
            Client(name="Cancelado", business_name="Cuatro", country="Argentina", currency="ARS", status="cancelled", traffic_light="red"),
        ])
        db.session.commit()
    summary = client.get("/api/dashboard/summary").get_json()["data"]
    assert summary["traffic_lights"] == {"red": 1, "yellow": 1, "green": 1, "lilac": 0, "purple": 0}
    assert {item["traffic_light"] for item in summary["details"]["traffic_lights"]} == {"red", "yellow", "green"}
    assert {item["name"] for item in summary["details"]["traffic_lights"]} == {"Rojo", "Amarillo", "Verde"}
    assert next(item for item in summary["details"]["traffic_lights"] if item["name"] == "Rojo")["website_url"] == "https://uno.example.com"
    assert "payment_amount" in summary["details"]["traffic_lights"][0]
    assert "currency" in summary["details"]["traffic_lights"][0]


def test_traffic_light_patch_does_not_require_missing_legacy_sale_date(client, app):
    with app.app_context():
        legacy_client = Client(
            name="Cliente anterior", business_name="Legado", country="Argentina",
            currency="ARS", traffic_light="red", sale_date=None,
        )
        db.session.add(legacy_client)
        db.session.commit()
        client_id = legacy_client.id
    response = client.patch(f"/api/clients/{client_id}", json={"traffic_light": "green"})
    assert response.status_code == 200
    assert response.get_json()["data"]["traffic_light"] == "green"


def test_message_logs_can_be_created_listed_and_deleted(client):
    created = client.post("/api/messages", json={
        "sent_date": "2026-07-21", "channel": "business_whatsapp",
        "quantity": 14, "notes": "Primera tanda",
    })
    assert created.status_code == 201
    message_id = created.get_json()["data"]["id"]
    listed = client.get("/api/messages").get_json()["data"]
    assert listed[0]["quantity"] == 14
    assert listed[0]["channel"] == "business_whatsapp"
    assert client.delete(f"/api/messages/{message_id}").status_code == 200
    assert client.get("/api/messages").get_json()["data"] == []


def test_monthly_message_total_uses_selected_month(client):
    created = client.post("/api/messages", json={
        "entry_type": "monthly", "month": "2026-04",
        "channel": "business_instagram", "quantity": 320,
    })
    assert created.status_code == 201
    data = created.get_json()["data"]
    assert data["sent_date"] == "2026-04-01"
    assert data["entry_type"] == "monthly"
    updated = client.patch(f'/api/messages/{data["id"]}', json={
        "entry_type": "monthly", "month": "2026-05",
        "channel": "business_whatsapp", "quantity": 450,
    })
    assert updated.status_code == 200
    assert updated.get_json()["data"]["sent_date"] == "2026-05-01"
    assert updated.get_json()["data"]["quantity"] == 450


def test_work_logs_accumulate_multiple_entries_on_the_same_day(client):
    first = client.post("/api/work-logs", json={
        "work_date": "2026-07-21", "hours": 4, "notes": "Diseño",
    })
    second = client.post("/api/work-logs", json={
        "work_date": "2026-07-21", "hours": 2, "notes": "Desarrollo",
    })
    assert first.status_code == 201
    assert second.status_code == 201
    listed = client.get("/api/work-logs").get_json()["data"]
    assert sum(item["hours"] for item in listed if item["work_date"] == "2026-07-21") == 6
    assert client.delete(f'/api/work-logs/{first.get_json()["data"]["id"]}').status_code == 200
    remaining = client.get("/api/work-logs").get_json()["data"]
    assert sum(item["hours"] for item in remaining) == 2


def test_work_logs_reject_invalid_hours(client):
    assert client.post("/api/work-logs", json={
        "work_date": "2026-07-21", "hours": 0,
    }).status_code == 422
    assert client.post("/api/work-logs", json={
        "work_date": "2026-07-21", "hours": 25,
    }).status_code == 422


def test_work_logs_can_be_edited(client):
    created = client.post("/api/work-logs", json={
        "work_date": "2026-07-21", "hours": 2, "notes": "Diseño",
    }).get_json()["data"]
    updated = client.patch(f'/api/work-logs/{created["id"]}', json={
        "work_date": "2026-07-22", "hours": 3.5, "notes": "Desarrollo",
    })
    assert updated.status_code == 200
    assert updated.get_json()["data"] == {
        **created, "work_date": "2026-07-22", "hours": 3.5, "notes": "Desarrollo",
    }
    assert client.patch(f'/api/work-logs/{created["id"]}', json={
        "work_date": "2026-07-22", "hours": 0,
    }).status_code == 422


def test_prospecting_stores_weekly_goals_and_accumulates_actual_messages(client):
    saved = client.put("/api/prospecting/goals", json={"goals": [
        {"weekday": 0, "channel": "facebook_marketplace", "target": 20},
        {"weekday": 0, "channel": "business_instagram", "target": 10},
    ]})
    assert saved.status_code == 200
    first = client.post("/api/prospecting/logs", json={
        "activity_date": "2026-07-20", "channel": "facebook_marketplace", "quantity": 12,
    })
    second = client.post("/api/prospecting/logs", json={
        "activity_date": "2026-07-20", "channel": "facebook_marketplace", "quantity": 9,
    })
    assert first.status_code == 201
    assert second.status_code == 201
    data = client.get("/api/prospecting").get_json()["data"]
    assert sum(goal["target"] for goal in data["goals"]) == 30
    assert sum(log["quantity"] for log in data["logs"]) == 21
    updated = client.patch(f'/api/prospecting/logs/{second.get_json()["data"]["id"]}', json={
        "activity_date": "2026-07-21",
        "channel": "business_instagram",
        "quantity": 15,
        "notes": "Carga corregida",
    })
    assert updated.status_code == 200
    updated_data = updated.get_json()["data"]
    assert updated_data["activity_date"] == "2026-07-21"
    assert updated_data["channel"] == "business_instagram"
    assert updated_data["quantity"] == 15
    assert updated_data["notes"] == "Carga corregida"
    assert client.delete(f'/api/prospecting/logs/{first.get_json()["data"]["id"]}').status_code == 200


def test_prospecting_rejects_unknown_channels(client):
    assert client.post("/api/prospecting/logs", json={
        "activity_date": "2026-07-20", "channel": "unknown", "quantity": 10,
    }).status_code == 422


def test_prospecting_rejects_invalid_log_edits(client):
    created = client.post("/api/prospecting/logs", json={
        "activity_date": "2026-07-20", "channel": "facebook_marketplace", "quantity": 10,
    }).get_json()["data"]
    assert client.patch(f'/api/prospecting/logs/{created["id"]}', json={"quantity": 0}).status_code == 422
    assert client.patch(f'/api/prospecting/logs/{created["id"]}', json={"channel": "unknown"}).status_code == 422


def test_prospecting_stores_demos_and_sales_by_day_and_channel(client):
    saved = client.put("/api/prospecting/outcomes", json={
        "activity_date": "2026-07-20", "channel": "business_instagram",
        "demos": 4, "sales": 2,
    })
    assert saved.status_code == 200
    assert saved.get_json()["data"]["demos"] == 4
    updated = client.put("/api/prospecting/outcomes", json={
        "activity_date": "2026-07-20", "channel": "business_instagram",
        "demos": 5, "sales": 3,
    })
    assert updated.status_code == 200
    outcomes = client.get("/api/prospecting").get_json()["data"]["outcomes"]
    assert len(outcomes) == 1
    assert outcomes[0]["sales"] == 3
    assert client.put("/api/prospecting/outcomes", json={
        "activity_date": "2026-07-20", "channel": "business_instagram",
        "demos": 2, "sales": 3,
    }).status_code == 422


def test_expenses_balance_is_independent_from_client_payments(client):
    today = date.today()
    month = today.strftime("%Y-%m")
    created_client = client.post("/api/clients", json={
        "name": "Cliente balance", "business_name": "Balance SA",
        "signup_date": today.isoformat(), "country": "Argentina", "currency": "ARS",
    }).get_json()["data"]
    client.post(f'/api/clients/{created_client["id"]}/payments', json={
        "amount": 100000, "currency": "ARS", "status": "paid", "payment_type": "extra_work",
    })
    client.post(f'/api/clients/{created_client["id"]}/payments', json={
        "amount": 500, "currency": "USD", "status": "paid", "payment_type": "extra_work",
    })
    expense = client.post("/api/expenses", json={
        "expense_date": today.isoformat(), "category": "server",
        "description": "Servidor", "amount": 25000,
    })
    assert expense.status_code == 201
    expense_id = expense.get_json()["data"]["id"]
    client.post("/api/expenses", json={
        "expense_date": today.isoformat(), "category": "server_income",
        "description": "Aporte cliente VPS", "amount": 7000,
    })
    client.post("/api/expenses", json={
        "expense_date": today.isoformat(), "category": "extra",
        "description": "Dominio", "amount": 3000,
    })
    client.post("/api/expenses", json={
        "expense_date": "2020-01-10", "category": "server",
        "description": "Servidor anterior", "amount": 10000,
    })

    result = client.get(f"/api/expenses?month={month}").get_json()["data"]
    assert result["summary"] == {
        "server_income_ars": 7000.0,
        "server_expenses_ars": 25000.0, "net_server_cost_ars": 18000.0,
        "extra_expenses_ars": 3000.0, "expenses_ars": 28000.0,
        "balance_ars": -21000.0,
    }
    accumulated = client.get("/api/expenses?scope=all").get_json()["data"]
    assert accumulated["summary"]["server_expenses_ars"] == 35000.0
    assert accumulated["summary"]["net_server_cost_ars"] == 28000.0
    updated = client.patch(f"/api/expenses/{expense_id}", json={"amount": 30000})
    assert updated.status_code == 200
    assert updated.get_json()["data"]["amount"] == 30000.0
    assert client.delete(f"/api/expenses/{expense_id}").status_code == 200


def test_vps_assignments_support_clients_and_custom_apps(client):
    customer = client.post("/api/clients", json={
        "name": "Cliente VPS", "business_name": "Tienda VPS",
        "signup_date": "2026-07-01", "country": "Argentina", "currency": "ARS",
    }).get_json()["data"]
    assigned = client.post("/api/vps", json={"vps_name": "vape", "client_id": customer["id"]})
    assert assigned.status_code == 201
    assignment_id = assigned.get_json()["data"]["id"]
    assert client.get(f'/api/clients/{customer["id"]}').get_json()["data"]["vps_name"] == "vape"
    custom = client.post("/api/vps", json={
        "vps_name": "shatha", "custom_name": "Aplicación interna",
    })
    assert custom.status_code == 201

    duplicate = client.post("/api/vps", json={"vps_name": "shatha", "client_id": customer["id"]})
    assert duplicate.status_code == 422
    moved = client.patch(f"/api/vps/{assignment_id}", json={"vps_name": "shatha"})
    assert moved.status_code == 200
    assert client.get(f'/api/clients/{customer["id"]}').get_json()["data"]["vps_name"] == "shatha"
    listed = client.get("/api/vps").get_json()["data"]
    assert listed["counts"] == {"vape": 0, "shatha": 2}
    assert {item["name"] for item in listed["items"]} == {"Cliente VPS", "Aplicación interna"}
    assert client.delete(f"/api/vps/{assignment_id}").status_code == 200
    assert client.get(f'/api/clients/{customer["id"]}').get_json()["data"]["vps_name"] is None


def test_cancelled_clients_cannot_remain_or_be_assigned_to_vps(client):
    active = client.post("/api/clients", json={
        "name": "Cliente VPS activo", "business_name": "VPS activo",
        "sale_date": "2026-07-01", "signup_date": "2026-07-01",
        "country": "Argentina", "currency": "ARS",
    }).get_json()["data"]
    cancelled = client.post("/api/clients", json={
        "name": "Cliente VPS cancelado", "business_name": "VPS cancelado",
        "sale_date": "2026-07-01", "signup_date": "2026-07-01",
        "country": "Argentina", "currency": "ARS", "status": "cancelled",
    }).get_json()["data"]

    assert client.post("/api/vps", json={
        "vps_name": "vape", "client_id": cancelled["id"],
    }).status_code == 422
    assert client.post("/api/vps", json={
        "vps_name": "vape", "client_id": active["id"],
    }).status_code == 201

    updated = client.patch(f'/api/clients/{active["id"]}', json={"status": "cancelled"})
    assert updated.status_code == 200
    assert updated.get_json()["data"]["vps_name"] is None
    assert client.get("/api/vps").get_json()["data"]["items"] == []


def test_login_and_protected_api():
    secured_app = create_app({
        "TESTING": True,
        "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:",
        "JWT_SECRET_KEY": "test-secret-key-with-at-least-32-chars",
    })
    with secured_app.app_context():
        db.create_all()
        from flask_bcrypt import generate_password_hash
        db.session.add(User(
            email="admin@example.com", password=generate_password_hash("secreto").decode(),
            name="Admin", role="admin", is_admin=True,
        ))
        db.session.commit()

    secured_client = secured_app.test_client()
    assert secured_client.get("/api/clients").status_code == 401
    login = secured_client.post("/auth/login-persistent", json={
        "email": "ADMIN@example.com", "password": "secreto",
    })
    assert login.status_code == 200
    token = login.get_json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    assert secured_client.get("/user/me", headers=headers).get_json()["is_admin"] is True
    assert secured_client.get("/api/clients", headers=headers).status_code == 200


def test_login_rejects_invalid_password():
    secured_app = create_app({
        "TESTING": True,
        "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:",
        "JWT_SECRET_KEY": "test-secret-key-with-at-least-32-chars",
    })
    with secured_app.app_context():
        db.create_all()
        from werkzeug.security import generate_password_hash
        db.session.add(User(email="admin@example.com", password=generate_password_hash("correcta"), name="Admin", role="admin", is_admin=True))
        db.session.commit()
    response = secured_app.test_client().post("/auth/login-persistent", json={"email": "admin@example.com", "password": "incorrecta"})
    assert response.status_code == 401


def test_create_admin_command(app):
    result = app.test_cli_runner().invoke(args=["create-admin"], input="nuevo@example.com\nNuevo Admin\nsegura123\nsegura123\n")
    assert result.exit_code == 0
    with app.app_context():
        user = User.query.filter_by(email="nuevo@example.com").one()
        assert user.is_admin is True

def test_create_and_list_client(client):
    payload = {"name": "Cliente Prueba", "business_name": "Marca Prueba", "signup_date": "2026-07-01", "country": "Argentina", "currency": "ARS", "payment_amount": 30000}
    created = client.post("/api/clients", json=payload)
    assert created.status_code == 201
    assert created.get_json()["data"]["next_renewal_date"] == "2026-08-01"
    response = client.get("/api/clients?search=Marca").get_json()
    assert response["data"]["pagination"]["total"] == 1

    payment = client.post(f'/api/clients/{created.get_json()["data"]["id"]}/payments', json={"amount": 30000, "currency": "ARS"})
    assert payment.status_code == 201
    assert payment.get_json()["data"]["due_date"] == "2026-08-01"


def test_client_search_includes_phone_and_city(client, app):
    with app.app_context():
        db.session.add_all([
            Client(
                name="Cliente teléfono", business_name="Marca Uno",
                phone="+54 351 555-0198", city="Córdoba",
                country="Argentina", currency="ARS",
            ),
            Client(
                name="Cliente ciudad", business_name="Marca Dos",
                phone="+54 11 4444-0200", city="Rosario",
                country="Argentina", currency="ARS",
            ),
        ])
        db.session.commit()

    by_phone = client.get("/api/clients?search=555-0198").get_json()["data"]
    assert [item["name"] for item in by_phone["items"]] == ["Cliente teléfono"]

    by_city_without_accent = client.get("/api/clients?search=Cordoba").get_json()["data"]
    assert [item["name"] for item in by_city_without_accent["items"]] == ["Cliente teléfono"]

    by_city = client.get("/api/clients?search=Rosário").get_json()["data"]
    assert [item["name"] for item in by_city["items"]] == ["Cliente ciudad"]


def test_client_list_renewal_totals_follow_filters_and_include_no_signup(client, app):
    with app.app_context():
        db.session.add_all([
            Client(name="Activo ARS", business_name="Marca Norte", signup_date=date(2026, 7, 1), status="active", currency="ARS", payment_amount=30000),
            Client(name="Riesgo USD", business_name="Marca Norte", signup_date=date(2026, 7, 2), status="at_risk", currency="USD", payment_amount=250),
            Client(name="Otro ARS", business_name="Marca Sur", signup_date=date(2026, 7, 3), status="active", currency="ARS", payment_amount=12000),
            Client(name="Sin alta", business_name="Marca Norte", sale_date=date(2026, 7, 4), status="no_signup", currency="ARS", payment_amount=99999),
        ])
        db.session.commit()

    all_totals = client.get("/api/clients").get_json()["data"]["renewal_totals"]
    assert all_totals == {"ARS": 141999.0, "USD": 250.0}

    filtered = client.get("/api/clients?search=Norte&status=active").get_json()["data"]
    assert filtered["pagination"]["total"] == 2
    assert filtered["renewal_totals"] == {"ARS": 30000.0, "USD": 250.0}
    assert [item["name"] for item in filtered["renewal_clients"]["ARS"]] == ["Activo ARS"]
    assert [item["name"] for item in filtered["renewal_clients"]["USD"]] == ["Riesgo USD"]
    assert filtered["renewal_clients"]["ARS"][0]["payment_amount"] == 30000.0

    no_signup = client.get("/api/clients?status=no_signup").get_json()["data"]
    assert no_signup["renewal_totals"] == {"ARS": 99999.0, "USD": 0.0}
    assert [item["name"] for item in no_signup["renewal_clients"]["ARS"]] == ["Sin alta"]
    assert no_signup["renewal_clients"]["USD"] == []


def test_actions_store_planned_and_implementation_dates_separately(client):
    created_client = client.post("/api/clients", json={
        "name": "Cliente acciones", "business_name": "Marca acciones",
        "signup_date": "2026-07-01", "country": "Argentina", "currency": "ARS",
    }).get_json()["data"]

    created = client.post(f'/api/clients/{created_client["id"]}/actions', json={
        "title": "Instalar mejora",
        "due_date": "2026-07-20",
        "implementation_date": "2026-07-22",
    })
    assert created.status_code == 201
    action = created.get_json()["data"]
    assert action["due_date"] == "2026-07-20"
    assert action["implementation_date"] == "2026-07-22"

    updated = client.patch(f'/api/actions/{action["id"]}', json={
        "implementation_date": "2026-07-23",
    })
    assert updated.status_code == 200
    assert updated.get_json()["data"]["due_date"] == "2026-07-20"
    assert updated.get_json()["data"]["implementation_date"] == "2026-07-23"

    standalone = client.post("/api/standalone-actions", json={
        "context_name": "Tarea interna", "title": "Actualizar proceso",
        "due_date": "2026-07-25", "implementation_date": "2026-07-26",
    })
    assert standalone.status_code == 201
    assert standalone.get_json()["data"]["implementation_date"] == "2026-07-26"


def test_client_accepts_no_signup_status(client):
    created = client.post("/api/clients", json={
        "name": "Cliente sin alta",
        "business_name": "Marca pendiente",
        "signup_date": "2026-07-01",
        "country": "Argentina",
        "currency": "ARS",
        "status": "no_signup",
    })

    assert created.status_code == 201
    assert created.get_json()["data"]["status"] == "no_signup"
    filtered = client.get("/api/clients?status=no_signup").get_json()["data"]
    assert filtered["pagination"]["total"] == 1


def test_clients_can_be_filtered_by_cancelled_status(client):
    client.post("/api/clients", json={
        "name": "Cliente cancelado", "business_name": "Marca cancelada",
        "signup_date": "2026-07-01", "country": "Argentina", "currency": "ARS",
        "status": "cancelled",
    })
    filtered = client.get("/api/clients?status=cancelled").get_json()["data"]
    assert filtered["pagination"]["total"] == 1
    assert filtered["items"][0]["status"] == "cancelled"


def test_clients_can_be_filtered_by_active_and_no_signup(client):
    for name, status in [
        ("Cliente activo", "active"),
        ("Cliente en riesgo", "at_risk"),
        ("Cliente sin alta", "no_signup"),
        ("Cliente pausado", "paused"),
    ]:
        client.post("/api/clients", json={
            "name": name, "business_name": name, "signup_date": "2026-07-01",
            "country": "Argentina", "currency": "ARS", "status": status,
        })
    filtered = client.get("/api/clients?status=active_no_signup").get_json()["data"]
    assert filtered["pagination"]["total"] == 3
    assert {item["status"] for item in filtered["items"]} == {"active", "at_risk", "no_signup"}


def test_active_client_filter_includes_at_risk_clients(client):
    for name, status in [
        ("Cliente activo", "active"),
        ("Cliente en riesgo", "at_risk"),
        ("Cliente pausado", "paused"),
    ]:
        client.post("/api/clients", json={
            "name": name, "business_name": name, "signup_date": "2026-07-01",
            "country": "Argentina", "currency": "ARS", "status": status,
        })
    filtered = client.get("/api/clients?status=active").get_json()["data"]
    assert filtered["pagination"]["total"] == 2
    assert {item["status"] for item in filtered["items"]} == {"active", "at_risk"}


def test_monthly_forecast_includes_only_billable_client_statuses(client):
    cases = [
        ("Activo ARS", "active", "ARS", 30000),
        ("En riesgo ARS", "at_risk", "ARS", 20000),
        ("Sin alta USD", "no_signup", "USD", 50),
        ("Pausado", "paused", "ARS", 90000),
        ("Cancelado", "cancelled", "ARS", 80000),
        ("Sin importe", "active", "ARS", 0),
    ]
    for name, status, currency, amount in cases:
        client.post("/api/clients", json={
            "name": name, "business_name": name, "signup_date": "2026-07-01",
            "country": "Argentina", "currency": currency,
            "payment_amount": amount, "status": status,
        })
    forecast = client.get("/api/payments/monthly-forecast").get_json()["data"]
    assert forecast["totals"] == {"ARS": 50000.0, "USD": 50.0}
    assert {item["name"] for item in forecast["items"]} == {"Activo ARS", "En riesgo ARS", "Sin alta USD", "Sin importe"}
    assert next(item for item in forecast["items"] if item["name"] == "Sin importe")["amount"] == 0


def test_monthly_forecast_sums_active_and_multiple_no_signup_clients_together(client):
    for name, status, amount in [
        ("Activo mensual", "active", 30000),
        ("Sin alta uno", "no_signup", 18000),
        ("Sin alta dos", "no_signup", 22000),
    ]:
        response = client.post("/api/clients", json={
            "name": name, "business_name": name, "signup_date": "2026-07-01",
            "country": "Argentina", "currency": "ARS",
            "payment_amount": amount, "status": status,
        })
        assert response.status_code == 201

    forecast = client.get("/api/payments/monthly-forecast").get_json()["data"]
    assert forecast["totals"]["ARS"] == 70000.0
    assert {item["name"] for item in forecast["items"]} == {
        "Activo mensual", "Sin alta uno", "Sin alta dos",
    }


def test_client_credentials_are_encrypted_and_loaded_separately(client, app):
    created = client.post("/api/clients", json={
        "name": "Cliente Acceso", "business_name": "Marca Acceso",
        "signup_date": "2026-07-01", "country": "Argentina", "currency": "ARS",
    }).get_json()["data"]
    client_id = created["id"]

    saved = client.put(f"/api/clients/{client_id}/credentials", json={
        "username": "cliente@example.com", "password": "clave-muy-secreta",
    })
    assert saved.status_code == 200
    assert saved.get_json()["data"]["username"] == "cliente@example.com"

    detail = client.get(f"/api/clients/{client_id}").get_json()["data"]
    assert "password" not in detail
    assert "credential" not in detail

    loaded = client.get(f"/api/clients/{client_id}/credentials").get_json()["data"]
    assert loaded["username"] == "cliente@example.com"
    assert loaded["password"] == "clave-muy-secreta"
    with app.app_context():
        stored = ClientCredential.query.filter_by(client_id=client_id).one()
        assert "cliente@example.com" not in stored.username_encrypted
        assert "clave-muy-secreta" not in stored.password_encrypted

    assert client.delete(f"/api/clients/{client_id}/credentials").status_code == 200
    assert client.get(f"/api/clients/{client_id}/credentials").get_json()["data"]["has_credentials"] is False


def test_client_sales_process_can_be_saved_loaded_and_cleared(client):
    created = client.post("/api/clients", json={
        "name": "Cliente Venta", "business_name": "Marca Venta",
        "sale_date": "2026-07-01", "signup_date": "2026-07-01",
        "country": "Argentina", "currency": "ARS",
    }).get_json()["data"]
    endpoint = f"/api/clients/{created['id']}/sales-process"

    assert client.get(endpoint).get_json()["data"]["content"] == ""

    content = "Llegó por recomendación.\nFuncionó mostrarle casos reales.\nObjeción: precio."
    saved = client.put(endpoint, json={"content": content})
    assert saved.status_code == 200
    assert saved.get_json()["data"]["content"] == content
    assert client.get(endpoint).get_json()["data"]["content"] == content

    assert client.put(endpoint, json={"content": ""}).status_code == 200
    assert client.get(endpoint).get_json()["data"]["content"] == ""


def test_acquisition_summary_includes_client_details(client):
    client.post("/api/clients", json={
        "name": "Cliente Instagram", "business_name": "Marca Instagram",
        "signup_date": "2026-07-01", "country": "Argentina", "currency": "ARS",
        "payment_amount": 30000, "acquisition_source": "business_instagram",
    })

    response = client.get("/api/dashboard/acquisition")
    assert response.status_code == 200
    data = response.get_json()["data"]
    channel = next(item for item in data["items"] if item["source"] == "business_instagram")
    assert channel["active_count"] == 1
    assert channel["clients"][0]["name"] == "Cliente Instagram"
    assert channel["clients"][0]["signup_date"] == "2026-07-01"


def test_new_clients_can_be_filtered_by_signup_month(client):
    for name, commercial_date, signup_date in [
        ("Cliente junio", "2026-06-15", "2026-09-01"),
        ("Cliente julio", "2026-07-10", "2026-10-01"),
    ]:
        client.post("/api/clients", json={
            "name": name, "business_name": name,
            "commercial_signup_date": commercial_date, "signup_date": signup_date,
            "country": "Argentina", "currency": "ARS",
        })

    june = client.get("/api/dashboard/new-clients?month=2026-06")
    assert june.status_code == 200
    assert june.get_json()["data"] == []
    september = client.get("/api/dashboard/new-clients?month=2026-09")
    assert [item["name"] for item in september.get_json()["data"]] == ["Cliente junio"]
    assert client.get("/api/dashboard/new-clients?month=junio").status_code == 422


def test_sold_clients_and_signups_use_their_own_dates(client):
    created = client.post("/api/clients", json={
        "name": "Cliente vendido en junio",
        "business_name": "Venta junio alta julio",
        "sale_date": "2026-06-29",
        "commercial_signup_date": "2026-06-29",
        "signup_date": "2026-07-05",
        "country": "Argentina",
        "currency": "ARS",
    })
    assert created.status_code == 201
    assert created.get_json()["data"]["sale_date"] == "2026-06-29"
    june_sales = client.get("/api/dashboard/sold-clients?month=2026-06")
    july_sales = client.get("/api/dashboard/sold-clients?month=2026-07")
    june_signups = client.get("/api/dashboard/new-clients?month=2026-06")
    july_signups = client.get("/api/dashboard/new-clients?month=2026-07")

    assert [item["name"] for item in june_sales.get_json()["data"]] == ["Cliente vendido en junio"]
    assert july_sales.get_json()["data"] == []
    assert june_signups.get_json()["data"] == []
    assert [item["name"] for item in july_signups.get_json()["data"]] == ["Cliente vendido en junio"]
    assert client.get("/api/dashboard/sold-clients?month=junio").status_code == 422


def test_dashboard_income_filters_month_type_and_currency(client, app):
    created = client.post("/api/clients", json={
        "name": "Cliente ingresos",
        "business_name": "Ingresos separados",
        "signup_date": "2026-06-01",
        "country": "Argentina",
        "currency": "ARS",
        "payment_amount": 80000,
    }).get_json()["data"]
    client.post("/api/clients", json={
        "name": "Cliente en riesgo USD", "business_name": "Riesgo",
        "signup_date": "2026-06-01", "country": "Argentina", "currency": "USD",
        "payment_amount": 40, "status": "at_risk",
    })
    client.post("/api/clients", json={
        "name": "Cliente todavía sin alta", "business_name": "Sin alta",
        "signup_date": "2026-06-17", "country": "Argentina", "currency": "ARS",
        "payment_amount": 90000, "status": "no_signup",
    })
    with app.app_context():
        db.session.add_all([
            Payment(client_id=created["id"], amount=100000, currency="ARS", payment_type="monthly", status="paid", due_date=date(2026, 6, 5), paid_at=datetime(2026, 7, 2)),
            Payment(client_id=created["id"], amount=50, currency="USD", payment_type="extra_work", status="paid", due_date=date(2026, 6, 12), paid_at=datetime(2026, 7, 2)),
            Payment(client_id=created["id"], amount=25000, currency="ARS", payment_type="extra_work", status="paid", due_date=date(2026, 7, 1), paid_at=datetime(2026, 7, 1)),
            Payment(client_id=created["id"], amount=5000, currency="ARS", payment_type="deposit", status="paid", due_date=date(2026, 6, 20), paid_at=datetime(2026, 7, 3)),
            Payment(client_id=created["id"], amount=99999, currency="ARS", payment_type="monthly", status="pending", due_date=date(2026, 6, 20), paid_at=datetime(2026, 6, 20)),
        ])
        db.session.commit()

    june_total = client.get("/api/dashboard/income?month=2026-06&payment_type=all").get_json()["data"]["totals"]
    june_monthly = client.get("/api/dashboard/income?month=2026-06&payment_type=monthly").get_json()["data"]["totals"]
    june_extras_data = client.get("/api/dashboard/income?month=2026-06&payment_type=extra_work").get_json()["data"]
    june_extras = june_extras_data["totals"]
    july_total = client.get("/api/dashboard/income?month=2026-07&payment_type=all").get_json()["data"]["totals"]
    all_months = client.get("/api/dashboard/income?month=all&payment_type=all").get_json()["data"]
    monthly_forecast_data = client.get("/api/dashboard/income?month=2026-08&payment_type=monthly_forecast").get_json()["data"]
    monthly_forecast = monthly_forecast_data["totals"]

    assert june_total == {"ARS": 100000.0, "USD": 50.0}
    assert june_monthly == {"ARS": 100000.0, "USD": 0}
    assert june_extras == {"ARS": 0, "USD": 50.0}
    assert len(june_extras_data["items"]) == 1
    assert june_extras_data["items"][0]["client_name"] == "Cliente ingresos"
    assert june_extras_data["items"][0]["amount"] == 50.0
    july_monthly = client.get("/api/dashboard/income?month=2026-07&payment_type=monthly").get_json()["data"]
    assert july_monthly["totals"] == {"ARS": 5000.0, "USD": 0}
    assert {item["payment_type"] for item in july_monthly["items"]} == {"deposit"}
    assert next(
        item for item in july_monthly["items"] if item["payment_type"] == "deposit"
    )["display_date"] == "2026-07-03"
    assert july_total == {"ARS": 30000.0, "USD": 0}
    assert all_months["totals"] == {"ARS": 130000.0, "USD": 50.0}
    assert all_months["available_months"] == ["2026-07", "2026-06"]
    assert monthly_forecast == {"ARS": 170000.0, "USD": 40.0}
    assert monthly_forecast_data["month"] == "2026-08"
    assert all(item["due_date"].startswith("2026-08") for item in monthly_forecast_data["items"])
    no_signup_forecast = next(
        item for item in monthly_forecast_data["items"]
        if item["client_name"] == "Cliente todavía sin alta"
    )
    assert no_signup_forecast["due_date"] == "2026-08-17"
    assert client.get("/api/dashboard/income?month=junio").status_code == 422
    assert client.get("/api/dashboard/income?payment_type=otro").status_code == 422


def test_deposit_has_no_due_date_and_uses_paid_date(client):
    created = client.post("/api/clients", json={
        "name": "Cliente seña", "business_name": "Reserva",
        "signup_date": "2026-07-01", "country": "Argentina",
        "currency": "ARS", "payment_amount": 30000,
    }).get_json()["data"]
    deposit = client.post(f'/api/clients/{created["id"]}/payments', json={
        "amount": 5000, "currency": "ARS", "payment_type": "deposit",
        "status": "paid", "due_date": "2026-08-01", "paid_at": "2026-07-15",
    }).get_json()["data"]
    assert deposit["due_date"] is None
    income = client.get(
        "/api/dashboard/income?month=2026-07&payment_type=monthly"
    ).get_json()["data"]
    assert income["totals"]["ARS"] == 5000
    assert income["items"][0]["display_date"] == "2026-07-15"

    updated = client.patch(f'/api/payments/{deposit["id"]}', json={
        "payment_type": "deposit", "due_date": "2026-09-01",
    }).get_json()["data"]
    assert updated["due_date"] is None


def test_operational_statuses(client):
    created = client.post("/api/clients", json={
        "name": "Cliente Operativo", "business_name": "Marca Operativa",
        "sale_date": "2026-07-01", "signup_date": "2026-07-01", "country": "Argentina", "currency": "ARS",
    }).get_json()["data"]
    detail = client.get(f'/api/clients/{created["id"]}').get_json()["data"]
    assert detail["google_analytics_status"] == "no"
    assert detail["story_status"] == "no"
    assert detail["qr_generated_status"] == "no"
    assert detail["carousel_installed_status"] == "no"
    assert detail["coupon_status"] == "no"
    assert detail["best_sellers_status"] == "no"

    updated = client.patch(f'/api/clients/{created["id"]}', json={
        "google_analytics_status": "yes", "qr_generated_status": "yes",
        "story_status": "yes",
        "carousel_installed_status": "yes", "coupon_status": "yes",
        "best_sellers_status": "yes",
    }).get_json()["data"]
    assert updated["google_analytics_status"] == "yes"
    assert updated["story_status"] == "yes"
    assert updated["qr_generated_status"] == "yes"
    assert updated["carousel_installed_status"] == "yes"
    assert updated["coupon_status"] == "yes"
    assert updated["best_sellers_status"] == "yes"


def test_story_statuses_are_independent_and_preserve_legacy_status(client):
    created = client.post("/api/clients", json={"name": "Historias", "business_name": "Marca", "sale_date": "2026-07-01", "signup_date": "2026-07-01", "country": "Argentina", "currency": "ARS", "story_status": "yes"}).get_json()["data"]
    path = f'/api/clients/{created["id"]}'
    assert client.get(path).get_json()["data"]["story_statuses"]["1"] == "yes"
    updated = client.patch(path, json={"story_statuses": {"2": "yes"}}).get_json()["data"]
    assert updated["story_statuses"] == {"1": "yes", "2": "yes"}
    client.patch(path, json={"story_statuses": {"2": "no", "8": "yes"}})
    assert client.get(path).get_json()["data"]["story_statuses"] == {"1": "yes", "2": "no", "8": "yes"}
    assert client.patch(path, json={"story_statuses": {"9": "yes"}}).status_code == 422
    assert client.patch(path, json={"story_statuses": {"1": "invalid"}}).status_code == 422
    assert client.patch(path, json={"story_status": "no"}).get_json()["data"]["story_statuses"]["1"] == "no"

def test_service_stage_changes_only_on_monthly_date():
    customer = Client(name="Etapas", business_name="Prueba", signup_date=date(2026, 1, 31), service_stage="second_month")
    advance_service_stage(customer, date(2026, 2, 27))
    assert customer.service_stage == "first_month"
    advance_service_stage(customer, date(2026, 2, 28))
    assert customer.service_stage == "second_month"
    advance_service_stage(customer, date(2026, 3, 31))
    assert customer.service_stage == "third_month"
    advance_service_stage(customer, date(2026, 7, 31))
    assert customer.service_stage == "month_7"


def test_month_counts_respect_filters_without_limiting_month_options(client):
    for name, status, renewal, source in [
        ("Activo", "active", "2026-02-15", "instagram"),
        ("Riesgo", "at_risk", "2026-03-15", "instagram"),
        ("Otro", "active", "2026-02-15", "referral"),
        ("Cancelado", "cancelled", "2026-02-15", "instagram"),
    ]:
        response = client.post("/api/clients", json={
            "name": name, "business_name": name, "status": status,
            "sale_date": "2026-01-15",
            "signup_date": "2026-01-15", "next_renewal_date": renewal,
            "cancelled_date": "2026-04-15" if status == "cancelled" else None,
            "acquisition_source": source, "country": "Argentina", "currency": "ARS",
        })
        assert response.status_code == 201

    data = client.get("/api/clients?status=active&acquisition_source=instagram&service_stage=first_month&per_page=1").get_json()["data"]
    assert data["service_month_counts"] == {"first_month": 1, "second_month": 1}
    assert [item["name"] for item in data["items"]] == ["Activo"]
    searched = client.get("/api/clients?status=active&search=Riesgo").get_json()["data"]
    assert searched["service_month_counts"] == {"second_month": 1}
    cancelled = client.get("/api/clients?status=cancelled&service_stage=month_4").get_json()["data"]
    assert cancelled["service_month_counts"] == {"month_4": 1}
    assert [item["name"] for item in cancelled["items"]] == ["Cancelado"]


def test_cancelled_stage_stops_at_cancellation_anniversary():
    customer = Client(name="Cancelado", business_name="Cancelado", status="cancelled",
                      signup_date=date(2026, 1, 31), cancelled_date=date(2026, 2, 27),
                      next_renewal_date=date(2026, 8, 31))
    advance_service_stage(customer, date(2027, 1, 1))
    assert customer.service_stage == "first_month"
    customer.cancelled_date = date(2026, 2, 28)
    advance_service_stage(customer, date(2027, 1, 1))
    assert customer.service_stage == "second_month"


def test_service_stage_uses_next_renewal_date(client):
    created = client.post("/api/clients", json={
        "name": "Cliente Etapa", "business_name": "Marca Etapa",
        "signup_date": "2026-01-15", "next_renewal_date": "2026-05-15",
        "country": "Argentina", "currency": "ARS",
    }).get_json()["data"]
    assert created["service_stage"] == "month_4"


def test_monthly_payment_advances_renewal_and_stage(client):
    created = client.post("/api/clients", json={
        "name": "Jonathan", "business_name": "Negocio Jonathan",
        "signup_date": "2026-06-04", "next_renewal_date": "2026-07-04",
        "country": "Argentina", "currency": "ARS",
    }).get_json()["data"]
    payment = client.post(f'/api/clients/{created["id"]}/payments', json={
        "amount": 30000, "currency": "ARS", "payment_type": "monthly",
        "due_date": "2026-07-04", "status": "pending",
    }).get_json()["data"]

    client.patch(f'/api/payments/{payment["id"]}', json={"status": "paid"})
    updated = client.get(f'/api/clients/{created["id"]}').get_json()["data"]

    assert updated["next_renewal_date"] == "2026-08-04"
    assert updated["service_stage"] == "second_month"


def test_manual_renewal_correction_is_not_overridden_by_paid_first_month(client):
    created = client.post("/api/clients", json={
        "name": "Amadeo", "business_name": "Auro Fragancias",
        "sale_date": "2026-07-17", "signup_date": "2026-07-30",
        "next_renewal_date": "2026-08-30",
        "country": "Argentina", "currency": "ARS", "payment_amount": 30000,
    }).get_json()["data"]
    client.post(f'/api/clients/{created["id"]}/payments', json={
        "amount": 10000, "currency": "ARS", "payment_type": "monthly",
        "due_date": "2026-08-30", "paid_at": "2026-07-30",
        "status": "paid", "notes": "primer mes al 50%",
    })

    corrected = client.patch(f'/api/clients/{created["id"]}', json={
        "signup_date": "2026-07-30",
        "next_renewal_date": "2026-08-30",
    }).get_json()["data"]
    assert corrected["next_renewal_date"] == "2026-08-30"
    assert corrected["service_stage"] == "first_month"

    reopened = client.get(f'/api/clients/{created["id"]}').get_json()["data"]
    assert reopened["next_renewal_date"] == "2026-08-30"
    assert reopened["service_stage"] == "first_month"


def test_general_table_syncs_every_client(app):
    with app.app_context():
        first = Client(
            name="Primero", business_name="Primero", signup_date=date(2026, 1, 1),
            next_renewal_date=date(2026, 3, 1), country="Argentina", currency="ARS",
            service_stage="first_month",
        )
        second = Client(
            name="Segundo", business_name="Segundo", signup_date=date(2026, 1, 1),
            next_renewal_date=date(2026, 4, 1), country="Argentina", currency="ARS",
            service_stage="first_month",
        )
        db.session.add_all([first, second])
        db.session.commit()

        sync_service_stages([first, second])

        assert first.service_stage == "second_month"
        assert second.service_stage == "third_month"


def test_general_table_sorts_stages_by_month(client):
    common = {"country": "Argentina", "currency": "ARS"}
    for name, renewal in [
        ("Mes cinco", "2026-06-01"),
        ("Mes uno", "2026-02-01"),
        ("Mes cuatro", "2026-05-01"),
        ("Mes tres", "2026-04-01"),
        ("Mes dos", "2026-03-01"),
    ]:
        response = client.post("/api/clients", json={
            **common, "name": name, "business_name": name,
            "signup_date": "2026-01-01", "next_renewal_date": renewal,
        })
        assert response.status_code == 201

    ascending = client.get("/api/clients?sort_by=service_stage&sort_dir=asc").get_json()["data"]["items"]
    descending = client.get("/api/clients?sort_by=service_stage&sort_dir=desc").get_json()["data"]["items"]

    assert [item["name"] for item in ascending] == ["Mes uno", "Mes dos", "Mes tres", "Mes cuatro", "Mes cinco"]
    assert [item["name"] for item in descending] == ["Mes cinco", "Mes cuatro", "Mes tres", "Mes dos", "Mes uno"]


def test_general_table_sorts_by_signup_day_ignoring_month_and_year(client):
    common = {"country": "Argentina", "currency": "ARS"}
    for name, signup_date in [
        ("Día veinte", "2024-01-20"),
        ("Día dos", "2026-12-02"),
        ("Día once", "2025-06-11"),
    ]:
        assert client.post("/api/clients", json={
            **common, "name": name, "business_name": name, "signup_date": signup_date,
        }).status_code == 201

    ascending = client.get("/api/clients?sort_by=billing_day&sort_dir=asc").get_json()["data"]["items"]
    descending = client.get("/api/clients?sort_by=billing_day&sort_dir=desc").get_json()["data"]["items"]

    assert [item["name"] for item in ascending] == ["Día dos", "Día once", "Día veinte"]
    assert [item["name"] for item in descending] == ["Día veinte", "Día once", "Día dos"]


def test_editing_client_counts_updates_account_evolution(client):
    created = client.post("/api/clients", json={
        "name": "Cliente Métricas", "business_name": "Marca Métricas",
        "signup_date": "2026-07-01", "country": "Argentina", "currency": "ARS",
    }).get_json()["data"]

    updated = client.patch(f'/api/clients/{created["id"]}', json={
        "followers_count": 125, "publications_count": 18,
    })

    assert updated.status_code == 200
    data = updated.get_json()["data"]
    assert data["followers_count"] == 125
    assert data["publications_count"] == 18
    assert len(data["metrics"]) == 1
    assert data["metrics"][0]["followers_count"] == 125
    assert data["metrics"][0]["publications_count"] == 18

    updated_again = client.patch(f'/api/clients/{created["id"]}', json={
        "followers_count": 130, "publications_count": 20,
    }).get_json()["data"]
    assert len(updated_again["metrics"]) == 1
    assert updated_again["metrics"][0]["followers_count"] == 130


def test_actions_can_be_filtered_as_pending_or_completed(client):
    customer = client.post("/api/clients", json={
        "name": "Agenda", "business_name": "Agenda", "signup_date": "2026-07-01",
        "country": "Argentina", "currency": "ARS", "generate_schedule": False,
    }).get_json()["data"]
    action_ids = []
    for title in ["Pendiente", "En curso", "Completada"]:
        action = client.post(f'/api/clients/{customer["id"]}/actions', json={
            "title": title, "due_date": date.today().isoformat(),
        }).get_json()["data"]
        action_ids.append(action["id"])
    client.patch(f"/api/actions/{action_ids[1]}", json={"status": "in_progress"})
    client.patch(f"/api/actions/{action_ids[2]}", json={"status": "completed"})

    pending = client.get("/api/actions?view=today&status=pending").get_json()["data"]
    completed = client.get("/api/actions?view=today&status=completed").get_json()["data"]

    assert {action["title"] for action in pending} == {"Pendiente", "En curso"}
    assert [action["title"] for action in completed] == ["Completada"]


def test_monthly_collections_appear_in_all_list_and_calendar(client, app):
    with app.app_context():
        existing = Client(
            name="Cliente existente", business_name="Existente", signup_date=date(2026, 7, 10),
            next_renewal_date=date(2026, 8, 10), country="Argentina", currency="ARS", status="active",
        )
        db.session.add(existing)
        db.session.commit()
        existing_id = existing.id

    manual_actions = client.get("/api/actions?view=all&status=pending").get_json()["data"]
    august = client.get("/api/actions?view=calendar&month=2026-08&status=pending").get_json()["data"]
    charges = [action for action in august if action["title"] == "Cobrar a Cliente existente"]

    listed_charges = [
        action for action in manual_actions
        if action["title"] == "Cobrar a Cliente existente"
    ]
    assert len(listed_charges) == 1
    assert listed_charges[0]["due_date"] == "2026-08-10"
    assert len(charges) == 1
    assert charges[0]["due_date"] == "2026-08-10"

    payment = client.post(f"/api/clients/{existing_id}/payments", json={
        "amount": 1000, "currency": "ARS", "payment_type": "monthly",
        "due_date": "2026-08-10", "status": "pending",
    }).get_json()["data"]
    client.patch(f'/api/payments/{payment["id"]}', json={"status": "paid"})

    september = client.get("/api/actions?view=calendar&month=2026-09&status=pending").get_json()["data"]
    completed = client.get("/api/actions?view=all&status=completed").get_json()["data"]
    next_charge = [action for action in september if action["title"] == "Cobrar a Cliente existente"]

    assert len(next_charge) == 1 and next_charge[0]["due_date"] == "2026-09-10"
    assert not any(action["title"] == "Cobrar a Cliente existente" for action in completed)


def test_overdue_calendar_charge_becomes_pending_payment_and_overdue_action(client):
    today = date.today()
    signup = today - timedelta(days=32)
    customer = client.post("/api/clients", json={
        "name": "José", "business_name": "José tienda",
        "signup_date": signup.isoformat(), "country": "Argentina", "currency": "ARS",
        "payment_amount": 15000, "status": "active", "generate_schedule": False,
    }).get_json()["data"]

    payments = client.get("/api/payments").get_json()["data"]
    overdue_payments = [p for p in payments if p["client_id"] == customer["id"] and p["status"] == "overdue"]
    assert overdue_payments
    payment = overdue_payments[-1]
    assert payment["amount"] == 15000

    overdue = client.get("/api/actions?view=overdue&status=pending").get_json()["data"]
    assert any(item.get("payment_id") == payment["id"] and item["client_name"] == "José" for item in overdue)

    month = payment["due_date"][:7]
    calendar_items = client.get(f"/api/actions?view=calendar&month={month}&status=pending").get_json()["data"]
    assert any(item.get("payment_id") == payment["id"] for item in calendar_items)

    client.patch(f'/api/payments/{payment["id"]}', json={"status": "paid"})
    detail = client.get(f'/api/clients/{customer["id"]}').get_json()["data"]
    assert any(p["id"] == payment["id"] and p["status"] == "paid" for p in detail["payments"])


def test_scheduled_monthly_payment_suppresses_charge_but_extra_work_does_not(client):
    customer = client.post("/api/clients", json={
        "name": "Gustavo", "business_name": "Gustavo", "signup_date": "2026-05-15",
        "next_renewal_date": "2026-06-15", "country": "Argentina", "currency": "ARS",
        "generate_schedule": False,
    }).get_json()["data"]

    client.post(f'/api/clients/{customer["id"]}/payments', json={
        "amount": 5000, "currency": "ARS", "payment_type": "monthly",
        "due_date": "2026-06-01", "status": "pending",
    })
    pending = client.get("/api/actions?view=all&status=pending").get_json()["data"]
    listed_charge = next(action for action in pending if action["title"] == "Cobrar a Gustavo")
    assert listed_charge["payment_id"]
    assert listed_charge["due_date"] == "2026-06-01"

    monthly_payment = client.get("/api/payments").get_json()["data"][0]
    client.delete(f'/api/payments/{monthly_payment["id"]}')
    client.post(f'/api/clients/{customer["id"]}/payments', json={
        "amount": 2500, "currency": "ARS", "payment_type": "extra_work",
        "due_date": "2026-06-05", "status": "paid",
    })
    june = client.get("/api/actions?view=calendar&month=2026-06&status=pending").get_json()["data"]
    charge = [action for action in june if action["title"] == "Cobrar a Gustavo"]
    assert len(charge) == 1 and charge[0]["due_date"] == "2026-06-15"


def test_early_payment_moves_charge_to_next_month_on_signup_day(client):
    customer = client.post("/api/clients", json={
        "name": "Gustavo", "business_name": "Gustavo", "signup_date": "2026-05-15",
        "next_renewal_date": "2026-07-15", "country": "Argentina", "currency": "ARS",
        "generate_schedule": False,
    }).get_json()["data"]
    client.post(f'/api/clients/{customer["id"]}/payments', json={
        "amount": 5000, "currency": "ARS", "payment_type": "monthly",
        "due_date": "2026-07-01", "status": "paid",
    })

    july = client.get("/api/actions?view=calendar&month=2026-07&status=pending").get_json()["data"]
    august = client.get("/api/actions?view=calendar&month=2026-08&status=pending").get_json()["data"]
    updated = client.get(f'/api/clients/{customer["id"]}').get_json()["data"]

    assert not any(action["title"] == "Cobrar a Gustavo" for action in july)
    august_charge = [action for action in august if action["title"] == "Cobrar a Gustavo"]
    assert len(august_charge) == 1 and august_charge[0]["due_date"] == "2026-08-15"
    assert updated["next_renewal_date"] == "2026-08-15"


def test_existing_payment_in_same_month_advances_calendar_to_signup_day(client, app):
    with app.app_context():
        gustavo = Client(
            name="Gustavo", business_name="Gustavo", signup_date=date(2026, 6, 26),
            next_renewal_date=date(2026, 7, 26), country="Argentina", currency="ARS", status="active",
        )
        db.session.add(gustavo)
        db.session.flush()
        db.session.add(Payment(
            client=gustavo, amount=5000, currency="ARS", payment_type="monthly",
            due_date=date(2026, 7, 6), status="paid",
        ))
        db.session.commit()

    july = client.get("/api/actions?view=calendar&month=2026-07&status=pending").get_json()["data"]
    august = client.get("/api/actions?view=calendar&month=2026-08&status=pending").get_json()["data"]

    assert not any(action["title"] == "Cobrar a Gustavo" for action in july)
    charge = [action for action in august if action["title"] == "Cobrar a Gustavo"]
    assert len(charge) == 1 and charge[0]["due_date"] == "2026-08-26"


def test_calendar_projects_future_charges_and_hides_scheduled_month(client):
    customer = client.post("/api/clients", json={
        "name": "Calendario anual", "business_name": "Calendario anual",
        "signup_date": "2026-01-31", "country": "Argentina", "currency": "ARS",
        "generate_schedule": False,
    }).get_json()["data"]

    february = client.get("/api/actions?view=calendar&month=2026-02&status=pending").get_json()["data"]
    august = client.get("/api/actions?view=calendar&month=2026-08&status=pending").get_json()["data"]
    assert any(action["title"] == "Cobrar a Calendario anual" and action["due_date"] == "2026-02-28" for action in february)
    assert any(action["title"] == "Cobrar a Calendario anual" and action["due_date"] == "2026-08-31" for action in august)

    client.post(f'/api/clients/{customer["id"]}/payments', json={
        "amount": 5000, "currency": "ARS", "payment_type": "monthly",
        "due_date": "2026-08-04", "status": "pending",
    })
    august_after_payment = client.get("/api/actions?view=calendar&month=2026-08&status=pending").get_json()["data"]
    september = client.get("/api/actions?view=calendar&month=2026-09&status=pending").get_json()["data"]

    assert not any(action["title"] == "Cobrar a Calendario anual" for action in august_after_payment)
    assert any(action["title"] == "Cobrar a Calendario anual" and action["due_date"] == "2026-09-30" for action in september)


def test_standalone_action_appears_in_calendar_and_can_be_completed(client):
    created = client.post("/api/standalone-actions", json={
        "context_name": "Trámite interno", "title": "Presentar documentación",
        "due_date": "2026-08-20", "priority": "high",
    })
    assert created.status_code == 201
    action = created.get_json()["data"]

    pending = client.get("/api/actions?view=calendar&month=2026-08&status=pending").get_json()["data"]
    assert any(item["id"] == action["id"] and item["client_name"] == "Trámite interno" for item in pending)

    action_id = action["id"].replace("standalone-", "")
    edited = client.patch(f"/api/standalone-actions/{action_id}", json={
        "context_name": "Proveedor externo", "title": "Enviar documentación",
        "due_date": "2026-09-02", "priority": "urgent",
    }).get_json()["data"]
    assert edited["client_name"] == "Proveedor externo"
    assert edited["title"] == "Enviar documentación"
    assert edited["due_date"] == "2026-09-02"

    client.patch(f"/api/standalone-actions/{action_id}", json={"status": "completed"})
    completed = client.get("/api/actions?view=calendar&month=2026-09&status=completed").get_json()["data"]
    assert any(item["id"] == action["id"] for item in completed)


def test_undated_actions_are_separate_and_support_description_and_status(client):
    created = client.post("/api/standalone-actions", json={
        "title": "Revisar integración", "description": "Comprobar el acceso y documentar cambios",
        "due_date": None, "priority": "medium",
    })
    assert created.status_code == 201
    action = created.get_json()["data"]
    assert action["description"] == "Comprobar el acceso y documentar cambios"
    assert action["due_date"] is None

    undated = client.get("/api/actions?view=undated&status=pending").get_json()["data"]
    dated = client.get("/api/actions?view=all&status=pending").get_json()["data"]
    assert any(item["id"] == action["id"] for item in undated)
    assert not any(item["id"] == action["id"] for item in dated)

    action_id = action["id"].replace("standalone-", "")
    client.patch(f"/api/standalone-actions/{action_id}", json={"status": "completed"})
    completed = client.get("/api/actions?view=undated&status=completed").get_json()["data"]
    assert any(item["id"] == action["id"] for item in completed)
    reopened = client.patch(f"/api/standalone-actions/{action_id}", json={
        "status": "pending", "description": "Descripción actualizada",
    }).get_json()["data"]
    assert reopened["description"] == "Descripción actualizada"
    assert reopened["status"] == "pending"
    assert reopened["completed_at"] is None


def test_completing_actions_keeps_due_date_and_tracks_completion_date(client):
    customer = client.post("/api/clients", json={
        "name": "Fechas", "business_name": "Fechas SA",
        "signup_date": "2026-07-01", "country": "Argentina", "currency": "ARS",
        "generate_schedule": False,
    }).get_json()["data"]
    action = client.post(f'/api/clients/{customer["id"]}/actions', json={
        "title": "Acción con fecha", "due_date": "2026-08-20",
    }).get_json()["data"]

    completed = client.patch(f'/api/actions/{action["id"]}', json={
        "status": "completed", "completed_date": "2026-07-29",
    }).get_json()["data"]

    assert completed["due_date"] == "2026-08-20"
    assert completed["completed_at"].startswith("2026-07-29")

    edited = client.patch(f'/api/actions/{action["id"]}', json={
        "completed_date": "2026-07-28",
    }).get_json()["data"]
    assert edited["due_date"] == "2026-08-20"
    assert edited["completed_at"].startswith("2026-07-28")


def test_undated_action_can_be_assigned_to_a_client(client):
    customer = client.post("/api/clients", json={
        "name": "Cliente agenda", "business_name": "Agenda SA",
        "signup_date": "2026-07-01", "country": "Argentina", "currency": "ARS",
    }).get_json()["data"]

    created = client.post(f'/api/clients/{customer["id"]}/actions', json={
        "title": "Nota pendiente del cliente", "description": "Resolver cuando sea posible",
        "due_date": None, "priority": "medium",
    })
    assert created.status_code == 201
    action_id = created.get_json()["data"]["id"]

    undated = client.get("/api/actions?view=undated&status=pending").get_json()["data"]
    dated = client.get("/api/actions?view=all&status=pending").get_json()["data"]
    assigned = next(item for item in undated if item["id"] == action_id)
    assert assigned["client_id"] == customer["id"]
    assert assigned["client_name"] == "Cliente agenda"
    assert not any(item["id"] == action_id for item in dated)


def test_cancellation_date_persists_and_validates(client):
    created = client.post('/api/clients', json={
        'name': 'Baja', 'business_name': 'Baja', 'sale_date': '2026-01-01',
        'signup_date': '2026-01-01', 'country': 'Argentina', 'currency': 'ARS',
        'status': 'cancelled', 'cancelled_date': '2026-08-20',
    })
    assert created.status_code == 201
    customer = created.get_json()['data']
    url = f"/api/clients/{customer['id']}"
    assert customer['cancelled_date'] == '2026-08-20'
    assert client.patch(url, json={'cancelled_date': '2026-08-22'}).status_code == 200
    assert client.get(url).get_json()['data']['cancelled_date'] == '2026-08-22'
    assert client.patch(url, json={'cancelled_date': '2026-02-30'}).status_code == 422
    assert client.get(url).get_json()['data']['cancelled_date'] == '2026-08-22'
    assert client.patch(url, json={'notes_summary': 'Editado'}).get_json()['data']['cancelled_date'] == '2026-08-22'
    assert client.patch(url, json={'cancelled_date': ''}).get_json()['data']['cancelled_date'] is None


def test_cancelled_date_sort_both_directions_keeps_unknown_last(client, app):
    with app.app_context():
        for name, status, cancelled in [
            ('Anterior', 'cancelled', date(2026, 7, 10)),
            ('Reciente', 'cancelled', date(2026, 8, 20)),
            ('Sin fecha', 'cancelled', None),
            ('Activo', 'active', None),
        ]:
            db.session.add(Client(name=name, business_name=name, status=status, cancelled_date=cancelled))
        db.session.commit()
    for direction, expected in [('asc', ['Anterior', 'Reciente', 'Sin fecha']), ('desc', ['Reciente', 'Anterior', 'Sin fecha'])]:
        data = client.get(f'/api/clients?status=cancelled&sort_by=cancelled_date&sort_dir={direction}').get_json()['data']
        assert [item['name'] for item in data['items']] == expected
        assert data['items'][-1]['cancelled_date'] is None


def test_existing_database_adds_cancellation_date_without_losing_clients(tmp_path):
    import sqlite3
    path = tmp_path / 'existing.db'
    config = {
        'TESTING': True, 'AUTH_DISABLED': True,
        'SQLALCHEMY_DATABASE_URI': f'sqlite:///{path}',
        'JWT_SECRET_KEY': 'test-secret-key-with-at-least-32-chars',
    }
    original = create_app(config)
    with original.app_context():
        db.session.add(Client(name='Existente', business_name='Existente', status='cancelled'))
        db.session.commit()
        db.session.remove()
        db.engine.dispose()
    with sqlite3.connect(path) as connection:
        connection.execute('ALTER TABLE client DROP COLUMN cancelled_date')
    for _ in range(2):
        migrated = create_app(config)
        with migrated.app_context():
            customer = Client.query.one()
            assert customer.name == 'Existente'
            assert customer.status == 'cancelled'
            assert customer.cancelled_date is None
            db.session.remove()
            db.engine.dispose()


def test_dashboard_monthly_cancellations_use_recorded_date(client, app):
    today = date.today()
    start = today.replace(day=1)
    with app.app_context():
        db.session.add_all([
            Client(name="Baja del mes", business_name="Uno", status="cancelled", signup_date=start - timedelta(days=40), cancelled_date=start),
            Client(name="Baja anterior", business_name="Dos", status="cancelled", signup_date=start - timedelta(days=40), cancelled_date=start - timedelta(days=1)),
            Client(name="Sin fecha", business_name="Tres", status="cancelled", signup_date=start - timedelta(days=40)),
            Client(name="Activo", business_name="Cuatro", status="active", signup_date=start, cancelled_date=start),
            Client(name="Archivado", business_name="Cinco", status="cancelled", signup_date=start - timedelta(days=40), cancelled_date=start, archived_at=datetime.now()),
        ])
        db.session.commit()
    summary = client.get("/api/dashboard/summary").get_json()["data"]
    assert summary["cancelled_clients_month"] == 1


def test_prospecting_daily_totals_are_idempotent_and_preserve_other_days(client):
    client.post('/api/prospecting/logs', json={
        'activity_date': '2026-10-16', 'channel': 'business_instagram', 'quantity': 8,
    })
    payload = {'activity_date': '2026-10-17', 'channels': [
        {'channel': 'business_instagram', 'contacts': 25, 'prices_sent': 4, 'sales': 2},
        {'channel': 'facebook_group', 'contacts': 10, 'prices_sent': 0, 'sales': 1},
        {'channel': 'footer', 'contacts': 0, 'prices_sent': 1, 'sales': 0},
        {'channel': 'recommended', 'contacts': 1, 'prices_sent': 1, 'sales': 1},
    ]}
    assert client.put('/api/prospecting/daily', json=payload).status_code == 200
    assert client.put('/api/prospecting/daily', json=payload).status_code == 200
    data = client.get('/api/prospecting').get_json()['data']
    assert sum(row['quantity'] for row in data['logs'] if row['activity_date'] == '2026-10-17') == 36
    assert len(data['outcomes']) == 4
    assert next(row for row in data['outcomes'] if row['channel'] == 'business_instagram')['prices_sent'] == 4
    payload['channels'] = [{'channel': 'business_instagram', 'contacts': 0, 'prices_sent': 0, 'sales': 3}]
    assert client.put('/api/prospecting/daily', json=payload).status_code == 200
    data = client.get('/api/prospecting').get_json()['data']
    assert sum(row['quantity'] for row in data['logs'] if row['channel'] == 'business_instagram') == 8
    assert next(row for row in data['outcomes'] if row['channel'] == 'business_instagram')['sales'] == 3


def test_prospecting_daily_validation_is_atomic(client):
    for invalid in [-1, 1.5, '2', True]:
        response = client.put('/api/prospecting/daily', json={
            'activity_date': '2026-10-17', 'channels': [
                {'channel': 'business_instagram', 'contacts': 10, 'prices_sent': 3, 'sales': 0},
                {'channel': 'facebook_group', 'contacts': invalid},
            ],
        })
        assert response.status_code == 422
    data = client.get('/api/prospecting').get_json()['data']
    assert data['logs'] == []
    assert data['outcomes'] == []


def test_prospecting_save_day_returns_persisted_snapshot_and_edits_without_duplicates(client, app):
    from models import ProspectingLog, ProspectingOutcome

    payload = {'activity_date': '2026-10-17', 'channels': [
        {'channel': 'business_instagram', 'contacts': 20, 'prices_sent': 5, 'sales': 2},
        {'channel': 'personal_whatsapp', 'contacts': 0, 'prices_sent': 0, 'sales': 0},
    ]}
    response = client.put('/api/prospecting/daily', json=payload)
    assert response.status_code == 200
    saved = response.get_json()['data']
    assert saved['activity_date'] == '2026-10-17'
    assert sum(row['quantity'] for row in saved['logs']) == 20
    assert len(saved['outcomes']) == 2
    with app.app_context():
        db.session.remove()
        assert ProspectingLog.query.filter_by(activity_date=date(2026, 10, 17)).one().quantity == 20
        assert ProspectingOutcome.query.filter_by(activity_date=date(2026, 10, 17), channel='business_instagram').one().demos == 5
    reloaded = client.get('/api/prospecting').get_json()['data']
    assert reloaded['logs'] == saved['logs']
    assert reloaded['outcomes'] == saved['outcomes']
    payload['channels'][0].update(contacts=12, prices_sent=3, sales=1)
    edited = client.put('/api/prospecting/daily', json=payload).get_json()['data']
    assert sum(row['quantity'] for row in edited['logs']) == 12
    assert next(row for row in edited['outcomes'] if row['channel'] == 'business_instagram')['prices_sent'] == 3
    assert len(edited['outcomes']) == 2


def test_prospecting_save_empty_day_still_has_persistent_saved_state(client):
    response = client.put('/api/prospecting/daily', json={
        'activity_date': '2026-10-18', 'channels': [
            {'channel': 'business_instagram', 'contacts': 0, 'prices_sent': 0, 'sales': 0},
        ],
    })
    assert response.status_code == 200
    assert response.get_json()['data']['logs'] == []
    assert response.get_json()['data']['outcomes'][0]['activity_date'] == '2026-10-18'
    reloaded = client.get('/api/prospecting').get_json()['data']
    assert reloaded['outcomes'][0]['activity_date'] == '2026-10-18'


@pytest.mark.parametrize('channel', [
    'business_whatsapp', 'personal_whatsapp', 'facebook_marketplace', 'facebook_group',
    'instagram_nicodelfino', 'instagram_nicod123', 'business_instagram', 'footer', 'recommended',
])
def test_prospecting_week_plan_saves_only_selected_dropdown_channel(client, channel):
    other = 'business_instagram' if channel != 'business_instagram' else 'personal_whatsapp'
    other_goals = [{'weekday': day, 'channel': other, 'target': 9} for day in range(7)]
    assert client.put('/api/prospecting/goals', json={'goals': other_goals}).status_code == 200
    selected_goals = [{'weekday': day, 'channel': channel, 'target': day * 5} for day in range(7)]
    saved = client.put('/api/prospecting/goals', json={'goals': selected_goals})
    assert saved.status_code == 200
    confirmed = saved.get_json()['data']
    assert {row['weekday']: row['target'] for row in confirmed if row['channel'] == channel} == {day: day * 5 for day in range(7)}
    assert all(row['target'] == 9 for row in confirmed if row['channel'] == other)
    selected_goals[0]['target'] = 30
    assert client.put('/api/prospecting/goals', json={'goals': selected_goals}).status_code == 200
    reloaded = client.get('/api/prospecting').get_json()['data']['goals']
    assert len(reloaded) == 14
    assert next(row['target'] for row in reloaded if row['channel'] == channel and row['weekday'] == 0) == 30
    assert all(row['target'] == 9 for row in reloaded if row['channel'] == other)


def test_prospecting_default_goals_are_unconfigured_until_explicit_save(client, app):
    from models import ProspectingGoal
    with app.app_context():
        for channel in ('business_instagram', 'personal_whatsapp'):
            for weekday in range(7):
                db.session.add(ProspectingGoal(weekday=weekday, channel=channel, target=0))
        db.session.commit()
    initial = client.get('/api/prospecting').get_json()['data']['goals']
    assert all(row['configured'] is False for row in initial)
    response = client.put('/api/prospecting/goals', json={'goals': [
        {'weekday': weekday, 'channel': 'business_instagram', 'target': 10}
        for weekday in range(7)
    ]})
    assert response.status_code == 200
    reloaded = client.get('/api/prospecting').get_json()['data']['goals']
    assert all(row['configured'] is True for row in reloaded if row['channel'] == 'business_instagram')
    assert all(row['configured'] is False for row in reloaded if row['channel'] == 'personal_whatsapp')


def test_prospecting_dated_plan_is_independent_per_week_and_channel(client):
    def save(week, channel, target):
        return client.put('/api/prospecting/goals', json={
            'week_start': week,
            'goals': [{'weekday': day, 'channel': channel, 'target': target} for day in range(7)],
        })
    assert save('2026-10-12', 'business_instagram', 10).status_code == 200
    assert save('2026-10-19', 'business_instagram', 30).status_code == 200
    assert save('2026-10-12', 'personal_whatsapp', 5).status_code == 200
    edited = save('2026-10-12', 'business_instagram', 15)
    assert edited.status_code == 200
    assert all(row['week_start'] == '2026-10-12' for row in edited.get_json()['data'])
    goals = client.get('/api/prospecting').get_json()['data']['weekly_goals']
    assert len(goals) == 21
    for row in goals:
        expected = 30 if row['week_start'] == '2026-10-19' else 5 if row['channel'] == 'personal_whatsapp' else 15
        assert row['target'] == expected
    assert not any(row['week_start'] == '2026-10-26' for row in goals)


def test_prospecting_dated_plan_does_not_inherit_old_goals_or_change_real_activity(client):
    assert client.put('/api/prospecting/goals', json={'goals': [
        {'weekday': 0, 'channel': 'business_instagram', 'target': 85},
    ]}).status_code == 200
    assert client.post('/api/prospecting/logs', json={
        'activity_date': '2026-10-12', 'channel': 'business_instagram', 'quantity': 25,
    }).status_code == 201
    data = client.get('/api/prospecting').get_json()['data']
    assert data['weekly_goals'] == []
    assert data['logs'][0]['quantity'] == 25
    response = client.put('/api/prospecting/goals', json={
        'week_start': '2026-10-12', 'goals': [
            {'weekday': 0, 'channel': 'business_instagram', 'target': 10},
        ],
    })
    assert response.status_code == 200
    data = client.get('/api/prospecting').get_json()['data']
    assert data['weekly_goals'][0]['target'] == 10
    assert data['logs'][0]['quantity'] == 25
    assert data['goals'][0]['target'] == 85


@pytest.mark.parametrize('week_start', ['2026-10-13', 'invalid', None])
def test_prospecting_dated_plan_rejects_invalid_week(client, week_start):
    response = client.put('/api/prospecting/goals', json={
        'week_start': week_start, 'goals': [{'weekday': 0, 'channel': 'business_instagram', 'target': 10}],
    })
    assert response.status_code == 422
    assert client.get('/api/prospecting').get_json()['data']['weekly_goals'] == []


def test_prospecting_dated_plan_validation_is_atomic(client):
    response = client.put('/api/prospecting/goals', json={
        'week_start': '2026-10-12', 'goals': [
            {'weekday': 0, 'channel': 'business_instagram', 'target': 10},
            {'weekday': 1, 'channel': 'business_instagram', 'target': -5},
        ],
    })
    assert response.status_code == 422
    assert client.get('/api/prospecting').get_json()['data']['weekly_goals'] == []


def test_prospecting_totals_reduction_updates_latest_days_and_preserves_other_data(client, app):
    with app.app_context():
        db.session.add(Client(name='Cliente conservado', business_name='Negocio conservado', currency='ARS', payment_amount=12345))
        db.session.commit()
    for day in ['2026-10-12', '2026-10-13']:
        assert client.put('/api/prospecting/daily', json={'activity_date': day, 'channels': [
            {'channel': 'business_instagram', 'contacts': 20, 'prices_sent': 5, 'sales': 2},
            {'channel': 'personal_whatsapp', 'contacts': 9, 'prices_sent': 1, 'sales': 1},
        ]}).status_code == 200
    assert client.put('/api/prospecting/goals', json={'week_start': '2026-10-12', 'goals': [
        {'weekday': 0, 'channel': 'business_instagram', 'target': 50},
    ]}).status_code == 200
    payload = {'activity_date': '2026-10-17', 'channels': [
        {'channel': 'business_instagram', 'contacts': 15, 'prices_sent': 3, 'sales': 1,
         'previous': {'contacts': 40, 'prices_sent': 10, 'sales': 4}},
    ]}
    response = client.put('/api/prospecting/totals', json=payload)
    assert response.status_code == 200
    saved = response.get_json()['data']
    remaining_logs = [row for row in saved['logs'] if row['channel'] == 'business_instagram']
    assert len(remaining_logs) == 1
    assert remaining_logs[0]['activity_date'] == '2026-10-12'
    assert remaining_logs[0]['quantity'] == 15
    assert sum(row['prices_sent'] for row in saved['outcomes'] if row['channel'] == 'business_instagram') == 3
    assert sum(row['sales'] for row in saved['outcomes'] if row['channel'] == 'business_instagram') == 1
    assert sum(row['quantity'] for row in saved['logs'] if row['channel'] == 'personal_whatsapp') == 18
    assert client.get('/api/prospecting').get_json()['data']['weekly_goals'][0]['target'] == 50
    with app.app_context():
        customer = Client.query.one()
        assert customer.name == 'Cliente conservado'
        assert customer.payment_amount == 12345
    payload['channels'][0].update(contacts=0, prices_sent=0, sales=0, previous={'contacts': 15, 'prices_sent': 3, 'sales': 1})
    assert client.put('/api/prospecting/totals', json=payload).status_code == 200
    reloaded = client.get('/api/prospecting').get_json()['data']
    assert not any(row['channel'] == 'business_instagram' for row in reloaded['logs'])
    assert all(row['prices_sent'] == 0 and row['sales'] == 0 for row in reloaded['outcomes'] if row['channel'] == 'business_instagram')


def test_prospecting_totals_increase_uses_adjustment_date(client):
    payload = {'activity_date': '2026-10-17', 'channels': [
        {'channel': 'business_instagram', 'contacts': 12, 'prices_sent': 5, 'sales': 2,
         'previous': {'contacts': 0, 'prices_sent': 0, 'sales': 0}},
    ]}
    saved = client.put('/api/prospecting/totals', json=payload).get_json()['data']
    assert saved['logs'][0]['activity_date'] == '2026-10-17'
    assert saved['logs'][0]['quantity'] == 12
    assert saved['outcomes'][0]['prices_sent'] == 5
    assert saved['outcomes'][0]['sales'] == 2
    assert len(saved['outcomes']) == 1
    # Stale totals must not apply the same adjustment twice.
    assert client.put('/api/prospecting/totals', json=payload).status_code == 409
    assert sum(row['quantity'] for row in client.get('/api/prospecting').get_json()['data']['logs']) == 12


@pytest.mark.parametrize('invalid', [-1, 1.5, True, '5'])
def test_prospecting_totals_invalid_values_do_not_apply_partial_changes(client, invalid):
    response = client.put('/api/prospecting/totals', json={
        'activity_date': '2026-10-17', 'channels': [
            {'channel': 'business_instagram', 'contacts': 10, 'prices_sent': 0, 'sales': 0,
             'previous': {'contacts': 0, 'prices_sent': 0, 'sales': 0}},
            {'channel': 'personal_whatsapp', 'contacts': invalid, 'prices_sent': 0, 'sales': 0,
             'previous': {'contacts': 0, 'prices_sent': 0, 'sales': 0}},
        ],
    })
    assert response.status_code == 422
    data = client.get('/api/prospecting').get_json()['data']
    assert data['logs'] == []
    assert data['outcomes'] == []


def test_lilac_traffic_light_persists_and_appears_in_summary_without_changing_client_data(client, app):
    with app.app_context():
        customer = Client(name='Cliente excelente', business_name='Negocio excelente', country='Argentina', currency='ARS', payment_amount=12345, status='active', traffic_light='green', sale_date=date(2026, 8, 1), signup_date=date(2026, 8, 2))
        cancelled = Client(name='Excelente cancelado', business_name='Baja', country='Argentina', currency='ARS', status='cancelled', traffic_light='lilac')
        db.session.add_all([customer, cancelled])
        db.session.commit()
        customer_id = customer.id
    response = client.patch(f'/api/clients/{customer_id}', json={'traffic_light': 'lilac'})
    assert response.status_code == 200
    assert response.get_json()['data']['traffic_light'] == 'lilac'
    with app.app_context():
        db.session.remove()
        saved = db.session.get(Client, customer_id)
        assert saved.traffic_light == 'lilac'
        assert saved.name == 'Cliente excelente'
        assert saved.payment_amount == 12345
        assert saved.status == 'active'
        assert saved.sale_date == date(2026, 8, 1)
        assert saved.signup_date == date(2026, 8, 2)
    summary = client.get('/api/dashboard/summary').get_json()['data']
    assert summary['traffic_lights']['lilac'] == 1
    assert [row['id'] for row in summary['details']['traffic_lights'] if row['traffic_light'] == 'lilac'] == [customer_id]
    assert client.patch(f'/api/clients/{customer_id}', json={'traffic_light': 'invalid'}).status_code == 422
    assert client.patch(f'/api/clients/{customer_id}', json={'traffic_light': 'red'}).status_code == 200
    assert client.get('/api/dashboard/summary').get_json()['data']['traffic_lights']['lilac'] == 0


def test_clients_can_be_sorted_by_traffic_light_including_lilac(client, app):
    with app.app_context():
        db.session.add_all([Client(name=color, business_name=color, country='Argentina', currency='ARS', traffic_light=color) for color in ['lilac', 'green', 'yellow', 'red']])
        db.session.commit()
    response = client.get('/api/clients?sort_by=traffic_light&sort_dir=asc')
    assert response.status_code == 200
    assert [row['traffic_light'] for row in response.get_json()['data']['items']] == ['red', 'yellow', 'green', 'lilac']


def test_calendar_collections_have_amounts_for_both_payments_and_projections(client, app):
    with app.app_context():
        projected = Client(name='Proyectado USD', business_name='USD', signup_date=date(2098, 12, 10), next_renewal_date=date(2099, 1, 10), currency='USD', payment_amount=35, status='active')
        paid = Client(name='Pagado ARS', business_name='ARS', signup_date=date(2098, 12, 10), currency='ARS', payment_amount=100, status='active')
        overdue = Client(name='Vencido ARS', business_name='ARS', signup_date=date(2026, 1, 1), currency='ARS', payment_amount=150, status='paused')
        db.session.add_all([projected, paid, overdue])
        db.session.flush()
        db.session.add_all([
            Payment(client=paid, amount=100, currency='ARS', payment_type='monthly', due_date=date(2099, 1, 10), status='paid', paid_at=datetime(2098, 12, 30)),
            Payment(client=overdue, amount=150, currency='ARS', payment_type='monthly', due_date=date(2099, 1, 12), status='pending'),
        ])
        db.session.commit()
    response = client.get('/api/actions?view=calendar&scope=all&month=2099-01&status=pending&collections=all')
    assert response.status_code == 200
    items = [row for row in response.get_json()['data'] if row['action_type'] in ('collection_payment', 'collection_projection')]
    assert len(items) == 3
    assert len({row['id'] for row in items}) == 3
    by_name = {row['client_name']: row for row in items}
    assert by_name['Proyectado USD']['amount'] == 35
    assert by_name['Proyectado USD']['currency'] == 'USD'
    assert by_name['Pagado ARS']['amount'] == 100
    assert by_name['Pagado ARS']['status'] == 'paid'
    assert by_name['Vencido ARS']['amount'] == 150


def test_agenda_real_collections_preserve_paid_history_without_writes(client, app):
    with app.app_context():
        customer = Client(name='Pagos reales', business_name='Real', country='Argentina', currency='ARS', signup_date=date(2020, 1, 1), next_renewal_date=date(2020, 2, 1), payment_amount=99999, status='active')
        cancelled = Client(name='Cancelado pagado', business_name='Cancelado', country='Argentina', currency='USD', status='cancelled')
        archived = Client(name='Archivado', business_name='Archivo', country='Argentina', currency='ARS', archived_at=datetime(2026, 1, 1))
        no_payment = Client(name='Sin pago registrado', business_name='No proyectar', country='Argentina', currency='ARS', signup_date=date(2020, 1, 1), payment_amount=99999)
        db.session.add_all([customer, cancelled, archived, no_payment])
        db.session.flush()
        def payment(owner, amount, status, due, paid_at=None, kind='monthly'):
            return Payment(client=owner, amount=amount, currency=owner.currency, status=status, due_date=due, paid_at=paid_at, payment_type=kind)
        rows = [
            payment(customer, 100, 'paid', date(2026, 9, 5), datetime(2026, 10, 1)),
            payment(customer, 200, 'paid', date(2026, 10, 5), datetime(2026, 9, 30)),
            payment(customer, 300, 'pending', date(2026, 10, 15)),
            payment(customer, 400, 'overdue', date(2026, 9, 15)),
            payment(customer, 50, 'paid', None, datetime(2026, 10, 31, 23, 59), 'deposit'),
            payment(customer, 80, 'paid', date(2026, 11, 1), datetime(2026, 11, 1)),
            payment(customer, 30, 'partial', date(2026, 10, 20)),
            payment(cancelled, 20, 'paid', date(2026, 9, 1), datetime(2026, 10, 15)),
            payment(cancelled, 999, 'pending', date(2026, 10, 15)),
            payment(archived, 999, 'paid', date(2026, 10, 1), datetime(2026, 10, 1)),
        ]
        db.session.add_all(rows)
        db.session.commit()
        original_payments = [row.to_dict() for row in Payment.query.order_by(Payment.id).all()]
        original_clients = [(row.id, row.next_renewal_date, row.service_stage) for row in Client.query.order_by(Client.id).all()]
    response = client.get('/api/agenda/collections?month=2026-10')
    assert response.status_code == 200
    items = response.get_json()['data']
    assert len(items) == 5
    assert sum(row['amount'] for row in items if row['status'] == 'paid' and row['currency'] == 'ARS') == 1249
    assert sum(row['amount'] for row in items if row['status'] == 'paid' and row['currency'] == 'USD') == 0
    assert sum(row['amount'] for row in items if row['status'] != 'paid') == 330
    assert all(row['recorded_payment'] is True and row['projected'] is False for row in items)
    assert next(row for row in items if row['amount'] == 200)['calendar_date'] == '2026-10-05'
    assert not any(row['amount'] in (100, 20) for row in items)
    assert any(row['amount'] == 999 and row['client_name'] == 'Archivado' for row in items)
    assert next(row for row in items if row['amount'] == 50)['calendar_date'] == '2026-10-31'
    with app.app_context():
        assert [row.to_dict() for row in Payment.query.order_by(Payment.id).all()] == original_payments
        assert [(row.id, row.next_renewal_date, row.service_stage) for row in Client.query.order_by(Client.id).all()] == original_clients


@pytest.mark.parametrize('month', ['', '2026-13', 'wrong'])
def test_agenda_real_collections_reject_invalid_month(client, month):
    assert client.get(f'/api/agenda/collections?month={month}').status_code == 422


def test_agenda_monthly_billing_uses_assigned_period_and_known_billing_day(client, app):
    with app.app_context():
        customer = Client(name='Mensualidad septiembre', business_name='Periodo', country='Argentina', currency='USD', signup_date=date(2026, 8, 15), next_renewal_date=date(2026, 9, 15))
        cancelled = Client(name='Baja sin cobro válido', business_name='Baja', country='Argentina', currency='USD', status='cancelled')
        db.session.add_all([customer, cancelled])
        db.session.flush()
        db.session.add_all([
            Payment(client=customer, amount=40, currency='USD', status='paid', payment_type='monthly', due_date=date(2026, 9, 15), paid_at=datetime(2026, 10, 10)),
            Payment(client=customer, amount=20, currency='USD', status='paid', payment_type='monthly', due_date=None, period_year=2026, period_month=9, paid_at=datetime(2026, 10, 10)),
            Payment(client=cancelled, amount=999, currency='USD', status='paid', payment_type='monthly', due_date=date(2026, 9, 15), paid_at=datetime(2026, 10, 10)),
        ])
        db.session.commit()
    september = client.get('/api/agenda/collections?month=2026-09').get_json()['data']
    october = client.get('/api/agenda/collections?month=2026-10').get_json()['data']
    assert len(september) == 3
    assert sum(row['amount'] for row in september) == 1059
    assert {row['calendar_date'] for row in september} == {'2026-09-15'}
    assert october == []
    with app.app_context():
        assert Payment.query.count() == 3
        assert Payment.query.filter_by(amount=999).one().status == 'paid'


def test_dashboard_income_restores_paid_history_without_filtering_customer_status(client, app):
    with app.app_context():
        active = Client(name='Activo', business_name='Activo', country='Argentina', currency='ARS')
        cancelled = Client(name='Cancelado con pago guardado', business_name='Baja', country='Argentina', currency='ARS', status='cancelled')
        archived = Client(name='Archivado con pago guardado', business_name='Archivo', country='Argentina', currency='ARS', archived_at=datetime(2026, 9, 1))
        db.session.add_all([active, cancelled, archived])
        db.session.flush()
        for owner, amount in ((active, 100), (cancelled, 200), (archived, 300)):
            db.session.add(Payment(client=owner, amount=amount, currency='ARS', payment_type='monthly', status='paid', due_date=date(2026, 9, 15), paid_at=datetime(2026, 10, 1)))
        db.session.add(Payment(client=active, amount=50, currency='ARS', payment_type='monthly', status='paid', due_date=None, period_year=2026, period_month=9, paid_at=datetime(2026, 10, 5)))
        db.session.add(Payment(client=active, amount=999, currency='ARS', payment_type='monthly', status='pending', due_date=date(2026, 9, 15)))
        db.session.commit()
        before = [row.to_dict() for row in Payment.query.order_by(Payment.id).all()]
    september = client.get('/api/dashboard/income?month=2026-09&payment_type=all').get_json()['data']
    assert september['totals'] == {'ARS': 600, 'USD': 0}
    assert {row['client_name'] for row in september['items']} == {'Activo', 'Cancelado con pago guardado', 'Archivado con pago guardado'}
    october = client.get('/api/dashboard/income?month=2026-10&payment_type=all').get_json()['data']
    assert october['totals'] == {'ARS': 50, 'USD': 0}
    assert october['items'][0]['display_date'] == '2026-10-05'
    with app.app_context():
        assert [row.to_dict() for row in Payment.query.order_by(Payment.id).all()] == before


def test_agenda_paid_totals_keep_all_original_income_records_and_amounts(client, app):
    with app.app_context():
        customers = [
            Client(name='Activo', business_name='A', currency='ARS', status='active'),
            Client(name='Cancelado', business_name='B', currency='ARS', status='cancelled'),
            Client(name='Archivado', business_name='C', currency='ARS', archived_at=datetime(2026, 9, 1)),
        ]
        db.session.add_all(customers)
        db.session.flush()
        db.session.add_all([
            Payment(client=owner, amount=amount, currency='ARS', status='paid', payment_type='monthly', due_date=date(2026, 10, 10), paid_at=datetime(2026, 11, 1))
            for owner, amount in zip(customers, (100, 200, 300))
        ])
        db.session.add(Payment(client=customers[0], amount=-50, currency='ARS', status='paid', payment_type='discount', due_date=date(2026, 10, 10), paid_at=datetime(2026, 11, 1)))
        db.session.commit()
        before = [row.to_dict() for row in Payment.query.order_by(Payment.id).all()]
    income = client.get('/api/dashboard/income?month=2026-10&payment_type=all').get_json()['data']
    agenda = client.get('/api/agenda/collections?month=2026-10').get_json()['data']
    assert {row['payment_id'] for row in agenda if row['status'] == 'paid'} == {row['id'] for row in income['items']}
    assert sum(row['amount'] for row in agenda if row['status'] == 'paid') == income['totals']['ARS'] == 550
    with app.app_context():
        assert [row.to_dict() for row in Payment.query.order_by(Payment.id).all()] == before


def test_pending_modal_details_are_read_only_and_respect_month_type_and_client_scope(client, app):
    with app.app_context():
        active = Client(name='Ana', business_name='Ana', currency='ARS')
        cancelled = Client(name='Baja', business_name='Baja', currency='ARS', status='cancelled')
        archived = Client(name='Archivo', business_name='Archivo', currency='ARS', archived_at=datetime(2026, 10, 1))
        db.session.add_all([active, cancelled, archived])
        db.session.flush()
        db.session.add_all([
            Payment(client=active, amount=100, currency='ARS', status='pending', payment_type='monthly', due_date=date(2026, 10, 10)),
            Payment(client=active, amount=50, currency='ARS', status='overdue', payment_type='monthly', due_date=date(2026, 10, 11)),
            Payment(client=active, amount=20, currency='USD', status='partial', payment_type='monthly', due_date=date(2026, 10, 12)),
            Payment(client=active, amount=30, currency='ARS', status='pending', payment_type='extra_work', due_date=date(2026, 10, 13)),
            Payment(client=active, amount=40, currency='ARS', status='pending', payment_type='monthly', due_date=date(2026, 9, 10)),
            Payment(client=active, amount=25, currency='ARS', status='pending', payment_type='monthly', period_year=2026, period_month=10),
            Payment(client=active, amount=200, currency='ARS', status='paid', payment_type='monthly', due_date=date(2026, 10, 10), paid_at=datetime(2026, 10, 15)),
            Payment(client=cancelled, amount=300, currency='ARS', status='pending', payment_type='monthly', due_date=date(2026, 10, 10)),
            Payment(client=archived, amount=400, currency='ARS', status='partial', payment_type='monthly', due_date=date(2026, 10, 10)),
        ])
        db.session.commit()
        before = [row.to_dict() for row in Payment.query.order_by(Payment.id).all()]
    response = client.get('/api/payments/pending-details?month=2026-10&payment_type=all')
    assert response.status_code == 200
    rows = response.get_json()['data']
    assert len(rows) == 5
    assert len({row['client_id'] for row in rows}) == 1
    assert sum(row['amount'] for row in rows if row['currency'] == 'ARS') == 205
    assert sum(row['amount'] for row in rows if row['currency'] == 'USD') == 20
    assert all(row['status'] in ('pending', 'partial', 'overdue') for row in rows)
    monthly = client.get('/api/payments/pending-details?month=2026-10&payment_type=monthly').get_json()['data']
    assert len(monthly) == 4
    extras = client.get('/api/payments/pending-details?month=2026-10&payment_type=extra_work').get_json()['data']
    assert len(extras) == 1
    assert extras[0]['amount'] == 30
    history = client.get('/api/payments/pending-details?month=all&payment_type=all').get_json()['data']
    assert len(history) == 6
    with app.app_context():
        assert [row.to_dict() for row in Payment.query.order_by(Payment.id).all()] == before


def test_pending_modal_details_do_not_generate_missing_monthlies(client, app):
    with app.app_context():
        db.session.add(Client(name='Sin pago registrado', business_name='Sin proyección', currency='ARS', signup_date=date(2020, 1, 1), payment_amount=50000))
        db.session.commit()
    assert client.get('/api/payments/pending-details?month=2026-10').get_json()['data'] == []
    with app.app_context():
        assert Payment.query.count() == 0


def test_pending_modal_details_validate_filters(client):
    assert client.get('/api/payments/pending-details?month=invalid').status_code == 422
    assert client.get('/api/payments/pending-details?payment_type=invalid').status_code == 422


def test_agenda_monthly_calendar_always_uses_due_date_not_paid_date(client, app):
    with app.app_context():
        customer = Client(name='Vence el primero', business_name='Calendario', currency='ARS', signup_date=date(2026, 8, 1), next_renewal_date=date(2026, 11, 1))
        db.session.add(customer)
        db.session.flush()
        rows = [
            Payment(client=customer, amount=amount, currency='ARS', payment_type='monthly', status='paid', due_date=due, paid_at=paid)
            for amount, due, paid in [
                (10, date(2026, 10, 1), datetime(2026, 9, 20)),
                (20, date(2026, 10, 1), datetime(2026, 10, 10)),
                (30, date(2026, 10, 1), datetime(2026, 11, 10)),
                (40, date(2026, 9, 1), datetime(2026, 10, 10)),
                (50, date(2026, 11, 1), datetime(2026, 10, 10)),
                (999, None, datetime(2026, 10, 10)),
            ]
        ]
        db.session.add_all(rows)
        db.session.commit()
        before = [row.to_dict() for row in Payment.query.order_by(Payment.id).all()]
    october = client.get('/api/agenda/collections?month=2026-10').get_json()['data']
    assert {row['amount'] for row in october} == {10, 20, 30}
    assert {row['calendar_date'] for row in october} == {'2026-10-01'}
    september = client.get('/api/agenda/collections?month=2026-09').get_json()['data']
    assert {row['amount'] for row in september} == {40}
    november = client.get('/api/agenda/collections?month=2026-11').get_json()['data']
    assert {row['amount'] for row in november} == {50}
    with app.app_context():
        assert [row.to_dict() for row in Payment.query.order_by(Payment.id).all()] == before


def test_billing_day_indicator_only_counts_current_month_monthly_payments_and_never_resets_history():
    customer = Client(name='Indicador', business_name='Indicador', status='active', signup_date=date(2026, 8, 5))
    paid = Payment(amount=100, currency='ARS', payment_type='monthly', status='paid', due_date=date(2026, 10, 5), paid_at=datetime(2026, 9, 25))
    customer.payments.append(paid)
    assert customer.monthly_payment_indicator(date(2026, 10, 17))['status'] == 'paid'
    assert customer.monthly_payment_indicator(date(2026, 11, 1))['status'] == 'pending'
    assert customer.monthly_payment_indicator(date(2026, 11, 6))['status'] == 'overdue'
    assert paid.status == 'paid'
    assert paid.due_date == date(2026, 10, 5)
    assert paid.paid_at == datetime(2026, 9, 25)


def test_billing_day_indicator_ignores_deposits_extras_and_payments_for_other_months():
    customer = Client(name='Otros conceptos', business_name='Otros', status='active', signup_date=date(2026, 8, 20))
    customer.payments.extend([
        Payment(amount=50, currency='ARS', payment_type='deposit', status='paid', paid_at=datetime(2026, 10, 10)),
        Payment(amount=50, currency='ARS', payment_type='extra_work', status='paid', due_date=date(2026, 10, 10)),
        Payment(amount=100, currency='ARS', payment_type='monthly', status='paid', due_date=date(2026, 9, 20), paid_at=datetime(2026, 10, 10)),
        Payment(amount=100, currency='ARS', payment_type='monthly', status='paid', due_date=date(2026, 11, 20), paid_at=datetime(2026, 10, 10)),
    ])
    assert customer.monthly_payment_indicator(date(2026, 10, 17))['status'] == 'pending'
    assert customer.monthly_payment_indicator(date(2026, 10, 21))['status'] == 'overdue'
    assert customer.monthly_payment_indicator(date(2026, 11, 1))['status'] == 'paid'


def test_billing_day_indicator_uses_actual_due_date_and_handles_partial_and_duplicate_rows():
    customer = Client(name='Fechas', business_name='Fechas', status='active', signup_date=date(2026, 8, 1))
    customer.payments.append(Payment(amount=100, currency='ARS', payment_type='monthly', status='partial', due_date=date(2026, 10, 20)))
    assert customer.monthly_payment_indicator(date(2026, 10, 20))['status'] == 'pending'
    assert customer.monthly_payment_indicator(date(2026, 10, 21))['status'] == 'overdue'
    customer.payments.append(Payment(amount=100, currency='ARS', payment_type='monthly', status='paid', due_date=date(2026, 10, 20)))
    assert customer.monthly_payment_indicator(date(2026, 10, 21))['status'] == 'paid'


def test_billing_day_indicator_clamps_short_months_and_keeps_semáforo_independent():
    customer = Client(name='Fin de mes', business_name='Mes', status='active', signup_date=date(2026, 1, 31), traffic_light='lilac')
    indicator = customer.monthly_payment_indicator(date(2026, 2, 27))
    assert indicator == {'month': '2026-02', 'status': 'pending', 'due_date': '2026-02-28'}
    assert customer.traffic_light == 'lilac'
    customer.status = 'cancelled'
    assert customer.monthly_payment_indicator(date(2026, 2, 27))['status'] == 'not_applicable'


def test_vps_removal_flag_persists_and_validates(client):
    response = client.post('/api/clients', json={
        'name': 'Baja VPS', 'business_name': 'Negocio', 'sale_date': '2026-01-01',
        'signup_date': '2026-01-01', 'country': 'Argentina', 'currency': 'ARS',
        'status': 'cancelled',
    })
    customer = response.get_json()['data']
    url = f"/api/clients/{customer['id']}"
    assert customer['vps_removed'] is False
    assert client.patch(url, json={'vps_removed': True}).status_code == 200
    items = client.get('/api/clients?status=cancelled').get_json()['data']['items']
    assert next(item for item in items if item['id'] == customer['id'])['vps_removed'] is True
    assert client.patch(url, json={'vps_removed': 'false'}).status_code == 422
    assert client.get(url).get_json()['data']['vps_removed'] is True
    assert client.patch(url, json={'vps_removed': False}).get_json()['data']['vps_removed'] is False


def test_sales_conversations_list_uses_existing_process_and_live_status(client):
    def create(name, status):
        return client.post('/api/clients', json={
            'name': name, 'business_name': name, 'sale_date': '2026-01-01',
            'signup_date': '2026-01-01', 'country': 'Argentina', 'currency': 'ARS', 'status': status,
        }).get_json()['data']
    active = create('Venta activa', 'active')
    cancelled = create('Venta cancelada', 'cancelled')
    lead = create('Prospecto', 'lead')
    url = f"/api/clients/{cancelled['id']}/sales-process"
    assert client.put(url, json={'content': '__RICH_TEXT__<strong>Hola</strong><br>Venta'}).status_code == 200
    items = {item['id']: item for item in client.get('/api/sales-conversations').get_json()['data']}
    assert lead['id'] not in items
    assert items[active['id']]['has_conversation'] is False
    assert items[active['id']]['sale_date'] == '2026-01-01'
    assert items[active['id']]['signup_date'] == '2026-01-01'
    pending = create('Venta sin alta', 'no_signup')
    pending_items = {item['id']: item for item in client.get('/api/sales-conversations').get_json()['data']}
    assert pending_items[pending['id']]['sale_date'] == '2026-01-01'
    assert pending_items[pending['id']]['signup_date'] is None
    assert items[cancelled['id']]['has_conversation'] is True
    assert items[cancelled['id']]['status'] == 'cancelled'
    assert client.get(url).get_json()['data']['content'].endswith('<strong>Hola</strong><br>Venta')
    client.put(url, json={'content': '__RICH_TEXT__<div><br></div>'})
    items = {item['id']: item for item in client.get('/api/sales-conversations').get_json()['data']}
    assert items[cancelled['id']]['has_conversation'] is False
    client.delete(f"/api/clients/{cancelled['id']}")
    assert cancelled['id'] not in [item['id'] for item in client.get('/api/sales-conversations').get_json()['data']]


def test_purple_traffic_light_is_saved_counted_and_sorted(client, app):
    with app.app_context():
        customer = Client(name="Baja directa", business_name="Negocio", country="Argentina", currency="ARS", status="active", traffic_light="red")
        db.session.add(customer)
        db.session.commit()
        customer_id = customer.id
    response = client.patch(f"/api/clients/{customer_id}", json={"traffic_light": "purple"})
    assert response.status_code == 200
    assert response.get_json()["data"]["status"] == "active"
    assert response.get_json()["data"]["traffic_light"] == "purple"
    summary = client.get("/api/dashboard/summary").get_json()["data"]
    assert summary["traffic_lights"]["purple"] == 1
    assert any(row["id"] == customer_id and row["traffic_light"] == "purple" for row in summary["details"]["traffic_lights"])
    rows = client.get("/api/clients?sort_by=traffic_light&sort_dir=asc").get_json()["data"]["items"]
    assert rows[0]["id"] == customer_id
