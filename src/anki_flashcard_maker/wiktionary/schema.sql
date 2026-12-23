-- One row per Wiktionary entry (word + POS + etymology); docs/decisions.md D7.
CREATE TABLE entry (
    id               INTEGER PRIMARY KEY,
    word             TEXT NOT NULL,
    lookup_key       TEXT NOT NULL,
    stressed         TEXT NOT NULL,
    pos              TEXT NOT NULL,
    etymology_number INTEGER,
    etymology_text   TEXT,
    aspect           TEXT CHECK (aspect IN ('impf', 'pf', 'biaspectual')),
    ancestor_lang    TEXT,
    ancestor_term    TEXT
);
CREATE INDEX idx_entry_lookup_key ON entry (lookup_key);

CREATE TABLE sense (
    entry_id INTEGER NOT NULL REFERENCES entry (id),
    ord      INTEGER NOT NULL,
    gloss    TEXT NOT NULL,
    -- The gloss with Wiktionary's qualifier from raw_glosses, or the gloss itself (D28).
    raw_gloss TEXT NOT NULL,
    PRIMARY KEY (entry_id, ord)
);

CREATE TABLE aspect_partner (
    entry_id INTEGER NOT NULL REFERENCES entry (id),
    ord      INTEGER NOT NULL,
    partner  TEXT NOT NULL,
    relation TEXT NOT NULL CHECK (relation IN ('perfective', 'imperfective')),
    PRIMARY KEY (entry_id, ord)
);

-- Structured etymology (docs/decisions.md D15). These tables and entry.ancestor_* only ever hold what
-- Wiktionary's etymology_templates state; an entry without them has no rows.
CREATE TABLE etymology_cognate (
    entry_id        INTEGER NOT NULL REFERENCES entry (id),
    ord             INTEGER NOT NULL,
    lang            TEXT NOT NULL CHECK (lang IN ('en', 'fr', 'de')),
    term            TEXT NOT NULL,
    alt             TEXT,
    transliteration TEXT,
    gloss           TEXT,
    PRIMARY KEY (entry_id, ord)
);

-- kind 'root': a {{root}} template; 'chain': the ine-pro term in the inh/der chain.
CREATE TABLE pie_form (
    entry_id INTEGER NOT NULL REFERENCES entry (id),
    ord      INTEGER NOT NULL,
    form     TEXT NOT NULL,
    kind     TEXT NOT NULL CHECK (kind IN ('root', 'chain')),
    PRIMARY KEY (entry_id, ord)
);

-- D28: the я / ты / они present forms of a verb, as Wiktionary's forms table gives them.
CREATE TABLE present_forms (
    entry_id  INTEGER PRIMARY KEY REFERENCES entry (id),
    first_sg  TEXT,
    second_sg TEXT,
    third_pl  TEXT
);

-- D28: parts of the first affix/compound template (на- + ходи́ть). Like the D15 tables,
-- only for entries with etymology_text.
CREATE TABLE etymology_component (
    entry_id INTEGER NOT NULL REFERENCES entry (id),
    ord      INTEGER NOT NULL,
    part     TEXT NOT NULL,
    PRIMARY KEY (entry_id, ord)
);

-- D28: the inh/der/bor chain, first term per language, in listed order.
CREATE TABLE etymology_chain (
    entry_id INTEGER NOT NULL REFERENCES entry (id),
    ord      INTEGER NOT NULL,
    lang     TEXT NOT NULL,
    term     TEXT NOT NULL,
    PRIMARY KEY (entry_id, ord)
);

-- D28: Wiktionary usage examples (type "example") that have a translation.
CREATE TABLE example (
    entry_id    INTEGER NOT NULL REFERENCES entry (id),
    ord         INTEGER NOT NULL,
    text        TEXT NOT NULL,
    translation TEXT NOT NULL,
    PRIMARY KEY (entry_id, ord)
);

-- D37: IPA as Wiktionary gives it ("[zɐˈmok]"), in listed order; only items without a
-- tag or note (no dated, regional or proscribed pronunciations).
CREATE TABLE pronunciation (
    entry_id INTEGER NOT NULL REFERENCES entry (id),
    ord      INTEGER NOT NULL,
    ipa      TEXT NOT NULL,
    PRIMARY KEY (entry_id, ord)
);
