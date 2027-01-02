"""Shared, narrowly scoped record of contacts already contacted by the team."""
import difflib
import csv
import io
import re
import unicodedata
import zipfile
import xml.etree.ElementTree as ET
from calendar import monthrange
from datetime import date, datetime, time, timedelta, timezone
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

from flask import Blueprint, g, jsonify, request
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from models import ContactPeriodReset, HiddenContactActivityDay, LeadFollowup, SharedContact, SharedContactCounterReset, User, db

shared_contacts = Blueprint("shared_contacts", __name__)

FOLLOWUP_STATUSES = {"interesado", "demo", "mas_tarde", "pendiente"}


def followup_fields(row):
    return {"id": row.id, "platform": row.platform, "name": row.name, "status": row.status,
            "comment": row.comment, "contact_date": row.contact_date.isoformat(), "followup_date": row.followup_date.isoformat() if row.followup_date else None,
            "created_at": row.created_at.isoformat() + "Z", "created_by": row.creator_name}


@shared_contacts.get("/followups")
def list_followups():
    statement = select(LeadFollowup, User.name.label("creator_name")).join(User, User.id == LeadFollowup.created_by).where(LeadFollowup.owner_id == g.crm_workspace_owner_id).order_by(LeadFollowup.created_at.desc())
    with db.engine.connect() as connection:
        rows = connection.execute(statement).all()
    return jsonify({"data": [followup_fields(row) for row in rows]})


@shared_contacts.delete("/followups/<int:followup_id>")
def delete_followup(followup_id):
    with db.engine.begin() as connection:
        result = connection.execute(LeadFollowup.__table__.delete().where(
            LeadFollowup.id == followup_id, LeadFollowup.owner_id == g.crm_workspace_owner_id))
        if not result.rowcount:
            return fail("Seguimiento no encontrado.", 404)
    return jsonify({"data": {"deleted": True}})


@shared_contacts.route("/followups", methods=["POST"])
@shared_contacts.route("/followups/<int:followup_id>", methods=["PUT"])
def save_followup(followup_id=None):
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return fail("Ingresá datos válidos.", 422)
    try:
        name, normalized = normalize_contact(data.get("platform"), data.get("name"))
        status = data.get("status")
        comment = data.get("comment")
        if status not in FOLLOWUP_STATUSES or not isinstance(comment, str) or not comment.strip() or len(comment) > 5000:
            raise ValueError("Elegí un estado y escribí un comentario de hasta 5000 caracteres.")
        followup_date = date.fromisoformat(data["followup_date"]) if data.get("followup_date") else None
        contact_date = date.fromisoformat(data["contact_date"]) if data.get("contact_date") else datetime.now(ZoneInfo("America/Argentina/Cordoba")).date()
    except (ValueError, TypeError) as exc:
        return fail(str(exc) if str(exc) else "Fecha inválida.", 422)
    values = dict(platform=data["platform"], name=name, status=status, comment=comment.strip(), contact_date=contact_date, followup_date=followup_date)
    with db.engine.begin() as connection:
        if followup_id is None:
            insert = pg_insert if db.engine.dialect.name == "postgresql" else sqlite_insert
            contact = insert(SharedContact).values(platform=data["platform"], name=name, normalized=normalized, created_by=g.crm_user_id, created_at=datetime.utcnow(), source="manual").on_conflict_do_nothing(index_elements=["platform", "normalized"])
            connection.execute(contact)
            connection.execute(LeadFollowup.__table__.insert().values(**values, owner_id=g.crm_workspace_owner_id, created_by=g.crm_user_id, created_at=datetime.utcnow()))
        else:
            result = connection.execute(LeadFollowup.__table__.update().where(LeadFollowup.id == followup_id, LeadFollowup.owner_id == g.crm_workspace_owner_id).values(status=status, comment=comment.strip(), contact_date=contact_date, followup_date=followup_date, recontacted=True, updated_at=datetime.utcnow()))
            if not result.rowcount:
                return fail("Seguimiento no encontrado.", 404)
        connection.execute(HiddenContactActivityDay.__table__.update().where(
            HiddenContactActivityDay.user_id == g.crm_workspace_owner_id,
            HiddenContactActivityDay.day == contact_date).values(hidden=False))
    return jsonify({"data": {"saved": True}}), 201 if followup_id is None else 200


