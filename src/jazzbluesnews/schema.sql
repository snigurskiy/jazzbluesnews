CREATE TABLE IF NOT EXISTS editor (
    id INTEGER PRIMARY KEY,
    username TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS article (
    id INTEGER PRIMARY KEY,
    author_id INTEGER NOT NULL REFERENCES editor(id),
    title TEXT NOT NULL,
    slug TEXT NOT NULL UNIQUE,
    category TEXT NOT NULL CHECK (category IN ('jazz','blues','releases','festivals')),
    summary TEXT NOT NULL,
    body TEXT NOT NULL,
    cover TEXT,
    cover_alt TEXT NOT NULL DEFAULT '',
    featured INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL,
    published_at TEXT
);

CREATE INDEX IF NOT EXISTS article_published ON article(published_at DESC, id DESC);
CREATE INDEX IF NOT EXISTS article_category ON article(category, published_at DESC, id DESC);
