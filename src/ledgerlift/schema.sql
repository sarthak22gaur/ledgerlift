CREATE TABLE IF NOT EXISTS schema_versions (
    version INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS pipeline_meta (
    key   TEXT PRIMARY KEY,
    value TEXT
);

CREATE TABLE IF NOT EXISTS people (
    id   INTEGER PRIMARY KEY AUTOINCREMENT,  -- never reused, so an old link can't mean someone else
    name TEXT NOT NULL COLLATE NOCASE UNIQUE CHECK (trim(name) <> '')
);

-- How banks write a person's name, such as "SAM EXAMPLE" in a Zelle payment.
CREATE TABLE IF NOT EXISTS person_statement_names (
    person_id INTEGER NOT NULL REFERENCES people(id) ON DELETE CASCADE,
    name      TEXT NOT NULL COLLATE NOCASE CHECK (trim(name) <> ''),
    PRIMARY KEY (person_id, name)
);

CREATE TABLE IF NOT EXISTS accounts (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    owner_id       INTEGER REFERENCES people(id),  -- null: shared by the household
    institution    TEXT NOT NULL,
    short_name     TEXT NOT NULL,  -- for folders, files and commands. Never changes
    statement_type TEXT,
    display_name   TEXT,
    opened_date    TEXT,
    closed_date    TEXT,
    savings_of     INTEGER UNIQUE REFERENCES accounts(id),  -- the account whose statements include this one
    UNIQUE (institution, short_name)
);

CREATE TABLE IF NOT EXISTS source_files (
    file_hash                   TEXT PRIMARY KEY,
    relative_path               TEXT NOT NULL,
    account_id                  INTEGER NOT NULL REFERENCES accounts(id),
    parse_status                TEXT NOT NULL DEFAULT 'pending',
    parse_error                 TEXT,
    parsed_at                   TEXT,
    enrich_status               TEXT NOT NULL DEFAULT 'pending',
    enriched_at                 TEXT,
    enriched_transaction_count  INTEGER,
    unresolved_merchant_count   INTEGER,
    unresolved_category_count   INTEGER,
    created_at                  TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS statements (
    id                  TEXT PRIMARY KEY,
    source_file_hash    TEXT NOT NULL REFERENCES source_files(file_hash) ON DELETE CASCADE,
    account_type        TEXT NOT NULL,
    statement_start_date TEXT,
    statement_end_date  TEXT,
    beginning_balance   REAL,
    ending_balance      REAL,
    total_credits       REAL,
    total_debits        REAL,
    parser_name         TEXT NOT NULL,
    parser_version      TEXT NOT NULL,
    imported_at         TEXT NOT NULL DEFAULT (datetime('now')),
    account_numbers     TEXT  -- the last four characters of each number in the file, with commas between
);

CREATE TABLE IF NOT EXISTS raw_transactions (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    statement_id    TEXT NOT NULL REFERENCES statements(id) ON DELETE CASCADE,
    line_number     INTEGER,
    raw_text        TEXT,
    posted_date     TEXT,
    transaction_date TEXT,
    description     TEXT,
    amount          REAL,
    direction       TEXT,
    category_raw    TEXT,
    reference_number TEXT,
    transaction_id  TEXT
);

-- Rows of several files can describe the same purchase. They then name one transaction.
CREATE INDEX IF NOT EXISTS idx_raw_txn_transaction
    ON raw_transactions(transaction_id);

CREATE INDEX IF NOT EXISTS idx_raw_txn_statement
    ON raw_transactions(statement_id);

CREATE TABLE IF NOT EXISTS transactions (
    transaction_id                  TEXT PRIMARY KEY,
    source_file_hash                TEXT NOT NULL REFERENCES source_files(file_hash) ON DELETE CASCADE,
    statement_id                    TEXT REFERENCES statements(id) ON DELETE CASCADE,
    account_id                      INTEGER NOT NULL REFERENCES accounts(id),
    account_type                    TEXT NOT NULL,
    statement_start_date            TEXT,
    statement_end_date              TEXT,
    transaction_date                TEXT NOT NULL,
    posted_date                     TEXT,
    description_raw                 TEXT NOT NULL,
    description_normalized          TEXT NOT NULL,
    amount                          REAL NOT NULL,
    currency                        TEXT NOT NULL DEFAULT 'USD',
    direction                       TEXT NOT NULL,
    transaction_type                TEXT NOT NULL DEFAULT 'unknown',
    category_raw                    TEXT,
    category_normalized             TEXT,
    subcategory_normalized          TEXT,
    merchant_normalized             TEXT,
    merchant_confidence             REAL,
    merchant_rule_id                TEXT,
    category_confidence             REAL,
    category_rule_id                TEXT,
    reference_number                TEXT,
    is_transfer_candidate           INTEGER NOT NULL DEFAULT 0,
    is_internal_payment_candidate   INTEGER NOT NULL DEFAULT 0,
    transfer_pair_id                TEXT,
    transfer_match_confidence       REAL,
    parser_name                     TEXT NOT NULL,
    parser_version                  TEXT NOT NULL,
    import_timestamp                TEXT NOT NULL,
    enriched_at                     TEXT
);

CREATE INDEX IF NOT EXISTS idx_txn_source_file
    ON transactions(source_file_hash);

CREATE INDEX IF NOT EXISTS idx_txn_date
    ON transactions(transaction_date);

CREATE INDEX IF NOT EXISTS idx_txn_account
    ON transactions(account_id, transaction_date);

CREATE INDEX IF NOT EXISTS idx_txn_category
    ON transactions(category_normalized);

CREATE INDEX IF NOT EXISTS idx_txn_merchant
    ON transactions(merchant_normalized);

CREATE INDEX IF NOT EXISTS idx_txn_pair
    ON transactions(transfer_pair_id);

CREATE TABLE IF NOT EXISTS merchant_rules (
    rule_id           INTEGER PRIMARY KEY AUTOINCREMENT,
    id                TEXT NOT NULL,
    priority          INTEGER NOT NULL,
    match_type        TEXT NOT NULL,
    match_pattern     TEXT NOT NULL,
    canonical_merchant TEXT NOT NULL,
    category          TEXT,
    subcategory       TEXT,
    source            TEXT NOT NULL DEFAULT 'user' CHECK(source IN ('base', 'user'))
);

CREATE INDEX IF NOT EXISTS idx_merchant_rules_label ON merchant_rules(id);
CREATE INDEX IF NOT EXISTS idx_merchant_rules_priority ON merchant_rules(priority DESC);

CREATE TABLE IF NOT EXISTS category_rules (
    rule_id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    id                      TEXT NOT NULL,
    priority                INTEGER NOT NULL,
    when_merchant_normalized TEXT,
    when_description_regex  TEXT,
    when_transaction_type   TEXT,
    when_direction          TEXT,
    when_institution        TEXT,
    when_account_id         INTEGER REFERENCES accounts(id),
    assign_category         TEXT NOT NULL,
    assign_subcategory      TEXT,
    assign_confidence       REAL,
    source                  TEXT NOT NULL DEFAULT 'user' CHECK(source IN ('base', 'user'))
);

CREATE INDEX IF NOT EXISTS idx_category_rules_label ON category_rules(id);
CREATE INDEX IF NOT EXISTS idx_category_rules_priority ON category_rules(priority DESC);

CREATE TABLE IF NOT EXISTS merchant_overrides (
    id             TEXT PRIMARY KEY,
    pattern        TEXT,
    transaction_id TEXT,
    merchant       TEXT,
    category       TEXT,
    subcategory    TEXT
);

CREATE TABLE IF NOT EXISTS category_overrides (
    id             TEXT PRIMARY KEY,
    pattern        TEXT,
    transaction_id TEXT,
    merchant       TEXT,
    category       TEXT,
    subcategory    TEXT
);

CREATE TABLE IF NOT EXISTS account_numbers (
    account_id  INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    last4       TEXT,  -- null for dates that were noted without a number
    opened_date TEXT,
    closed_date TEXT,
    UNIQUE(account_id, last4)
);

-- Transactions that look alike, but that the user says are different purchases.
CREATE TABLE IF NOT EXISTS different_transactions (
    first_id  TEXT NOT NULL REFERENCES transactions(transaction_id) ON DELETE CASCADE,
    second_id TEXT NOT NULL REFERENCES transactions(transaction_id) ON DELETE CASCADE,
    PRIMARY KEY (first_id, second_id)
);

CREATE INDEX IF NOT EXISTS idx_different_second
    ON different_transactions(second_id);

-- What the user said about two transactions that could be one transfer.
CREATE TABLE IF NOT EXISTS transfer_answers (
    first_id    TEXT NOT NULL REFERENCES transactions(transaction_id) ON DELETE CASCADE,
    second_id   TEXT NOT NULL REFERENCES transactions(transaction_id) ON DELETE CASCADE,
    is_transfer INTEGER NOT NULL CHECK (is_transfer IN (0, 1)),
    PRIMARY KEY (first_id, second_id),
    CHECK (first_id < second_id)
);

-- Files the user removed. They don't come back unless the user adds them again.
CREATE TABLE IF NOT EXISTS removed_files (
    file_hash  TEXT PRIMARY KEY,
    removed_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS internal_counterparties (
    name TEXT PRIMARY KEY
);