def fail(message, status=400):
    return jsonify({"error": {"message": message}}), status


def normalize_contact(platform, value):
    if platform not in ("instagram", "facebook") or not isinstance(value, str):
        raise ValueError("Elegí una red y escribí un nombre válido.")
    value = " ".join(unicodedata.normalize("NFKC", value).split())
    if platform == "instagram":
        if value.lower().startswith(("http://", "https://")):
            url = urlparse(value)
            if (url.hostname or "").lower() not in ("instagram.com", "www.instagram.com"):
                raise ValueError("Ingresá un usuario o enlace válido de Instagram.")
            value = url.path.strip("/").split("/")[0]
        value = value.lstrip("@").strip()
        if not re.fullmatch(r"[A-Za-z0-9._]{2,30}", value):
            raise ValueError("Ingresá un usuario de Instagram de al menos 2 caracteres, sin espacios.")
        return value, value.casefold()
    if len(value) < 2 or len(value) > 160 or any(ord(char) < 32 for char in value):
        raise ValueError("Ingresá un nombre de Facebook de entre 2 y 160 caracteres.")
    normalized = "".join(char for char in unicodedata.normalize("NFKD", value.casefold()) if not unicodedata.combining(char))
    if len(normalized) > 160:
        raise ValueError("El nombre de Facebook es demasiado largo.")
    return value, normalized


def fields(row):
    return {"id": row.id, "platform": row.platform, "name": row.name, "created_at": row.created_at.isoformat() if row.created_at else None}


def activity_days(first, last, mode):
    zone = ZoneInfo("America/Argentina/Cordoba")
    start = datetime.combine(first, time.min, tzinfo=zone).astimezone(timezone.utc).replace(tzinfo=None)
    end = datetime.combine(last + timedelta(days=1), time.min, tzinfo=zone).astimezone(timezone.utc).replace(tzinfo=None)
    with db.engine.connect() as connection:
        states = {row.day: row for row in connection.execute(select(HiddenContactActivityDay.day, HiddenContactActivityDay.reset_at, HiddenContactActivityDay.hidden).where(
            HiddenContactActivityDay.user_id == g.crm_workspace_owner_id, HiddenContactActivityDay.day >= first, HiddenContactActivityDay.day <= last)).all()} if mode == "contactados" else {}
        field = LeadFollowup.contact_date if mode == "contactados" else LeadFollowup.followup_date
        followups = connection.execute(select(LeadFollowup.platform, LeadFollowup.name, field, LeadFollowup.updated_at).where(
            LeadFollowup.owner_id == g.crm_workspace_owner_id, field >= first, field <= last)).all()
        contacts = connection.execute(select(SharedContact.platform, SharedContact.normalized, SharedContact.created_at).where(
            SharedContact.created_by == g.crm_workspace_owner_id, SharedContact.source == "manual",
            SharedContact.created_at >= start, SharedContact.created_at < end)).all() if mode == "contactados" else []
    results = {}
    for platform, normalized, timestamp in contacts:
        local_day = timestamp.replace(tzinfo=timezone.utc).astimezone(zone).date()
        if local_day in states and states[local_day].reset_at and timestamp <= states[local_day].reset_at:
            continue
        results.setdefault(local_day, set()).add((platform, normalized))
    for platform, name, local_day, updated_at in followups:
        if local_day in states and states[local_day].reset_at and updated_at <= states[local_day].reset_at:
            continue
        _, normalized = normalize_contact(platform, name)
        results.setdefault(local_day, set()).add((platform, normalized))
    return [{"date": local_day.isoformat(), "count": len(entries), "hidden": states[local_day].hidden if local_day in states else False}
            for local_day, entries in sorted(results.items())]


