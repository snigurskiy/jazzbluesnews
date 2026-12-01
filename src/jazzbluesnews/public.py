from xml.etree import ElementTree as XML

from flask import Blueprint, Response, abort, current_app, render_template, request, send_from_directory, session, url_for

from . import CATEGORIES, db

public = Blueprint("public", __name__)
PAGE_SIZE = 9


def absolute(endpoint, **values):
    return current_app.config["SITE_URL"] + url_for(endpoint, **values)


def listing(category=None):
    page = request.args.get("page", 1, type=int)
    if not 1 <= page <= 1_000_000:
        abort(404)
    where = "WHERE published_at IS NOT NULL"
    params = ()
    if category:
        where += " AND category = ?"
        params = (category,)
    lead = None
    if not category:
        lead = db().execute(
            "SELECT * FROM article WHERE published_at IS NOT NULL "
            "ORDER BY featured DESC, published_at DESC, id DESC LIMIT 1"
        ).fetchone()
        if lead:
            where += " AND id != ?"
            params = (lead["id"],)
    articles = db().execute(
        f"SELECT * FROM article {where} ORDER BY published_at DESC, id DESC LIMIT ? OFFSET ?",
        (*params, PAGE_SIZE + 1, (page - 1) * PAGE_SIZE),
    ).fetchall()
    if page > 1 and not articles:
        abort(404)

    endpoint = "public.category" if category else "public.home"
    values = {"category": category} if category else {}

    def page_url(number):
        return url_for(endpoint, **values, **({"page": number} if number > 1 else {}))

    front_page = category is None and page == 1
    spotlight = []
    releases = []
    festivals = []
    if front_page:
        spotlight = articles[:3]
        releases = recent_in("releases", 4)
        festivals = recent_in("festivals", 3)

    return render_template(
        "listing.html", front_page=front_page, spotlight=spotlight,
        releases=releases, festivals=festivals, title=CATEGORIES.get(category), selected=category,
        canonical=current_app.config["SITE_URL"] + page_url(page),
        articles=articles[:PAGE_SIZE],
        lead=lead if page == 1 else None, previous=page_url(page - 1) if page > 1 else None,
        next_page=page_url(page + 1) if len(articles) > PAGE_SIZE else None,
    )


def recent_in(category, limit):
    return db().execute(
        "SELECT * FROM article WHERE category = ? AND published_at IS NOT NULL "
        "ORDER BY published_at DESC, id DESC LIMIT ?", (category, limit),
    ).fetchall()


@public.get("/")
def home():
    return listing()


@public.get("/section/<category>/")
def category(category):
    if category not in CATEGORIES:
        abort(404)
    return listing(category)


@public.get("/articles/<slug>/")
def article(slug):
    row = db().execute(
        "SELECT article.*, editor.username FROM article JOIN editor ON editor.id = article.author_id "
        "WHERE slug = ? AND published_at IS NOT NULL", (slug,),
    ).fetchone()
    if row is None:
        abort(404)
    canonical = absolute("public.article", slug=slug)
    schema = {
        "@context": "https://schema.org", "@type": "NewsArticle",
        "headline": row["title"], "description": row["summary"],
        "datePublished": row["published_at"], "dateModified": row["updated_at"],
        "author": {"@type": "Person", "name": row["username"]},
        "publisher": {"@type": "Organization", "name": "Jazz Blues News"},
        "mainEntityOfPage": canonical, "inLanguage": "en",
    }
    if row["cover"]:
        schema["image"] = absolute("public.cover", name=row["cover"])
    return render_template("article.html", article=row, canonical=canonical, schema=schema,
                           title=row["title"], description=row["summary"])


@public.get("/covers/<name>")
def cover(name):
    if db().execute(
        "SELECT 1 FROM article WHERE cover = ? AND (published_at IS NOT NULL OR ? IS NOT NULL)",
        (name, session.get("editor_id")),
    ).fetchone() is None:
        abort(404)
    response = send_from_directory(current_app.config["DATA_DIR"] / "covers", name, max_age=0)
    response.cache_control.private = True
    return response


@public.get("/robots.txt")
def robots():
    return Response(
        "User-agent: *\nDisallow: /desk/\nSitemap: " + absolute("public.sitemap") + "\n",
        mimetype="text/plain",
    )


@public.get("/sitemap.xml")
def sitemap():
    root = XML.Element("urlset", xmlns="http://www.sitemaps.org/schemas/sitemap/0.9")
    urls = [(absolute("public.home"), None)]
    urls.extend((absolute("public.category", category=category), None) for category in CATEGORIES)
    urls.extend(
        (absolute("public.article", slug=row["slug"]), row["updated_at"])
        for row in db().execute("SELECT slug, updated_at FROM article WHERE published_at IS NOT NULL")
    )
    for location, modified in urls:
        item = XML.SubElement(root, "url")
        XML.SubElement(item, "loc").text = location
        if modified:
            XML.SubElement(item, "lastmod").text = modified
    return Response(XML.tostring(root, encoding="utf-8", xml_declaration=True), mimetype="application/xml")
