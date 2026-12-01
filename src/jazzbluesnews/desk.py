import re
import sqlite3
import warnings
from datetime import datetime, timezone
from functools import wraps
from uuid import uuid4

from flask import Blueprint, abort, current_app, flash, g, redirect, render_template, request, session, url_for
from PIL import Image, ImageOps, UnidentifiedImageError
from werkzeug.security import check_password_hash, generate_password_hash

from . import CATEGORIES, db

desk = Blueprint("desk", __name__, url_prefix="/desk")
DUMMY_HASH = generate_password_hash(uuid4().hex)


@desk.after_request
def private_response(response):
    response.headers["X-Robots-Tag"] = "noindex"
    response.headers["Cache-Control"] = "no-store"
    return response


def editor_required(view):
    @wraps(view)
    def checked(*args, **kwargs):
        g.editor = db().execute(
            "SELECT id, username FROM editor WHERE id = ?", (session.get("editor_id"),),
        ).fetchone()
        if g.editor is None:
            return redirect(url_for("desk.login"))
        return view(*args, **kwargs)

    return checked


@desk.route("/login/", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        name = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        account = db().execute("SELECT * FROM editor WHERE username = ?", (name,)).fetchone()
        password_hash = account["password_hash"] if account else DUMMY_HASH
        if len(password) <= 256 and check_password_hash(password_hash, password) and account:
            session.clear()
            session["editor_id"] = account["id"]
            return redirect(url_for("desk.index"), code=303)
        return render_template("login.html", error="Check your username and password."), 401
    return render_template("login.html")


@desk.post("/logout/")
@editor_required
def logout():
    session.clear()
    return redirect(url_for("public.home"), code=303)


@desk.get("/")
@editor_required
def index():
    articles = db().execute("SELECT * FROM article ORDER BY updated_at DESC, id DESC").fetchall()
    return render_template("desk.html", articles=articles)


def cover_path(upload):
    path = current_app.config["DATA_DIR"] / "covers" / (uuid4().hex + ".webp")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(upload.stream, formats=["JPEG", "PNG", "WEBP"]) as image:
                if image.width * image.height > 24_000_000:
                    raise ValueError("That image exceeds 24 megapixels.")
                cover = ImageOps.exif_transpose(image).convert("RGB")
                cover.thumbnail((1600, 1600))
                cover.save(path, format="WEBP", quality=85)
    except (UnidentifiedImageError, Image.DecompressionBombError, Image.DecompressionBombWarning, OSError):
        path.unlink(missing_ok=True)
        raise ValueError("Choose a valid JPEG, PNG or WebP image up to 24 megapixels.") from None
    return path


@desk.route("/new/", methods=["GET", "POST"])
@desk.route("/<int:article_id>/edit/", methods=["GET", "POST"])
@editor_required
def edit(article_id=None):
    row = db().execute("SELECT * FROM article WHERE id = ?", (article_id,)).fetchone()
    if article_id is not None and row is None:
        abort(404)
    if request.method == "GET":
        return render_template("edit.html", article=row, form=dict(row) if row else {})

    form = {key: request.form.get(key, "").strip() for key in
            ("title", "slug", "category", "summary", "body", "cover_alt")}
    form["body"] = form["body"].replace("\r\n", "\n").replace("\r", "\n")
    form["featured"] = "featured" in request.form
    form["remove_cover"] = "remove_cover" in request.form
    form["slug"] = row["slug"] if row else form["slug"].lower()
    if not form["slug"]:
        form["slug"] = re.sub(r"[^a-z0-9]+", "-", form["title"].lower()).strip("-")[:120].rstrip("-")

    def invalid(message, status=400):
        return render_template("edit.html", article=row, form=form, error=message), status

    if row and request.form.get("revision") != row["updated_at"]:
        abort(409, "This article changed. Copy your edits before reloading the page.")

    for key, limit in (("title", 180), ("summary", 300), ("body", 100_000)):
        if not 1 <= len(form[key]) <= limit:
            return invalid(f"{key.capitalize()} must have 1–{limit} characters.")
    if len(form["slug"]) > 120 or not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", form["slug"]):
        return invalid("Use a URL slug with up to 120 lowercase Latin letters, digits and hyphens.")
    if form["category"] not in CATEGORIES:
        return invalid("Choose a section.")
    action = request.form.get("action")
    if action not in {"draft", "publish"}:
        return invalid("Choose how to save the article.")

    upload = request.files.get("cover")
    cover = row["cover"] if row and not form["remove_cover"] else None
    if (upload or cover) and not 1 <= len(form["cover_alt"]) <= 250:
        return invalid("Add cover alt text of 1–250 characters.")
    new_path = None
    if upload:
        try:
            new_path = cover_path(upload)
            cover = new_path.name
        except ValueError as exc:
            return invalid(str(exc))

    now = datetime.now(timezone.utc).isoformat(timespec="microseconds")
    published = (row["published_at"] if row else None) or now
    values = (
        form["title"], form["slug"], form["category"], form["summary"], form["body"],
        cover, form["cover_alt"] if cover else "", form["featured"], now,
        published if action == "publish" else None,
    )
    try:
        with db() as connection:
            if row:
                result = connection.execute(
                    "UPDATE article SET title=?, slug=?, category=?, summary=?, body=?, cover=?, "
                    "cover_alt=?, featured=?, updated_at=?, published_at=? WHERE id=? AND updated_at=?",
                    (*values, article_id, row["updated_at"]),
                )
                if result.rowcount == 0:
                    if new_path:
                        new_path.unlink(missing_ok=True)
                    abort(409, "This article changed. Copy your edits before reloading the page.")
            else:
                article_id = connection.execute(
                    "INSERT INTO article (title, slug, category, summary, body, cover, cover_alt, "
                    "featured, updated_at, published_at, author_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (*values, g.editor["id"]),
                ).lastrowid
    except sqlite3.Error as exc:
        if new_path:
            new_path.unlink(missing_ok=True)
        if isinstance(exc, sqlite3.IntegrityError) and "article.slug" in str(exc):
            return invalid("That URL slug already exists.", 409)
        raise
    flash("Article published." if action == "publish" else "Draft saved.")
    return redirect(url_for("desk.edit", article_id=article_id), code=303)