@shared_contacts.get("/activity-calendar")
def activity_calendar():
    month = request.args.get("month", "")
    try:
        if not re.fullmatch(r"\d{4}-\d{2}", month):
            raise ValueError()
        year, number = map(int, month.split("-"))
        first = date(year, number, 1)
        last = date(year, number, monthrange(year, number)[1])
        if last == date.max:
            raise ValueError()
    except ValueError:
        return fail("El mes no es válido.", 422)
    mode = request.args.get("mode", "contactados")
    if mode not in ("contactados", "recontactos"):
        return fail("El tipo de actividad no es válido.", 422)
    return jsonify({"data": {"days": activity_days(first, last, mode)}})


@shared_contacts.get("/activity-summary")
def activity_summary():
    week, month = request.args.get("week"), request.args.get("month")
    try:
        if bool(week) == bool(month):
            raise ValueError()
        if week:
            if not re.fullmatch(r"\d{4}-W\d{2}", week):
                raise ValueError()
            year, number = map(int, week.split("-W"))
            first, last = date.fromisocalendar(year, number, 1), date.fromisocalendar(year, number, 7)
        else:
            if not re.fullmatch(r"\d{4}-\d{2}", month):
                raise ValueError()
            year, number = map(int, month.split("-"))
            first, last = date(year, number, 1), date(year, number, monthrange(year, number)[1])
        if last == date.max:
            raise ValueError()
    except (ValueError, OverflowError):
        return fail("El período no es válido.", 422)
    mode = request.args.get("mode", "contactados")
    if mode not in ("contactados", "recontactos"):
        return fail("El tipo de actividad no es válido.", 422)
    total = sum(day["count"] for day in activity_days(first, last, mode))
    return jsonify({"data": {"total": total, "start": first.isoformat(), "end": last.isoformat()}})


@shared_contacts.put("/activity-calendar/<day>")
def set_activity_day(day):
    try:
        selected = date.fromisoformat(day)
        if selected.isoformat() != day:
            raise ValueError()
    except ValueError:
        return fail("La fecha no es válida.", 422)
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or not isinstance(data.get("hidden"), bool):
        return fail("Indicá si querés ocultar la marca.", 422)
    with db.engine.begin() as connection:
        insert = pg_insert if db.engine.dialect.name == "postgresql" else sqlite_insert
        statement = insert(HiddenContactActivityDay).values(user_id=g.crm_workspace_owner_id, day=selected, hidden=data["hidden"])
        connection.execute(statement.on_conflict_do_update(index_elements=["user_id", "day"], set_={"hidden": data["hidden"]}))
    return jsonify({"data": {"hidden": data["hidden"]}})


@shared_contacts.post("/activity-calendar/<day>/reset")
def reset_activity_day(day):
    try:
        selected = date.fromisoformat(day)
        if selected.isoformat() != day:
            raise ValueError()
    except ValueError:
        return fail("La fecha no es válida.", 422)
    reset_at = datetime.utcnow()
    insert = pg_insert if db.engine.dialect.name == "postgresql" else sqlite_insert
    statement = insert(HiddenContactActivityDay).values(user_id=g.crm_workspace_owner_id, day=selected, reset_at=reset_at, hidden=False)
    statement = statement.on_conflict_do_update(index_elements=["user_id", "day"], set_={"reset_at": reset_at, "hidden": False})
    with db.engine.begin() as connection:
        connection.execute(statement)
    return jsonify({"data": {"reset": True}})


