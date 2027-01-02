import os
import json
from datetime import timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import click
from dotenv import load_dotenv
from flask import Flask, abort, g, jsonify, request, send_from_directory
from flask_bcrypt import Bcrypt
from flask_cors import CORS
from flask_jwt_extended import JWTManager, get_jwt_identity, verify_jwt_in_request
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import make_url

from models import LeadFollowup, User, db
from auth import auth, users
from routes import api
from shared_contacts import shared_contacts

bcrypt = Bcrypt()
jwt = JWTManager()


def create_app(test_config=None):
    load_dotenv()
    frontend_folder = os.getenv("STATIC_FOLDER")
    jwt_secret = (
        test_config.get("JWT_SECRET_KEY")
        if test_config and test_config.get("JWT_SECRET_KEY")
        else os.getenv("JWT_SECRET_KEY")
    )
    if not jwt_secret:
        raise RuntimeError("Falta JWT_SECRET_KEY en el archivo .env")
    database_uri = (
        test_config.get("SQLALCHEMY_DATABASE_URI")
        if test_config
        else os.getenv("SQLALCHEMY_DATABASE_URI")
    )
    if not database_uri:
        raise RuntimeError("Falta SQLALCHEMY_DATABASE_URI en el archivo .env")

    app = Flask(__name__, instance_relative_config=True, static_folder=None)
    os.makedirs(app.instance_path, exist_ok=True)
    app.config.update(
        SQLALCHEMY_DATABASE_URI=database_uri,
        SQLALCHEMY_TRACK_MODIFICATIONS=False,
        JSON_SORT_KEYS=False,
        JWT_SECRET_KEY=jwt_secret,
    )
    if test_config:
        app.config.update(test_config)
    shared_sales_emails = app.config.get("CRM_SHARED_SALES_EMAILS", os.getenv("CRM_SHARED_SALES_EMAILS", "aureliano@crm.com"))
    app.config["CRM_SHARED_SALES_EMAILS"] = {email.strip().lower() for email in shared_sales_emails.split(",") if email.strip()}

    db.init_app(app)
    bcrypt.init_app(app)
    jwt.init_app(app)
    CORS(app)
    app.register_blueprint(api, url_prefix="/api")
    app.register_blueprint(auth, url_prefix="/auth")
    app.register_blueprint(users, url_prefix="/user")
    app.register_blueprint(shared_contacts, url_prefix="/api/shared-contacts")

    # The existing database remains the administrator's workspace and the
    # authentication database. Each seller uses a separate, explicitly
    # provisioned database; never fall back to the administrator's database.
    raw_workspaces = app.config.get("CRM_SELLER_DATABASES", os.getenv("CRM_SELLER_DATABASES", "{}"))
    try:
        workspaces = json.loads(raw_workspaces) if isinstance(raw_workspaces, str) else raw_workspaces
        if not isinstance(workspaces, dict):
            raise ValueError("se esperaba un objeto")
        workspaces = {str(email).strip().lower(): str(uri) for email, uri in workspaces.items()}
    except (TypeError, ValueError) as exc:
        raise RuntimeError("CRM_SELLER_DATABASES debe ser un objeto JSON válido") from exc

    def database_identity(uri):
        url = make_url(uri)
        if url.drivername.startswith("sqlite"):
            if not url.database or url.database == ":memory:":
                return ("sqlite-memory", uri)
            path = Path(url.database)
            if not path.is_absolute():
                path = Path(app.instance_path) / path
            return ("sqlite", str(path.resolve()))
        if url.drivername.startswith("postgresql") and url.database:
            # Reject equal database names even with different host aliases.
            return ("postgresql", url.database)
        raise RuntimeError("Las bases de vendedores deben ser SQLite o PostgreSQL")

    primary_identity = database_identity(database_uri)
    identities = {primary_identity}
    workspace_engines = {}
    for email, uri in workspaces.items():
        identity = database_identity(uri)
        if identity in identities or identity[0] == "sqlite-memory":
            raise RuntimeError("Cada vendedor necesita una base propia distinta de la base principal")
        identities.add(identity)
        url = make_url(uri)
        if identity[0] == "sqlite":
            url = url.set(database=identity[1])
        workspace_engines[email] = create_engine(url, pool_pre_ping=True)
    app.extensions["crm_workspace_engines"] = workspace_engines

    @app.before_request
    def protect_crm_api():
        if (
            request.path.startswith("/api/")
            and request.path != "/api/health"
            and request.method != "OPTIONS"
            and not app.config.get("AUTH_DISABLED", False)
        ):
            verify_jwt_in_request()
            try:
                user = db.session.get(User, int(get_jwt_identity()))
            except (ValueError, TypeError):
                return jsonify({"error": "Sesión inválida"}), 401
            if not user or not user.is_active:
                return jsonify({"error": "Usuario inactivo o inexistente"}), 401
            g.crm_user_is_admin = bool(user.is_admin)
            g.crm_user_email = user.email.strip().lower()
            g.crm_user_id = user.id
            requested = request.headers.get("X-CRM-Workspace")
            if requested:
                if not user.is_admin:
                    return jsonify({"error": "No tenés acceso a otros espacios"}), 403
                if not requested.isdecimal():
                    return jsonify({"error": "Espacio inválido"}), 400
                selected = db.session.get(User, int(requested))
                if not selected or not selected.is_active or selected.is_admin:
                    return jsonify({"error": "Espacio no disponible"}), 404
            else:
                selected = user
            g.crm_workspace_owner_id = selected.id
            if not selected.is_admin:
                engine = workspace_engines.get(selected.email.strip().lower())
                if engine is None:
                    return jsonify({"error": "Espacio del vendedor no configurado"}), 503
                g.crm_workspace_engine = engine

    @app.get("/api/workspaces")
    def list_workspaces():
        # Only administrators can discover other accounts.
        if app.config.get("AUTH_DISABLED", False):
            return jsonify({"data": []})
        # This endpoint must always query the authentication database.
        if getattr(g, "crm_workspace_engine", None) is not None:
            return jsonify({"error": "Acceso denegado"}), 403
        user = db.session.get(User, int(get_jwt_identity()))
        if not user or not user.is_admin:
            return jsonify({"error": "Acceso denegado"}), 403
        sellers = User.query.filter_by(is_admin=False, is_active=True).order_by(User.name).all()
        return jsonify({"data": [{"id": seller.id, "name": seller.name} for seller in sellers if seller.email.strip().lower() in workspace_engines]})

    @app.get("/api/health")
    def health():
        return jsonify({"success": True, "data": {"status": "ok"}})

    @app.cli.command("create-admin")
    @click.option("--email", prompt="Email")
    @click.option("--name", prompt="Nombre", default="Administrador")
    @click.password_option(prompt="Contraseña", confirmation_prompt=True)
    def create_admin(email, name, password):
        """Crea el administrador inicial sin exponer la contraseña."""
        normalized_email = email.strip().lower()
        if User.query.filter(db.func.lower(User.email) == normalized_email).first():
            raise click.ClickException("Ya existe un usuario con ese email.")
        user = User(
            email=normalized_email,
            name=name.strip() or "Administrador",
            password=bcrypt.generate_password_hash(password).decode("utf-8"),
            role="admin",
            is_admin=True,
            is_active=True,
        )
        db.session.add(user)
        db.session.commit()
        click.echo("Administrador creado correctamente.")

    @app.cli.command("create-seller")
    @click.option("--email", prompt="Email")
    @click.option("--name", prompt="Nombre")
    @click.password_option(prompt="Contraseña", confirmation_prompt=True)
    def create_seller(email, name, password):
        """Inicializa una base vacía configurada y crea una cuenta de vendedor."""
        email = email.strip().lower()
        if not email or not name.strip() or not password:
            raise click.ClickException("Completá el email, nombre y contraseña.")
        if User.query.filter(db.func.lower(User.email) == email).first():
            raise click.ClickException("Ya existe un usuario con ese email.")
        engine = workspace_engines.get(email)
        if engine is None:
            raise click.ClickException("Configurá primero una base separada para este email en CRM_SELLER_DATABASES.")
        if inspect(engine).get_table_names():
            raise click.ClickException("La base del vendedor no está vacía; no se modificó.")
        # Shared contacts live only in the primary database, not in seller workspaces.
        db.metadata.create_all(bind=engine, tables=[table for table in db.metadata.sorted_tables if table.name not in ("shared_contact", "shared_contact_counter_reset", "lead_followup", "hidden_contact_activity_day", "contact_period_reset")])
        # Copy only the reusable action templates, never customer data.
        from models import ActionTemplate
        templates = ActionTemplate.query.all()
        rows = [{column.name: getattr(template, column.name) for column in ActionTemplate.__table__.columns if column.name != "id"} for template in templates]
        if rows:
            with engine.begin() as connection:
                connection.execute(ActionTemplate.__table__.insert(), rows)
        db.session.add(User(email=email, name=name.strip(), password=bcrypt.generate_password_hash(password).decode("utf-8"), role="seller", is_admin=False, is_active=True))
        db.session.commit()
        click.echo("Vendedor creado correctamente.")

    with app.app_context():
        db.create_all()
        inspector = inspect(db.engine)
        if "reset_at" not in {column["name"] for column in inspector.get_columns("hidden_contact_activity_day")}:
            with db.engine.begin() as connection:
                connection.execute(text("ALTER TABLE hidden_contact_activity_day ADD COLUMN reset_at TIMESTAMP"))
        if "hidden" not in {column["name"] for column in inspector.get_columns("hidden_contact_activity_day")}:
            with db.engine.begin() as connection:
                connection.execute(text("ALTER TABLE hidden_contact_activity_day ADD COLUMN hidden BOOLEAN DEFAULT TRUE NOT NULL"))
        if "contact_date" not in {column["name"] for column in inspector.get_columns("lead_followup")}:
            with db.engine.begin() as connection:
                connection.execute(text("ALTER TABLE lead_followup ADD COLUMN contact_date DATE"))
                rows = connection.execute(db.select(LeadFollowup.id, LeadFollowup.created_at)).all()
                for row in rows:
                    local_date = row.created_at.replace(tzinfo=timezone.utc).astimezone(ZoneInfo("America/Argentina/Cordoba")).date()
                    connection.execute(LeadFollowup.__table__.update().where(LeadFollowup.id == row.id).values(contact_date=local_date))
        if "recontacted" not in {column["name"] for column in inspector.get_columns("lead_followup")}:
            with db.engine.begin() as connection:
                connection.execute(text("ALTER TABLE lead_followup ADD COLUMN recontacted BOOLEAN DEFAULT FALSE NOT NULL"))
        if "updated_at" not in {column["name"] for column in inspector.get_columns("lead_followup")}:
            with db.engine.begin() as connection:
                connection.execute(text("ALTER TABLE lead_followup ADD COLUMN updated_at TIMESTAMP"))
                connection.execute(text("UPDATE lead_followup SET updated_at = created_at"))
        if "position" not in {column["name"] for column in inspector.get_columns("pending_note")}:
            db.session.execute(text("ALTER TABLE pending_note ADD COLUMN position INTEGER DEFAULT 0 NOT NULL"))
            db.session.commit()
        if "client_id" not in {column["name"] for column in inspector.get_columns("pending_note")}:
            db.session.execute(text("ALTER TABLE pending_note ADD COLUMN client_id INTEGER REFERENCES client(id) ON DELETE SET NULL"))
            db.session.commit()
        if "priority" not in {column["name"] for column in inspector.get_columns("pending_note")}:
            db.session.execute(text("ALTER TABLE pending_note ADD COLUMN priority VARCHAR(10) DEFAULT 'medium' NOT NULL"))
            db.session.commit()
        if "prospecting_goal" in inspector.get_table_names():
            goal_columns = {column["name"] for column in inspector.get_columns("prospecting_goal")}
            if "configured" not in goal_columns:
                db.session.execute(text("ALTER TABLE prospecting_goal ADD COLUMN configured BOOLEAN DEFAULT FALSE NOT NULL"))
                db.session.commit()
        if "message_log" in inspector.get_table_names():
            message_columns = {column["name"] for column in inspector.get_columns("message_log")}
            if "entry_type" not in message_columns:
                db.session.execute(text("ALTER TABLE message_log ADD COLUMN entry_type VARCHAR(20) DEFAULT 'daily' NOT NULL"))
                db.session.commit()
        if "standalone_action" in inspector.get_table_names():
            action_columns = {column["name"] for column in inspector.get_columns("standalone_action")}
            if "description" not in action_columns:
                db.session.execute(text("ALTER TABLE standalone_action ADD COLUMN description TEXT"))
                db.session.commit()
            if "implementation_date" not in action_columns:
                db.session.execute(text("ALTER TABLE standalone_action ADD COLUMN implementation_date DATE"))
                db.session.commit()
            if "kanban_order" not in action_columns:
                db.session.execute(text("ALTER TABLE standalone_action ADD COLUMN kanban_order INTEGER DEFAULT 0 NOT NULL"))
                db.session.commit()
        if "client_action" in inspector.get_table_names():
            client_action_columns = {column["name"] for column in inspector.get_columns("client_action")}
            if "implementation_date" not in client_action_columns:
                db.session.execute(text("ALTER TABLE client_action ADD COLUMN implementation_date DATE"))
                db.session.commit()
            if "kanban_order" not in client_action_columns:
                db.session.execute(text("ALTER TABLE client_action ADD COLUMN kanban_order INTEGER DEFAULT 0 NOT NULL"))
                db.session.commit()
        columns = {column["name"] for column in inspect(db.engine).get_columns("client")}
        if "story_statuses" not in columns:
            db.session.execute(text("ALTER TABLE client ADD COLUMN story_statuses JSON"))
            db.session.commit()
        if "cancelled_date" not in columns:
            db.session.execute(text("ALTER TABLE client ADD COLUMN cancelled_date DATE"))
            db.session.commit()
        if "vps_removed" not in columns:
            db.session.execute(text("ALTER TABLE client ADD COLUMN vps_removed BOOLEAN DEFAULT FALSE NOT NULL"))
            db.session.commit()
        if "sale_date" not in columns:
            db.session.execute(text("ALTER TABLE client ADD COLUMN sale_date DATE"))
            db.session.commit()
        if "commercial_signup_date" not in columns:
            db.session.execute(text("ALTER TABLE client ADD COLUMN commercial_signup_date DATE"))
            db.session.execute(text(
                "UPDATE client SET commercial_signup_date = COALESCE(sale_date, signup_date)"
            ))
            db.session.commit()
        if "acquisition_source" not in columns:
            db.session.execute(text("ALTER TABLE client ADD COLUMN acquisition_source VARCHAR(60)"))
            db.session.commit()
        if "sales_process" not in columns:
            db.session.execute(text("ALTER TABLE client ADD COLUMN sales_process TEXT"))
            db.session.commit()
        if "traffic_light" not in columns:
            db.session.execute(text("ALTER TABLE client ADD COLUMN traffic_light VARCHAR(10) DEFAULT 'red' NOT NULL"))
            db.session.commit()
        if "twelve_products_status" not in columns:
            db.session.execute(text("ALTER TABLE client ADD COLUMN twelve_products_status VARCHAR(10) DEFAULT 'no'"))
            db.session.commit()
        if "active_products_count" not in columns:
            db.session.execute(text("ALTER TABLE client ADD COLUMN active_products_count INTEGER DEFAULT 0"))
            db.session.commit()
        if "domain_purchased_status" not in columns:
            db.session.execute(text("ALTER TABLE client ADD COLUMN domain_purchased_status VARCHAR(10) DEFAULT 'no'"))
            db.session.commit()
        if "web_sales_count" not in columns:
            db.session.execute(text("ALTER TABLE client ADD COLUMN web_sales_count INTEGER DEFAULT 0"))
            db.session.commit()
        if "service_stage_manual" not in columns:
            db.session.execute(text("ALTER TABLE client ADD COLUMN service_stage_manual BOOLEAN DEFAULT FALSE"))
            db.session.commit()
        if "google_analytics_status" not in columns:
            db.session.execute(text("ALTER TABLE client ADD COLUMN google_analytics_status VARCHAR(10) DEFAULT 'no'"))
            db.session.commit()
        if "story_status" not in columns:
            db.session.execute(text("ALTER TABLE client ADD COLUMN story_status VARCHAR(10) DEFAULT 'no'"))
            db.session.commit()
        if "qr_generated_status" not in columns:
            db.session.execute(text("ALTER TABLE client ADD COLUMN qr_generated_status VARCHAR(10) DEFAULT 'no'"))
            db.session.commit()
        if "carousel_installed_status" not in columns:
            db.session.execute(text("ALTER TABLE client ADD COLUMN carousel_installed_status VARCHAR(10) DEFAULT 'no'"))
            db.session.commit()
        if "coupon_status" not in columns:
            db.session.execute(text("ALTER TABLE client ADD COLUMN coupon_status VARCHAR(10) DEFAULT 'no'"))
            db.session.commit()
        if "best_sellers_status" not in columns:
            db.session.execute(text("ALTER TABLE client ADD COLUMN best_sellers_status VARCHAR(10) DEFAULT 'no'"))
            db.session.commit()

    if frontend_folder:
        @app.route("/", defaults={"path": ""})
        @app.route("/<path:path>")
        def frontend(path):
            requested_file = os.path.join(frontend_folder, path)
            if path.startswith("api/"):
                abort(404)
            if path and os.path.isfile(requested_file):
                return send_from_directory(frontend_folder, path)
            return send_from_directory(frontend_folder, "index.html")

    return app


__all__ = ["create_app", "db", "bcrypt", "jwt"]
