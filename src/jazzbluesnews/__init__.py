import os
import secrets
import sqlite3
from pathlib import Path
from urllib.parse import urlsplit

import click
from dotenv import load_dotenv
from flask import Flask, abort, current_app, g, render_template, request, session
from werkzeug.security import generate_password_hash

CATEGORIES = {"jazz": "Jazz", "blues": "Blues", "releases": "Releases", "festivals": "Festivals"}


def db():
    if "db" not in g:
        g.db = sqlite3.connect(current_app.config["DATA_DIR"] / "news.sqlite3")
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")
    return g.db


def create_app(config=None):
    load_dotenv()
    app = Flask(__name__)
    site_url = os.getenv("JBN_SITE_URL", "http://127.0.0.1:5000").rstrip("/")
    app.config.from_mapping(
        SITE_URL=site_url,
        DATA_DIR=os.getenv("JBN_DATA_DIR") or Path.cwd() / "instance",
        SECRET_KEY=os.getenv("JBN_SECRET_KEY") or None,
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        MAX_CONTENT_LENGTH=10 * 1024 * 1024,
        MAX_FORM_MEMORY_SIZE=300_000,
    )
    if config:
        app.config.update(config)
    origin = urlsplit(app.config["SITE_URL"])
    if origin.scheme not in {"http", "https"} or not origin.hostname or (
        origin.path or origin.query or origin.fragment or origin.username
    ):
        raise RuntimeError("JBN_SITE_URL must be a site origin without a trailing path.")
    app.config["SESSION_COOKIE_SECURE"] = origin.scheme == "https"
    if origin.hostname not in {"localhost", "127.0.0.1", "::1"}:
        if origin.scheme != "https" or len(app.secret_key or "") < 32:
            raise RuntimeError("Public sites require HTTPS and a private JBN_SECRET_KEY of at least 32 characters.")
    if not app.secret_key:
        app.secret_key = secrets.token_hex(32)

    data_dir = Path(app.config["DATA_DIR"]).resolve()
    app.config["DATA_DIR"] = data_dir
    (data_dir / "covers").mkdir(parents=True, exist_ok=True)

    @app.before_request
    def prepare_request():
        if request.method == "POST":
            expected = session.get("csrf")
            received = request.form.get("csrf", "")
            if not expected or not secrets.compare_digest(expected.encode(), received.encode()):
                abort(400, "This form expired. Reload the page and try again.")

    @app.errorhandler(404)
    def page_not_found(error):
        return render_template("404.html", title="Page not found"), 404

    @app.teardown_appcontext
    def close_db(error):
        connection = g.pop("db", None)
        if connection is not None:
            connection.close()

    @app.context_processor
    def template_globals():
        def csrf_token():
            if "csrf" not in session:
                session["csrf"] = secrets.token_urlsafe(32)
            return session["csrf"]

        return {"categories": CATEGORIES, "csrf_token": csrf_token}

    @app.cli.command("create-editor")
    @click.argument("username")
    @click.password_option()
    def create_editor(username, password):
        """Create an editor account."""
        username = username.strip()
        if not 1 <= len(username) <= 80 or not 12 <= len(password) <= 256:
            raise click.ClickException("Use a name of 1–80 characters and a password of 12–256 characters.")
        try:
            with db() as connection:
                connection.execute(
                    "INSERT INTO editor (username, password_hash) VALUES (?, ?)",
                    (username, generate_password_hash(password)),
                )
        except sqlite3.IntegrityError as exc:
            raise click.ClickException("That editor already exists.") from exc
        click.echo("Editor created.")

    from .desk import desk
    from .public import public

    app.register_blueprint(public)
    app.register_blueprint(desk)
    with app.app_context():
        with db() as connection:
            connection.executescript(Path(__file__).with_name("schema.sql").read_text(encoding="utf-8"))
    return app