@shared_contacts.get("/counts")
def counts():
    local_day = datetime.now(ZoneInfo("America/Argentina/Cordoba")).date()
    selected_date = request.args.get("date")
    week = request.args.get("week")
    month = request.args.get("month")
    last_day = local_day
    if selected_date or week or month:
        if not getattr(g, "crm_user_is_admin", False):
            return fail("No tenés permiso para consultar el historial.", 403)
        try:
            if sum(bool(value) for value in (selected_date, week, month)) != 1:
                raise ValueError()
            if week:
                if not re.fullmatch(r"\d{4}-W\d{2}", week):
                    raise ValueError()
                year, number = map(int, week.split("-W"))
                local_day = date.fromisocalendar(year, number, 1)
                last_day = date.fromisocalendar(year, number, 7)
            elif month:
                if not re.fullmatch(r"\d{4}-\d{2}", month):
                    raise ValueError()
                year, number = map(int, month.split("-"))
                local_day = date(year, number, 1)
                last_day = date(year, number, monthrange(year, number)[1])
            else:
                local_day = date.fromisoformat(selected_date)
                last_day = local_day
            if last_day == date.max:
                raise ValueError()
        except (ValueError, OverflowError):
            return fail("La fecha no es válida.", 422)
    start = datetime.combine(local_day, time.min, tzinfo=ZoneInfo("America/Argentina/Cordoba"))
    start = start.astimezone(timezone.utc).replace(tzinfo=None)
    end = datetime.combine(last_day + timedelta(days=1), time.min, tzinfo=ZoneInfo("America/Argentina/Cordoba")).astimezone(timezone.utc).replace(tzinfo=None)
    with db.engine.connect() as connection:
        if not getattr(g, "crm_user_is_admin", False):
            reset = connection.execute(select(SharedContactCounterReset.reset_at).where(SharedContactCounterReset.user_id == g.crm_user_id)).scalar_one_or_none()
            if reset and reset > start:
                start = reset
            rows = connection.execute(select(SharedContact.platform, func.count()).where(
                SharedContact.created_by == g.crm_user_id, SharedContact.source == "manual",
                SharedContact.created_at >= start, SharedContact.created_at < end,
            ).group_by(SharedContact.platform)).all()
            today = {"instagram": 0, "facebook": 0}
            today.update({platform: count for platform, count in rows if platform in today})
            return jsonify({"data": {"today": today}})
        rows = connection.execute(select(SharedContact.platform, func.count()).group_by(SharedContact.platform)).all()
        users = connection.execute(select(User.id, User.name).where(User.is_active.is_(True)).order_by(User.name)).all()
        daily_rows = connection.execute(select(User.id, User.name, SharedContact.platform, SharedContact.created_at)
            .join(SharedContact, SharedContact.created_by == User.id)
            .where(SharedContact.source == "manual", SharedContact.created_at >= start, SharedContact.created_at < end)
            .order_by(User.name)).all()
        resets = connection.execute(select(ContactPeriodReset.user_id, ContactPeriodReset.start_date, ContactPeriodReset.end_date, ContactPeriodReset.reset_at).where(
            ContactPeriodReset.start_date <= last_day, ContactPeriodReset.end_date >= local_day)).all()
    totals = {"instagram": 0, "facebook": 0}
    totals.update({platform: count for platform, count in rows if platform in totals})
    people = {user.id: {"id": user.id, "name": user.name, "instagram": 0, "facebook": 0} for user in users}
    for user_id, name, platform, created_at in daily_rows:
        contact_day = created_at.replace(tzinfo=timezone.utc).astimezone(ZoneInfo("America/Argentina/Cordoba")).date()
        if any(row.user_id == user_id and row.start_date <= contact_day <= row.end_date and created_at <= row.reset_at for row in resets):
            continue
        if platform in totals:
            person = people.setdefault(user_id, {"id": user_id, "name": name, "instagram": 0, "facebook": 0})
            person[platform] += 1
    return jsonify({"data": {"totals": totals, "today_by_user": list(people.values()), "period_start": local_day.isoformat(), "period_end": last_day.isoformat()}})


@shared_contacts.route("/counts/period-reset", methods=["POST", "DELETE"])
def period_reset():
    if not getattr(g, "crm_user_is_admin", False):
        return fail("Solo el administrador puede modificar estos totales.", 403)
    data = request.get_json(silent=True)
    try:
        if not isinstance(data, dict) or isinstance(data.get("user_id"), bool) or not isinstance(data.get("user_id"), int):
            raise ValueError()
        start = date.fromisoformat(data["start"])
        end = date.fromisoformat(data["end"])
        if start > end or (end - start).days > 365:
            raise ValueError()
    except (ValueError, TypeError, KeyError):
        return fail("Elegí un usuario y un período válidos.", 422)
    with db.engine.begin() as connection:
        if not connection.execute(select(User.id).where(User.id == data["user_id"], User.is_active.is_(True))).first():
            return fail("Usuario no encontrado.", 404)
        condition = (ContactPeriodReset.user_id == data["user_id"], ContactPeriodReset.start_date == start, ContactPeriodReset.end_date == end)
        if request.method == "DELETE":
            result = connection.execute(ContactPeriodReset.__table__.delete().where(*condition))
            if not result.rowcount:
                return fail("No hay un reinicio para recuperar en ese período.", 404)
        else:
            insert = pg_insert if db.engine.dialect.name == "postgresql" else sqlite_insert
            reset_at = datetime.utcnow()
            statement = insert(ContactPeriodReset).values(user_id=data["user_id"], start_date=start, end_date=end, reset_at=reset_at)
            connection.execute(statement.on_conflict_do_update(index_elements=["user_id", "start_date", "end_date"], set_={"reset_at": reset_at}))
    return jsonify({"data": {"saved": True}})


@shared_contacts.post("/counts/reset")
def reset_counts():
    if getattr(g, "crm_user_is_admin", False):
        return fail("Esta opción es para vendedores.", 403)
    insert = pg_insert if db.engine.dialect.name == "postgresql" else sqlite_insert if db.engine.dialect.name == "sqlite" else None
    if insert is None:
        return fail("La base de datos no admite esta operación.", 500)
    reset_at = datetime.utcnow()
    statement = insert(SharedContactCounterReset).values(user_id=g.crm_user_id, reset_at=reset_at)
    statement = statement.on_conflict_do_update(index_elements=["user_id"], set_={"reset_at": reset_at})
    with db.engine.begin() as connection:
        connection.execute(statement)
    return jsonify({"data": {"reset": True}})


@shared_contacts.get("/search")
def search():
    try:
        _, normalized = normalize_contact(request.args.get("platform"), request.args.get("q"))
    except ValueError as exc:
        return fail(str(exc), 422)
    platform = request.args.get("platform")
    statement = select(SharedContact.id, SharedContact.platform, SharedContact.name,
                       SharedContact.normalized, SharedContact.created_at).where(SharedContact.platform == platform)
    # The shared list lives in the primary database, never in a seller workspace.
    with db.engine.connect() as connection:
        rows = connection.execute(statement).all()
    exact = next((row for row in rows if row.normalized == normalized), None)
    similar = []
    if len(normalized) >= 3:
        for row in rows:
            if row.normalized == normalized:
                continue
            score = difflib.SequenceMatcher(None, normalized, row.normalized).ratio()
            if score >= 0.8:
                similar.append((score, row))
    similar.sort(key=lambda item: (-item[0], item[1].name.casefold()))
    return jsonify({"data": {"exact": fields(exact) if exact else None,
                              "similar": [fields(row) for _, row in similar[:10]]}})


@shared_contacts.post("")
def add_contact():
    if not getattr(g, "crm_user_id", None):
        return fail("Sesión inválida.", 401)
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return fail("Ingresá un contacto válido.", 422)
    platform = data.get("platform")
    try:
        name, normalized = normalize_contact(platform, data.get("name"))
    except ValueError as exc:
        return fail(str(exc), 422)
    try:
        with db.engine.begin() as connection:
            row = connection.execute(SharedContact.__table__.insert().values(
                platform=platform, name=name, normalized=normalized, created_by=g.crm_user_id,
                created_at=datetime.utcnow(), source="manual",
            ).returning(SharedContact.id, SharedContact.platform, SharedContact.name, SharedContact.created_at)).first()
    except IntegrityError:
        return fail("Este contacto ya fue registrado por alguien del equipo.", 409)
    return jsonify({"data": fields(row)}), 201


def ods_rows(raw, requested_sheet):
    table_ns = "urn:oasis:names:tc:opendocument:xmlns:table:1.0"
    text_ns = "urn:oasis:names:tc:opendocument:xmlns:text:1.0"
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        entries = archive.infolist()
        if len(entries) > 1000 or sum(entry.file_size for entry in entries) > 40 * 1024 * 1024 or any(entry.flag_bits & 1 for entry in entries):
            raise ValueError("El archivo es demasiado grande o está protegido.")
        content = archive.read("content.xml")
    if b"<!DOCTYPE" in content.upper() or b"<!ENTITY" in content.upper():
        raise ValueError("El archivo contiene contenido no admitido.")
    root = ET.fromstring(content)
    tables = root.findall(f".//{{{table_ns}}}table")
    sheets = [table.get(f"{{{table_ns}}}name", "") for table in tables]
    selected = requested_sheet or (sheets[0] if sheets else "")
    if selected not in sheets:
        raise ValueError("La hoja elegida no existe en el archivo.")
    table = tables[sheets.index(selected)]

    def rows():
        for row in table.iter(f"{{{table_ns}}}table-row"):
            values = []
            for cell in row:
                if cell.tag not in (f"{{{table_ns}}}table-cell", f"{{{table_ns}}}covered-table-cell"):
                    continue
                paragraphs = cell.findall(f".//{{{text_ns}}}p")
                value = " ".join("".join(p.itertext()) for p in paragraphs)
                repeated = int(cell.get(f"{{{table_ns}}}number-columns-repeated", "1"))
                if repeated < 1 or len(values) + repeated > 20000:
                    if not value:
                        break
                    raise ValueError("La hoja tiene demasiadas columnas.")
                values.extend([value] * repeated)
            repeated = int(row.get(f"{{{table_ns}}}number-rows-repeated", "1"))
            if repeated < 1:
                raise ValueError("La hoja contiene filas inválidas.")
            if not any(values) and repeated > 1:
                continue
            if repeated > 20001:
                raise ValueError("El archivo supera el límite de 20.000 filas por importación.")
            for _ in range(repeated):
                yield values
    return sheets, selected, iter(rows())


def read_import():
    if request.content_length and request.content_length > 9 * 1024 * 1024:
        raise ValueError("El archivo supera el límite de 8 MB.")
    upload = request.files.get("file")
    platform = request.form.get("platform")
    if platform not in ("instagram", "facebook") or not upload or not upload.filename:
        raise ValueError("Elegí una red y un archivo Excel, ODS o CSV.")
    raw = upload.stream.read(8 * 1024 * 1024 + 1)
    if len(raw) > 8 * 1024 * 1024:
        raise ValueError("El archivo supera el límite de 8 MB.")
    filename = upload.filename.lower()
    sheets = []
    selected_sheet = ""
    workbook = None
    try:
        if filename.endswith(".xlsx"):
            try:
                from openpyxl import load_workbook
            except ImportError:
                raise ValueError("Falta instalar el lector de Excel en el servidor.") from None
            with zipfile.ZipFile(io.BytesIO(raw)) as archive:
                entries = archive.infolist()
                if len(entries) > 1000 or sum(entry.file_size for entry in entries) > 40 * 1024 * 1024 or any(entry.flag_bits & 1 for entry in entries):
                    raise ValueError("El Excel es demasiado grande o está protegido.")
            workbook = load_workbook(io.BytesIO(raw), read_only=True, data_only=True, keep_links=False)
            sheets = workbook.sheetnames
            selected_sheet = request.form.get("sheet") or (sheets[0] if sheets else "")
            if selected_sheet not in sheets:
                raise ValueError("La hoja elegida no existe en el archivo.")
            rows = workbook[selected_sheet].iter_rows(values_only=True)
        elif filename.endswith(".ods"):
            sheets, selected_sheet, rows = ods_rows(raw, request.form.get("sheet"))
        elif filename.endswith(".csv"):
            try:
                content = raw.decode("utf-8-sig")
            except UnicodeDecodeError:
                raise ValueError("Guardá el CSV con codificación UTF-8.") from None
            try:
                dialect = csv.Sniffer().sniff(content[:4096], delimiters=",;\t")
            except csv.Error:
                dialect = csv.excel
            rows = csv.reader(io.StringIO(content), dialect)
        else:
            raise ValueError("Usá un archivo .xlsx, .ods o .csv. Para .xls, guardalo primero como .ods o .xlsx.")

        header = next(rows, None)
        if header is None:
            raise ValueError("El archivo está vacío.")
        columns = [index for index, cell in enumerate(header) if str(cell or "").strip().casefold() == "cuenta"]
        if len(columns) != 1:
            raise ValueError("La primera fila debe tener una sola columna llamada CUENTA.")
        column = columns[0]
        excluded = {" ".join(line.split()).casefold() for line in request.form.get("exclude", "").splitlines() if line.strip()}
        if len(excluded) > 200:
            raise ValueError("Ingresá hasta 200 marcadores para ignorar.")
        contacts, seen = [], set()
        skipped, invalid, duplicates = 0, [], 0
        for number, row in enumerate(rows, 2):
            if number > 20001:
                raise ValueError("El archivo supera el límite de 20.000 filas por importación.")
            value = str(row[column]).strip() if column < len(row) and row[column] is not None else ""
            if len(value) <= 1 or " ".join(value.split()).casefold() in excluded:
                skipped += 1
                continue
            try:
                name, normalized = normalize_contact(platform, value)
            except ValueError:
                invalid.append({"row": number, "value": value[:160]})
                continue
            if normalized in seen:
                duplicates += 1
                continue
            seen.add(normalized)
            contacts.append({"name": name, "normalized": normalized})
        return platform, contacts, {"sheets": sheets, "sheet": selected_sheet, "skipped": skipped,
                                     "invalid": invalid[:20], "invalid_count": len(invalid), "file_duplicates": duplicates}
    except ValueError:
        raise
    except Exception:
        raise ValueError("No se pudo leer el archivo. Revisá que no esté dañado.") from None
    finally:
        if workbook is not None:
            workbook.close()


@shared_contacts.post("/import/preview")
def import_preview():
    if not getattr(g, "crm_user_is_admin", False):
        return fail("No tenés permiso para importar contactos.", 403)
    try:
        platform, contacts, report = read_import()
    except ValueError as exc:
        return fail(str(exc), 422)
    with db.engine.connect() as connection:
        existing = set(connection.execute(select(SharedContact.normalized).where(SharedContact.platform == platform)).scalars())
    new = [contact for contact in contacts if contact["normalized"] not in existing]
    short = [item["name"] for item in new if len(item["name"]) <= 3]
    report.update({"total_valid": len(contacts), "already_registered": len(contacts) - len(new),
                   "new_count": len(new), "examples": [item["name"] for item in new[:20]],
                   "names": [item["name"] for item in new],
                   "short_count": len(short), "short_examples": short[:20]})
    return jsonify({"data": report})


@shared_contacts.post("/import")
def import_contacts():
    if not getattr(g, "crm_user_is_admin", False):
        return fail("No tenés permiso para importar contactos.", 403)
    try:
        platform, contacts, report = read_import()
    except ValueError as exc:
        return fail(str(exc), 422)
    insert = pg_insert if db.engine.dialect.name == "postgresql" else sqlite_insert if db.engine.dialect.name == "sqlite" else None
    if insert is None:
        return fail("La base de datos no admite este tipo de importación.", 500)
    inserted = 0
    with db.engine.begin() as connection:
        for offset in range(0, len(contacts), 300):
            batch = [{"platform": platform, **item, "created_by": g.crm_user_id,
                      "created_at": datetime.utcnow(), "source": "import"} for item in contacts[offset:offset + 300]]
            statement = insert(SharedContact).values(batch).on_conflict_do_nothing(index_elements=["platform", "normalized"])
            inserted += connection.execute(statement).rowcount
    return jsonify({"data": {"inserted": inserted, "already_registered": len(contacts) - inserted,
                              "skipped": report["skipped"], "invalid_count": report["invalid_count"],
                              "file_duplicates": report["file_duplicates"]}})
