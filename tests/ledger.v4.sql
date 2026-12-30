BEGIN TRANSACTION;
CREATE TABLE account_numbers (
    account_id  INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    last4       TEXT,  -- null for dates that were noted without a number
    opened_date TEXT,
    closed_date TEXT,
    UNIQUE(account_id, last4)
);
INSERT INTO "account_numbers" VALUES(1,'1111','2019-01-05','2025-02-28');
INSERT INTO "account_numbers" VALUES(1,'2222','2025-01-01',NULL);
INSERT INTO "account_numbers" VALUES(2,'5555','2018-03-01',NULL);
INSERT INTO "account_numbers" VALUES(10,'TEST',NULL,NULL);
INSERT INTO "account_numbers" VALUES(13,'9000',NULL,NULL);
INSERT INTO "account_numbers" VALUES(16,'4567',NULL,NULL);
INSERT INTO "account_numbers" VALUES(16,'8901',NULL,NULL);
INSERT INTO "account_numbers" VALUES(24,'3961',NULL,NULL);
INSERT INTO "account_numbers" VALUES(42,'7777',NULL,NULL);
INSERT INTO "account_numbers" VALUES(45,'4567',NULL,NULL);
INSERT INTO "account_numbers" VALUES(45,'8901',NULL,NULL);
INSERT INTO "account_numbers" VALUES(13,'9001',NULL,NULL);
CREATE TABLE accounts (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    institution    TEXT NOT NULL,
    account_name   TEXT NOT NULL,
    statement_type TEXT,
    display_name   TEXT,
    opened_date    TEXT,
    closed_date    TEXT,
    UNIQUE(institution, account_name)
);
INSERT INTO "accounts" VALUES(1,'chase','credit','chase_credit',NULL,'2019-01-05',NULL);
INSERT INTO "accounts" VALUES(2,'chase','checking','chase_checking',NULL,'2018-03-01',NULL);
INSERT INTO "accounts" VALUES(3,'oldbank','savings',NULL,NULL,'2015-01-01','2020-01-01');
INSERT INTO "accounts" VALUES(10,'wealthfront','cash','wealthfront_cash','Wealthfront cash account ••TEST',NULL,NULL);
INSERT INTO "accounts" VALUES(13,'capitalone','credit','capitalone_credit','Venture','2020-02-02',NULL);
INSERT INTO "accounts" VALUES(16,'sofi','bank','sofi_bank','SoFi bank account ••4567 ••8901',NULL,NULL);
INSERT INTO "accounts" VALUES(18,'sofi','savings',NULL,'SoFi bank account ••4567 ••8901 (savings)',NULL,NULL);
INSERT INTO "accounts" VALUES(24,'deserve','credit','deserve_credit','Deserve credit card ••3961',NULL,NULL);
INSERT INTO "accounts" VALUES(27,'wealthfront','cash_greendot','wealthfront_cash_greendot','Wealthfront cash account (Green Dot)',NULL,NULL);
INSERT INTO "accounts" VALUES(35,'amex','credit','amex_credit','American Express credit card',NULL,NULL);
INSERT INTO "accounts" VALUES(42,'chase','credit-7777','chase_credit','Travel card',NULL,NULL);
INSERT INTO "accounts" VALUES(45,'sofi','bank-4567','sofi_bank','Joint',NULL,NULL);
INSERT INTO "accounts" VALUES(47,'sofi','bank-4567-savings',NULL,'Joint (savings)',NULL,NULL);
CREATE TABLE category_overrides (
    id             TEXT PRIMARY KEY,
    pattern        TEXT,
    transaction_id TEXT,
    merchant       TEXT,
    category       TEXT,
    subcategory    TEXT
);
INSERT INTO "category_overrides" VALUES('category-review:4d4a90d3e952c4c7',NULL,'4d4a90d3e952c4c7',NULL,'Gifts',NULL);
INSERT INTO "category_overrides" VALUES('category-review:12aea866e880d94b',NULL,'12aea866e880d94b',NULL,'Oddities',NULL);
INSERT INTO "category_overrides" VALUES('category-review:510d17343a7d711a',NULL,'510d17343a7d711a',NULL,'Home Office',NULL);
CREATE TABLE category_rules (
    rule_id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    id                      TEXT NOT NULL,
    priority                INTEGER NOT NULL,
    when_merchant_normalized TEXT,
    when_description_regex  TEXT,
    when_transaction_type   TEXT,
    when_direction          TEXT,
    when_institution        TEXT,
    when_account_name       TEXT,
    assign_category         TEXT NOT NULL,
    assign_subcategory      TEXT,
    assign_confidence       REAL,
    source                  TEXT NOT NULL DEFAULT 'user' CHECK(source IN ('base', 'user'))
);
INSERT INTO "category_rules" VALUES(22,'rent',300,NULL,'RENT',NULL,NULL,'chase','checking','Housing',NULL,NULL,'user');
INSERT INTO "category_rules" VALUES(23,'cards',300,NULL,'HOTEL|LAMP|WHOLE|CAMPUS',NULL,NULL,NULL,'credit','CardStuff',NULL,0.7,'user');
INSERT INTO "category_rules" VALUES(24,'later',300,NULL,'LAMP|HOTEL|CAMPUS',NULL,NULL,NULL,NULL,'Later','Sub',NULL,'user');
INSERT INTO "category_rules" VALUES(25,'bank',290,NULL,NULL,NULL,NULL,'sofi',NULL,'FromSofi',NULL,NULL,'user');
CREATE TABLE different_transactions (
    first_id  TEXT NOT NULL REFERENCES transactions(transaction_id) ON DELETE CASCADE,
    second_id TEXT NOT NULL REFERENCES transactions(transaction_id) ON DELETE CASCADE,
    PRIMARY KEY (first_id, second_id)
);
INSERT INTO "different_transactions" VALUES('34aa74fc81ff0134','47195a64832631fe');
CREATE TABLE internal_counterparties (
    name TEXT PRIMARY KEY
);
INSERT INTO "internal_counterparties" VALUES('Vanguard');
CREATE TABLE merchant_overrides (
    id             TEXT PRIMARY KEY,
    pattern        TEXT,
    transaction_id TEXT,
    merchant       TEXT,
    category       TEXT,
    subcategory    TEXT
);
INSERT INTO "merchant_overrides" VALUES('m1',NULL,'7fcb64f72e97405f','Known',NULL,NULL);
INSERT INTO "merchant_overrides" VALUES('m2','zelle',NULL,'Jane',NULL,NULL);
CREATE TABLE merchant_rules (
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
INSERT INTO "merchant_rules" VALUES(176,'corner',90,'contains','corner shop','Corner Shop','Snacks',NULL,'user');
CREATE TABLE pipeline_meta (
    key   TEXT PRIMARY KEY,
    value TEXT
);
INSERT INTO "pipeline_meta" VALUES('schema_initialized_at','2026-12-30T20:26:57.806975+00:00');
INSERT INTO "pipeline_meta" VALUES('rules_revision','12');
INSERT INTO "pipeline_meta" VALUES('enriched_revision','12');
INSERT INTO "pipeline_meta" VALUES('enrichment_dirty','0');
INSERT INTO "pipeline_meta" VALUES('last_enriched_at','2026-12-30T20:26:58.365807+00:00');
CREATE TABLE raw_transactions (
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
INSERT INTO "raw_transactions" VALUES(1,'3a1ecf399e2ea6ee',0,'AUTOMATIC PAYMENT - THANK YOU',NULL,'01/10','AUTOMATIC PAYMENT - THANK YOU',501.0,'credit','payments_and_other_credits',NULL,'fc02409037487500');
INSERT INTO "raw_transactions" VALUES(2,'3a1ecf399e2ea6ee',1,'COSTCO WHSE',NULL,'01/05','COSTCO WHSE',20.25,'debit','purchase',NULL,'b11b8b246dd30799');
INSERT INTO "raw_transactions" VALUES(3,'3a1ecf399e2ea6ee',2,'AMAZON MKTPL',NULL,'01/11','AMAZON MKTPL',33.1,'debit','purchase',NULL,'74964c734d8f0d53');
INSERT INTO "raw_transactions" VALUES(4,'88bbc4a186fd1df7',0,'COSTCO WHSE',NULL,'01/05','COSTCO WHSE',20.25,'debit','purchase',NULL,'04043dee37d92f61');
INSERT INTO "raw_transactions" VALUES(5,'88bbc4a186fd1df7',1,'SHELL OIL',NULL,'01/09','SHELL OIL',44.0,'debit','purchase',NULL,'4d4a90d3e952c4c7');
INSERT INTO "raw_transactions" VALUES(6,'dfed18796cab1b2c',0,'DIRECT DEP ACME PAYROLL',NULL,'01/03','DIRECT DEP ACME PAYROLL',3000.0,'credit','deposits and additions',NULL,'125b3ec3d9e835bd');
INSERT INTO "raw_transactions" VALUES(7,'dfed18796cab1b2c',1,'CHASE CREDIT CRD AUTOPAY 1',NULL,'01/10','CHASE CREDIT CRD AUTOPAY 1',-501.0,'debit','electronic withdrawals',NULL,'618db2415bbab143');
INSERT INTO "raw_transactions" VALUES(8,'dfed18796cab1b2c',2,'Online Transfer to SAV',NULL,'01/12','Online Transfer to SAV',-200.0,'debit','electronic withdrawals',NULL,'079534e92fbb6391');
INSERT INTO "raw_transactions" VALUES(9,'dfed18796cab1b2c',3,'Zelle payment to JANE',NULL,'01/15','Zelle payment to JANE',-41.0,'debit','electronic withdrawals',NULL,'ff5e20c91039750e');
INSERT INTO "raw_transactions" VALUES(10,'dfed18796cab1b2c',4,'CITY RENT',NULL,'01/20','CITY RENT',-1500.0,'debit','electronic withdrawals',NULL,'a5b154595b5d6380');
INSERT INTO "raw_transactions" VALUES(11,'33fc93fb79c2c630',0,'ACH Direct Deposit CHASE',NULL,'01/12/2025','ACH Direct Deposit CHASE',200.0,'credit',NULL,NULL,'f0c2fcdd1c3d853c');
INSERT INTO "raw_transactions" VALUES(12,'33fc93fb79c2c630',1,'INTEREST',NULL,'01/25/2025','INTEREST',3.21,'credit',NULL,NULL,'df764d713dd2fbd3');
INSERT INTO "raw_transactions" VALUES(13,'47bec58c12a269a3',0,'CAPITAL ONE PYMT',NULL,'Jan 20 | Jan 20','CAPITAL ONE PYMT',50.0,'credit','payments_credits_adjustments',NULL,'a41bcda505133317');
INSERT INTO "raw_transactions" VALUES(14,'47bec58c12a269a3',1,'WHOLE FOODS MARKET',NULL,'Jan 8 | Jan 8','WHOLE FOODS MARKET',85.01,'debit','transactions',NULL,'be2e8ded4fa28b5c');
INSERT INTO "raw_transactions" VALUES(15,'e7b4a3ca35320bd5',0,'GUSTO PAY',NULL,'Jan 7, 2025','GUSTO PAY',750.0,'credit','checking',NULL,'72adba75fa0d1f6b');
INSERT INTO "raw_transactions" VALUES(16,'e7b4a3ca35320bd5',1,'To Savings',NULL,'Jan 8, 2025','To Savings',-100.0,'debit','checking',NULL,'371fbe805d5fa987');
INSERT INTO "raw_transactions" VALUES(17,'e7b4a3ca35320bd5',2,'From Checking',NULL,'Jan 8, 2025','From Checking',100.0,'credit','savings',NULL,'917f5032a38cd65f');
INSERT INTO "raw_transactions" VALUES(18,'e7b4a3ca35320bd5',3,'Interest earned',NULL,'Jan 31, 2025','Interest earned',1.5,'credit','savings',NULL,'de6ca4a6516802ce');
INSERT INTO "raw_transactions" VALUES(19,'0762414be6fbb19f',0,'AUTOMATIC PAYMENT - THANK YOU',NULL,'02/10','AUTOMATIC PAYMENT - THANK YOU',502.0,'credit','payments_and_other_credits',NULL,'1fbbac50e0f9cee3');
INSERT INTO "raw_transactions" VALUES(20,'0762414be6fbb19f',1,'UNKNOWN PLACE 12',NULL,'02/05','UNKNOWN PLACE 12',9.99,'debit','purchase',NULL,'7fcb64f72e97405f');
INSERT INTO "raw_transactions" VALUES(21,'9df045c10746c74e',0,'DIRECT DEP ACME PAYROLL',NULL,'02/03','DIRECT DEP ACME PAYROLL',3000.0,'credit','deposits and additions',NULL,'663ce04afdcb5aa5');
INSERT INTO "raw_transactions" VALUES(22,'9df045c10746c74e',1,'CHASE CREDIT CRD AUTOPAY 1',NULL,'02/10','CHASE CREDIT CRD AUTOPAY 1',-502.0,'debit','electronic withdrawals',NULL,'919223744736dd23');
INSERT INTO "raw_transactions" VALUES(23,'9df045c10746c74e',2,'Online Transfer to SAV',NULL,'02/12','Online Transfer to SAV',-200.0,'debit','electronic withdrawals',NULL,'3454b8a6d34f8d80');
INSERT INTO "raw_transactions" VALUES(24,'9df045c10746c74e',3,'Zelle payment to JANE',NULL,'02/15','Zelle payment to JANE',-42.0,'debit','electronic withdrawals',NULL,'3377c4eaf7a228e0');
INSERT INTO "raw_transactions" VALUES(25,'9df045c10746c74e',4,'CITY RENT',NULL,'02/20','CITY RENT',-1500.0,'debit','electronic withdrawals',NULL,'e7bc432347c40dc6');
INSERT INTO "raw_transactions" VALUES(26,'3d1577d6ff61e28b',0,'PAYMENT',NULL,'02/20/25','PAYMENT',30.0,'credit','payments','1000000001','ed099b8edf93b767');
INSERT INTO "raw_transactions" VALUES(27,'3d1577d6ff61e28b',1,'CAMPUS CAFE',NULL,'02/08/25','CAMPUS CAFE',12.5,'debit','charges','1000000000','e8e06d5f174bfccb');
INSERT INTO "raw_transactions" VALUES(28,'7d718e2b8cda47eb',0,'ONLINE TRANSFER CHASE',NULL,'02/12/2025','ONLINE TRANSFER CHASE',200.0,'credit',NULL,NULL,'accc196b8b1a8f1a');
INSERT INTO "raw_transactions" VALUES(29,'7d718e2b8cda47eb',1,'CORNER SHOP',NULL,'02/14/2025','CORNER SHOP',-8.0,'debit',NULL,NULL,'4e35f04e3d27321d');
INSERT INTO "raw_transactions" VALUES(30,'064b31624a70940f',0,'GUSTO PAY',NULL,'Feb 7, 2025','GUSTO PAY',750.0,'credit','checking',NULL,'31765ea647dcb19d');
INSERT INTO "raw_transactions" VALUES(31,'064b31624a70940f',1,'Interest earned',NULL,'Feb 28, 2025','Interest earned',1.75,'credit','savings',NULL,'6d136ed96514172f');
INSERT INTO "raw_transactions" VALUES(32,'1dac83e4e4268f10',0,'DIRECT DEP ACME PAYROLL',NULL,'04/03','DIRECT DEP ACME PAYROLL',3000.0,'credit','deposits and additions',NULL,'d8ee7fd40e835ed9');
INSERT INTO "raw_transactions" VALUES(33,'1dac83e4e4268f10',1,'CHASE CREDIT CRD AUTOPAY 1',NULL,'04/10','CHASE CREDIT CRD AUTOPAY 1',-504.0,'debit','electronic withdrawals',NULL,'e066007c352b8990');
INSERT INTO "raw_transactions" VALUES(34,'1dac83e4e4268f10',2,'Online Transfer to SAV',NULL,'04/12','Online Transfer to SAV',-200.0,'debit','electronic withdrawals',NULL,'6be9c7ad4c8117c6');
INSERT INTO "raw_transactions" VALUES(35,'1dac83e4e4268f10',3,'Zelle payment to JANE',NULL,'04/15','Zelle payment to JANE',-44.0,'debit','electronic withdrawals',NULL,'1e798f02f18c03f9');
INSERT INTO "raw_transactions" VALUES(36,'1dac83e4e4268f10',4,'CITY RENT',NULL,'04/20','CITY RENT',-1500.0,'debit','electronic withdrawals',NULL,'ad986950b162c13f');
INSERT INTO "raw_transactions" VALUES(37,'2705b580f9c0850e',0,'GROCER',NULL,'01/03/2025','GROCER',50.0,'debit',NULL,'1','921b70ca2565eec1');
INSERT INTO "raw_transactions" VALUES(38,'2705b580f9c0850e',1,'PENDING DINER',NULL,'01/20/2025','PENDING DINER',40.0,'debit',NULL,NULL,'47195a64832631fe');
INSERT INTO "raw_transactions" VALUES(39,'2705b580f9c0850e',2,'PENDING CAFE',NULL,'01/22/2025','PENDING CAFE',7.0,'debit',NULL,NULL,'bd9f5da9c0946060');
INSERT INTO "raw_transactions" VALUES(40,'2705b580f9c0850e',3,'FURNITURE',NULL,'01/28/2025','FURNITURE',200.0,'debit',NULL,'2','510d17343a7d711a');
INSERT INTO "raw_transactions" VALUES(41,'8d73ef4be2afc197',0,'BOOKS',NULL,'01/15/2025','BOOKS',25.0,'debit',NULL,'3','f2c0854c71276d0a');
INSERT INTO "raw_transactions" VALUES(42,'8d73ef4be2afc197',1,'DINER 0042 NY',NULL,'01/20/2025','DINER 0042 NY',40.0,'debit',NULL,NULL,'34aa74fc81ff0134');
INSERT INTO "raw_transactions" VALUES(43,'8d73ef4be2afc197',2,'CAFE 17',NULL,'01/22/2025','CAFE 17',7.0,'debit',NULL,NULL,'bd9f5da9c0946060');
INSERT INTO "raw_transactions" VALUES(44,'8d73ef4be2afc197',3,'FURNITURE',NULL,'01/28/2025','FURNITURE',200.0,'debit',NULL,'2','510d17343a7d711a');
INSERT INTO "raw_transactions" VALUES(45,'8d73ef4be2afc197',4,'SHOES',NULL,'02/09/2025','SHOES',80.0,'debit',NULL,'4','3bbbe46367f8fb01');
INSERT INTO "raw_transactions" VALUES(46,'ca762d41af326eea',0,'SHOES',NULL,'02/09/2025','SHOES',80.0,'debit',NULL,'4','3bbbe46367f8fb01');
INSERT INTO "raw_transactions" VALUES(47,'ca762d41af326eea',1,'AUTOPAY PAYMENT',NULL,'03/01/2025','AUTOPAY PAYMENT',300.0,'credit',NULL,'5','a74499c47cdb6745');
INSERT INTO "raw_transactions" VALUES(48,'ca762d41af326eea',2,'LAMP',NULL,'03/04/2025','LAMP',15.0,'debit',NULL,'6','b92b5cca49412cc2');
INSERT INTO "raw_transactions" VALUES(49,'ad59428fbdb3a135',0,'HOTEL',NULL,'01/06','HOTEL',310.0,'debit','purchase',NULL,'9a3e9a6bb6704f88');
INSERT INTO "raw_transactions" VALUES(50,'13ab69516dc3b5f6',0,'GUSTO PAY',NULL,'Mar 7, 2025','GUSTO PAY',10.0,'credit','checking',NULL,'b66fb49c31377daa');
INSERT INTO "raw_transactions" VALUES(51,'13ab69516dc3b5f6',1,'Interest earned',NULL,'Mar 8, 2025','Interest earned',5.0,'credit','savings',NULL,'7748aa2f896fd7e1');
CREATE TABLE removed_files (
    file_hash  TEXT PRIMARY KEY,
    removed_at TEXT NOT NULL DEFAULT (datetime('now'))
);
INSERT INTO "removed_files" VALUES('16c4ea81d0c73047665667995733978680d0ae50ec92b9d4dd31cfe84cd05f8b','2026-12-30 20:26:58');
CREATE TABLE schema_versions (
    version INTEGER NOT NULL
);
INSERT INTO "schema_versions" VALUES(4);
CREATE TABLE source_files (
    file_hash                   TEXT PRIMARY KEY,
    relative_path               TEXT NOT NULL,
    institution                 TEXT NOT NULL,
    account_name                TEXT NOT NULL,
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
INSERT INTO "source_files" VALUES('c57f24a27410ad3f48100a9527d4ec54f601b6b1170c24949ba9ef96adc021d8','chase/credit/2025/20250131-statements-1111-.pdf','chase','credit','parsed',NULL,'2026-12-30T20:26:57.891952+00:00','enriched','2026-12-30T20:26:58.361052+00:00',3,0,0,'2026-12-30 20:26:57');
INSERT INTO "source_files" VALUES('3dadd8697dbf84edccc7e07e6e6535ea0dc5fa2e85e0b0eab41a68b287df68df','chase/credit/2025/20250131-statements-2222-.pdf','chase','credit','parsed',NULL,'2026-12-30T20:26:57.893809+00:00','enriched','2026-12-30T20:26:58.361287+00:00',2,0,0,'2026-12-30 20:26:57');
INSERT INTO "source_files" VALUES('640cc83aec1101e382c3e38e84d133c03f8432909a924fd50a44793dc81b7ce5','chase/checking/2025/20250131-statements-5555-.pdf','chase','checking','parsed',NULL,'2026-12-30T20:26:57.894917+00:00','enriched','2026-12-30T20:26:58.361721+00:00',5,2,0,'2026-12-30 20:26:57');
INSERT INTO "source_files" VALUES('508f505737835dc34496e2fc8330a089bc44cf5157b080301559b869253b92db','wealthfront/cash/2025/STATEMENT_2025-01_example.pdf','wealthfront','cash','parsed',NULL,'2026-12-30T20:26:57.896136+00:00','enriched','2026-12-30T20:26:58.361946+00:00',2,0,0,'2026-12-30 20:26:57');
INSERT INTO "source_files" VALUES('b7e9dfa8b82a53cb738e3bdd27337fdda999fcf07d39d10e593fbe27c284069f','capitalone/credit/2025/Statement_012025_9000.pdf','capitalone','credit','parsed',NULL,'2026-12-30T20:26:57.897277+00:00','enriched','2026-12-30T20:26:58.362225+00:00',2,0,0,'2026-12-30 20:26:57');
INSERT INTO "source_files" VALUES('00cd6b7aec02cf4e1cc28ea89b3ea74f52922bdd2e1716c49fafadae33b7a139','sofi/bank/2025/sofi-jan.pdf','sofi','bank','parsed',NULL,'2026-12-30T20:26:57.898465+00:00','enriched','2026-12-30T20:26:58.362545+00:00',4,2,0,'2026-12-30 20:26:57');
INSERT INTO "source_files" VALUES('f4ed3e3395ccff832c39ff5b59d86551d9fde19abc2266d7dd2711ab5cda1a6f','chase/credit/2025/20250228-statements-2222-.pdf','chase','credit','parsed',NULL,'2026-12-30T20:26:57.899741+00:00','enriched','2026-12-30T20:26:58.362701+00:00',2,0,1,'2026-12-30 20:26:57');
INSERT INTO "source_files" VALUES('b49e30b6e46f576f5e7c60d5d8428b3192e9a34a186bb222733e00c7cbcb9bfa','chase/checking/2025/20250228-statements-5555-.pdf','chase','checking','parsed',NULL,'2026-12-30T20:26:57.900818+00:00','enriched','2026-12-30T20:26:58.363115+00:00',5,2,0,'2026-12-30 20:26:57');
INSERT INTO "source_files" VALUES('8d33615382991249f19a08c4498d83818646449f4f4ec7c5048e3ef527bef951','deserve/credit/2025/February_2025_STATEMENT.pdf','deserve','credit','parsed',NULL,'2026-12-30T20:26:57.901940+00:00','enriched','2026-12-30T20:26:58.363361+00:00',2,1,1,'2026-12-30 20:26:57');
INSERT INTO "source_files" VALUES('1d2166472aef1547abc7b0aaa03ca273cf4de435b6954fcd5b6b63b342eeaf84','wealthfront/cash_greendot/2025/GREEN_DOT_STATEMENT_2025-02_example.pdf','wealthfront','cash_greendot','parsed',NULL,'2026-12-30T20:26:57.903161+00:00','enriched','2026-12-30T20:26:58.363509+00:00',2,0,0,'2026-12-30 20:26:57');
INSERT INTO "source_files" VALUES('d132a23febc55bc6c6bc08f41fb40446832688d28cc00d0fcf50268a063c6136','sofi/bank/2025/sofi-feb.pdf','sofi','bank','parsed',NULL,'2026-12-30T20:26:57.904356+00:00','enriched','2026-12-30T20:26:58.363640+00:00',2,0,0,'2026-12-30 20:26:57');
INSERT INTO "source_files" VALUES('1557f6e3f60cbc29bf8d273132b7489eaf3b77847cceec408c5cbee7310d351d','chase/checking/2025/20250430-statements-5555-.pdf','chase','checking','parsed',NULL,'2026-12-30T20:26:57.905479+00:00','enriched','2026-12-30T20:26:58.364041+00:00',5,2,0,'2026-12-30 20:26:57');
INSERT INTO "source_files" VALUES('10d18850d195af566ef905a88d6a4d51d293e64bcc42bca61aadd56ced1efcf9','amex/credit/2025/a.csv','amex','credit','parsed',NULL,'2026-12-30T20:26:57.944013+00:00','enriched','2026-12-30T20:26:58.364356+00:00',2,2,2,'2026-12-30 20:26:57');
INSERT INTO "source_files" VALUES('9d6af2eebac0a4eb4ac29585cca3272bce9b3d0d664825cf2454b15051b1d3d1','amex/credit/2025/b.csv','amex','credit','parsed',NULL,'2026-12-30T20:26:57.983132+00:00','enriched','2026-12-30T20:26:58.364873+00:00',4,4,3,'2026-12-30 20:26:57');
INSERT INTO "source_files" VALUES('0b2becde9030c4e0459343a8d64697cea6592a0ed5776f20f523c70abaa18c00','amex/credit/2025/c.csv','amex','credit','parsed',NULL,'2026-12-30T20:26:58.019498+00:00','enriched','2026-12-30T20:26:58.365293+00:00',3,3,1,'2026-12-30 20:26:58');
INSERT INTO "source_files" VALUES('aba66c8d2b65f33afff25e0c92b704d4143c8e17aba6cd2ad510bf6e31356294','chase/credit-7777/2025/20250131-statements-7777-.pdf','chase','credit-7777','parsed',NULL,'2026-12-30T20:26:58.061058+00:00','enriched','2026-12-30T20:26:58.365461+00:00',1,1,0,'2026-12-30 20:26:58');
INSERT INTO "source_files" VALUES('c851b1e6fb6f011691b3676544684bd169004d7ffcbcb0270fda4403b69a688b','sofi/bank-4567/2025/sofi-joint.pdf','sofi','bank-4567','parsed',NULL,'2026-12-30T20:26:58.102945+00:00','enriched','2026-12-30T20:26:58.365572+00:00',2,0,0,'2026-12-30 20:26:58');
DELETE FROM "sqlite_sequence";
INSERT INTO "sqlite_sequence" VALUES('merchant_rules',176);
INSERT INTO "sqlite_sequence" VALUES('category_rules',25);
INSERT INTO "sqlite_sequence" VALUES('accounts',51);
INSERT INTO "sqlite_sequence" VALUES('raw_transactions',52);
CREATE TABLE statements (
    id                  TEXT PRIMARY KEY,
    source_file_hash    TEXT NOT NULL REFERENCES source_files(file_hash) ON DELETE CASCADE,
    institution         TEXT NOT NULL,
    account_name        TEXT NOT NULL,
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
INSERT INTO "statements" VALUES('3a1ecf399e2ea6ee','c57f24a27410ad3f48100a9527d4ec54f601b6b1170c24949ba9ef96adc021d8','chase','credit','credit','2025-01-01','2025-01-31',900.0,452.35,NULL,NULL,'chase_credit_pdf','0.1.0','2026-12-30 20:26:57','1111');
INSERT INTO "statements" VALUES('88bbc4a186fd1df7','3dadd8697dbf84edccc7e07e6e6535ea0dc5fa2e85e0b0eab41a68b287df68df','chase','credit','credit','2025-01-01','2025-01-31',100.0,164.25,NULL,NULL,'chase_credit_pdf','0.1.0','2026-12-30 20:26:57','2222');
INSERT INTO "statements" VALUES('dfed18796cab1b2c','640cc83aec1101e382c3e38e84d133c03f8432909a924fd50a44793dc81b7ce5','chase','checking','checking','2025-01-01','2025-01-31',1000.0,1758.0,NULL,NULL,'chase_checking_pdf','0.4.0','2026-12-30 20:26:57','5555');
INSERT INTO "statements" VALUES('33fc93fb79c2c630','508f505737835dc34496e2fc8330a089bc44cf5157b080301559b869253b92db','wealthfront','cash','cash','2025-01-01','2025-01-31',100.0,303.21,NULL,NULL,'wealthfront_cash_pdf','0.2.0','2026-12-30 20:26:57','TEST');
INSERT INTO "statements" VALUES('47bec58c12a269a3','b7e9dfa8b82a53cb738e3bdd27337fdda999fcf07d39d10e593fbe27c284069f','capitalone','credit','credit','2025-01-01','2025-01-31',50.0,85.01,NULL,NULL,'capital_one_credit_pdf','0.1.0','2026-12-30 20:26:57','9000');
INSERT INTO "statements" VALUES('e7b4a3ca35320bd5','00cd6b7aec02cf4e1cc28ea89b3ea74f52922bdd2e1716c49fafadae33b7a139','sofi','bank','bank','2025-01-01','2025-01-31',NULL,NULL,NULL,NULL,'sofi_pdf','0.1.0','2026-12-30 20:26:57','4567,8901');
INSERT INTO "statements" VALUES('0762414be6fbb19f','f4ed3e3395ccff832c39ff5b59d86551d9fde19abc2266d7dd2711ab5cda1a6f','chase','credit','credit','2025-02-01','2025-02-28',900.0,407.99,NULL,NULL,'chase_credit_pdf','0.1.0','2026-12-30 20:26:57','2222');
INSERT INTO "statements" VALUES('9df045c10746c74e','b49e30b6e46f576f5e7c60d5d8428b3192e9a34a186bb222733e00c7cbcb9bfa','chase','checking','checking','2025-02-01','2025-02-28',1000.0,1756.0,NULL,NULL,'chase_checking_pdf','0.4.0','2026-12-30 20:26:57','5555');
INSERT INTO "statements" VALUES('3d1577d6ff61e28b','8d33615382991249f19a08c4498d83818646449f4f4ec7c5048e3ef527bef951','deserve','credit','credit','2025-02-01','2025-02-28',30.0,12.5,NULL,NULL,'deserve_credit_pdf','0.1.0','2026-12-30 20:26:57','3961');
INSERT INTO "statements" VALUES('7d718e2b8cda47eb','1d2166472aef1547abc7b0aaa03ca273cf4de435b6954fcd5b6b63b342eeaf84','wealthfront','cash_greendot','cash','2025-02-01','2025-02-28',NULL,NULL,NULL,NULL,'wealthfront_greendot_pdf','0.2.0','2026-12-30 20:26:57',NULL);
INSERT INTO "statements" VALUES('064b31624a70940f','d132a23febc55bc6c6bc08f41fb40446832688d28cc00d0fcf50268a063c6136','sofi','bank','bank','2025-02-01','2025-02-28',NULL,NULL,NULL,NULL,'sofi_pdf','0.1.0','2026-12-30 20:26:57','4567,8901');
INSERT INTO "statements" VALUES('1dac83e4e4268f10','1557f6e3f60cbc29bf8d273132b7489eaf3b77847cceec408c5cbee7310d351d','chase','checking','checking','2025-04-01','2025-04-30',1000.0,1752.0,NULL,NULL,'chase_checking_pdf','0.4.0','2026-12-30 20:26:57','5555');
INSERT INTO "statements" VALUES('2705b580f9c0850e','10d18850d195af566ef905a88d6a4d51d293e64bcc42bca61aadd56ced1efcf9','amex','credit','credit','2025-01-03','2025-01-28',NULL,NULL,NULL,NULL,'amex_credit_csv','0.1.0','2026-12-30 20:26:57',NULL);
INSERT INTO "statements" VALUES('8d73ef4be2afc197','9d6af2eebac0a4eb4ac29585cca3272bce9b3d0d664825cf2454b15051b1d3d1','amex','credit','credit','2025-01-15','2025-02-09',NULL,NULL,NULL,NULL,'amex_credit_csv','0.1.0','2026-12-30 20:26:57',NULL);
INSERT INTO "statements" VALUES('ca762d41af326eea','0b2becde9030c4e0459343a8d64697cea6592a0ed5776f20f523c70abaa18c00','amex','credit','credit','2025-02-09','2025-03-04',NULL,NULL,NULL,NULL,'amex_credit_csv','0.1.0','2026-12-30 20:26:58',NULL);
INSERT INTO "statements" VALUES('ad59428fbdb3a135','aba66c8d2b65f33afff25e0c92b704d4143c8e17aba6cd2ad510bf6e31356294','chase','credit-7777','credit','2025-01-01','2025-01-31',100.0,410.0,NULL,NULL,'chase_credit_pdf','0.1.0','2026-12-30 20:26:58','7777');
INSERT INTO "statements" VALUES('13ab69516dc3b5f6','c851b1e6fb6f011691b3676544684bd169004d7ffcbcb0270fda4403b69a688b','sofi','bank-4567','bank','2025-03-01','2025-03-31',NULL,NULL,NULL,NULL,'sofi_pdf','0.1.0','2026-12-30 20:26:58','4567,8901');
CREATE TABLE transactions (
    transaction_id                  TEXT PRIMARY KEY,
    source_file_hash                TEXT NOT NULL REFERENCES source_files(file_hash) ON DELETE CASCADE,
    statement_id                    TEXT REFERENCES statements(id) ON DELETE CASCADE,
    institution                     TEXT NOT NULL,
    account_name                    TEXT NOT NULL,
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
INSERT INTO "transactions" VALUES('74964c734d8f0d53','c57f24a27410ad3f48100a9527d4ec54f601b6b1170c24949ba9ef96adc021d8','3a1ecf399e2ea6ee','chase','credit','credit','2025-01-01','2025-01-31','2025-01-11',NULL,'AMAZON MKTPL','AMAZON MKTPL',-33.1,'USD','debit','unknown',NULL,'Shopping','Online Shopping','Amazon',0.95,'amazon',0.9,'amazon',NULL,0,0,NULL,NULL,'chase_credit_pdf','0.1.0','2026-12-30T12:26:57.891591','2026-12-30T12:26:58.360973');
INSERT INTO "transactions" VALUES('b11b8b246dd30799','c57f24a27410ad3f48100a9527d4ec54f601b6b1170c24949ba9ef96adc021d8','3a1ecf399e2ea6ee','chase','credit','credit','2025-01-01','2025-01-31','2025-01-05',NULL,'COSTCO WHSE','COSTCO WHSE',-20.25,'USD','debit','unknown',NULL,'Groceries',NULL,'Costco',0.95,'costco',0.9,'costco',NULL,0,0,NULL,NULL,'chase_credit_pdf','0.1.0','2026-12-30T12:26:57.891591','2026-12-30T12:26:58.361008');
INSERT INTO "transactions" VALUES('fc02409037487500','c57f24a27410ad3f48100a9527d4ec54f601b6b1170c24949ba9ef96adc021d8','3a1ecf399e2ea6ee','chase','credit','credit','2025-01-01','2025-01-31','2025-01-10',NULL,'AUTOMATIC PAYMENT - THANK YOU','AUTOMATIC PAYMENT - THANK YOU',501.0,'USD','credit','payment',NULL,'Credit Card Payment',NULL,'Chase',0.95,'chase_autopay',0.9,'chase_autopay',NULL,1,1,'dcda8be7ceb8',1.0,'chase_credit_pdf','0.1.0','2026-12-30T12:26:57.891591','2026-12-30T12:26:58.361035');
INSERT INTO "transactions" VALUES('04043dee37d92f61','3dadd8697dbf84edccc7e07e6e6535ea0dc5fa2e85e0b0eab41a68b287df68df','88bbc4a186fd1df7','chase','credit','credit','2025-01-01','2025-01-31','2025-01-05',NULL,'COSTCO WHSE','COSTCO WHSE',-20.25,'USD','debit','unknown',NULL,'Groceries',NULL,'Costco',0.95,'costco',0.9,'costco',NULL,0,0,NULL,NULL,'chase_credit_pdf','0.1.0','2026-12-30T12:26:57.893723','2026-12-30T12:26:58.361234');
INSERT INTO "transactions" VALUES('4d4a90d3e952c4c7','3dadd8697dbf84edccc7e07e6e6535ea0dc5fa2e85e0b0eab41a68b287df68df','88bbc4a186fd1df7','chase','credit','credit','2025-01-01','2025-01-31','2025-01-09',NULL,'SHELL OIL','SHELL OIL',-44.0,'USD','debit','unknown',NULL,'Gifts',NULL,'Shell',0.95,'shell',1.0,'override:category-review:4d4a90d3e952c4c7',NULL,0,0,NULL,NULL,'chase_credit_pdf','0.1.0','2026-12-30T12:26:57.893723','2026-12-30T12:26:58.361266');
INSERT INTO "transactions" VALUES('079534e92fbb6391','640cc83aec1101e382c3e38e84d133c03f8432909a924fd50a44793dc81b7ce5','dfed18796cab1b2c','chase','checking','checking','2025-01-01','2025-01-31','2025-01-12',NULL,'Online Transfer to SAV','Online Transfer to SAV',-200.0,'USD','debit','transfer',NULL,'Transfers','Bank Transfer','Bank Transfer',0.95,'online_transfer',0.85,'transfer_bank_internal',NULL,1,0,NULL,NULL,'chase_checking_pdf','0.4.0','2026-12-30T12:26:57.894814','2026-12-30T12:26:58.361392');
INSERT INTO "transactions" VALUES('125b3ec3d9e835bd','640cc83aec1101e382c3e38e84d133c03f8432909a924fd50a44793dc81b7ce5','dfed18796cab1b2c','chase','checking','checking','2025-01-01','2025-01-31','2025-01-03',NULL,'DIRECT DEP ACME PAYROLL','DIRECT DEP ACME PAYROLL',3000.0,'USD','credit','deposit',NULL,'Income','Payroll','Direct Dep Acme Payroll',0.3,NULL,0.95,'income_payroll',NULL,0,0,NULL,NULL,'chase_checking_pdf','0.4.0','2026-12-30T12:26:57.894814','2026-12-30T12:26:58.361426');
INSERT INTO "transactions" VALUES('618db2415bbab143','640cc83aec1101e382c3e38e84d133c03f8432909a924fd50a44793dc81b7ce5','dfed18796cab1b2c','chase','checking','checking','2025-01-01','2025-01-31','2025-01-10',NULL,'CHASE CREDIT CRD AUTOPAY 1','CHASE CREDIT CRD AUTOPAY 1',-501.0,'USD','debit','ach',NULL,'Credit Card Payment',NULL,'Chase',0.95,'chase_autopay',0.9,'chase_autopay',NULL,1,1,'dcda8be7ceb8',1.0,'chase_checking_pdf','0.4.0','2026-12-30T12:26:57.894814','2026-12-30T12:26:58.361569');
INSERT INTO "transactions" VALUES('a5b154595b5d6380','640cc83aec1101e382c3e38e84d133c03f8432909a924fd50a44793dc81b7ce5','dfed18796cab1b2c','chase','checking','checking','2025-01-01','2025-01-31','2025-01-20',NULL,'CITY RENT','CITY RENT',-1500.0,'USD','debit','ach',NULL,'Housing',NULL,'City Rent',0.3,NULL,NULL,'rent',NULL,0,0,NULL,NULL,'chase_checking_pdf','0.4.0','2026-12-30T12:26:57.894814','2026-12-30T12:26:58.361595');
INSERT INTO "transactions" VALUES('ff5e20c91039750e','640cc83aec1101e382c3e38e84d133c03f8432909a924fd50a44793dc81b7ce5','dfed18796cab1b2c','chase','checking','checking','2025-01-01','2025-01-31','2025-01-15',NULL,'Zelle payment to JANE','Zelle payment to JANE',-41.0,'USD','debit','transfer',NULL,'Transfers','Zelle','Jane',1.0,'override:m2',0.95,'transfer_zelle',NULL,0,0,NULL,NULL,'chase_checking_pdf','0.4.0','2026-12-30T12:26:57.894814','2026-12-30T12:26:58.361702');
INSERT INTO "transactions" VALUES('df764d713dd2fbd3','508f505737835dc34496e2fc8330a089bc44cf5157b080301559b869253b92db','33fc93fb79c2c630','wealthfront','cash','cash','2025-01-01','2025-01-31','2025-01-25',NULL,'INTEREST','INTEREST',3.21,'USD','credit','interest',NULL,'Interest',NULL,'Wealthfront',0.7,'fuzzy:wf_interest',0.95,'interest_payment',NULL,0,0,NULL,NULL,'wealthfront_cash_pdf','0.2.0','2026-12-30T12:26:57.896085','2026-12-30T12:26:58.361829');
INSERT INTO "transactions" VALUES('f0c2fcdd1c3d853c','508f505737835dc34496e2fc8330a089bc44cf5157b080301559b869253b92db','33fc93fb79c2c630','wealthfront','cash','cash','2025-01-01','2025-01-31','2025-01-12',NULL,'ACH Direct Deposit CHASE','ACH Direct Deposit CHASE',200.0,'USD','credit','ach',NULL,'Income','Payroll','Wealthfront',0.7,'fuzzy:wf_ach_transfer',0.95,'income_payroll',NULL,0,0,NULL,NULL,'wealthfront_cash_pdf','0.2.0','2026-12-30T12:26:57.896085','2026-12-30T12:26:58.361885');
INSERT INTO "transactions" VALUES('a41bcda505133317','b7e9dfa8b82a53cb738e3bdd27337fdda999fcf07d39d10e593fbe27c284069f','47bec58c12a269a3','capitalone','credit','credit','2025-01-01','2025-01-31','2025-01-20',NULL,'CAPITAL ONE PYMT','CAPITAL ONE PYMT',50.0,'USD','credit','unknown',NULL,'Credit Card Payment',NULL,'Capital One',0.552,'fuzzy:capital_one_autopay',0.497,'fuzzy:capital_one_autopay',NULL,0,1,NULL,NULL,'capital_one_credit_pdf','0.1.0','2026-12-30T12:26:57.897217','2026-12-30T12:26:58.362080');
INSERT INTO "transactions" VALUES('be2e8ded4fa28b5c','b7e9dfa8b82a53cb738e3bdd27337fdda999fcf07d39d10e593fbe27c284069f','47bec58c12a269a3','capitalone','credit','credit','2025-01-01','2025-01-31','2025-01-08',NULL,'WHOLE FOODS MARKET','WHOLE FOODS MARKET',-85.01,'USD','debit','unknown',NULL,'Groceries',NULL,'Whole Foods',0.95,'whole_foods',0.9,'whole_foods',NULL,0,0,NULL,NULL,'capital_one_credit_pdf','0.1.0','2026-12-30T12:26:57.897217','2026-12-30T12:26:58.362206');
INSERT INTO "transactions" VALUES('371fbe805d5fa987','00cd6b7aec02cf4e1cc28ea89b3ea74f52922bdd2e1716c49fafadae33b7a139','e7b4a3ca35320bd5','sofi','bank','bank','2025-01-01','2025-01-31','2025-01-08',NULL,'To Savings','To Savings',-100.0,'USD','debit','check',NULL,'FromSofi',NULL,'To Savings',0.3,NULL,NULL,'bank',NULL,0,0,NULL,NULL,'sofi_pdf','0.1.0','2026-12-30T12:26:57.898392','2026-12-30T12:26:58.362318');
INSERT INTO "transactions" VALUES('72adba75fa0d1f6b','00cd6b7aec02cf4e1cc28ea89b3ea74f52922bdd2e1716c49fafadae33b7a139','e7b4a3ca35320bd5','sofi','bank','bank','2025-01-01','2025-01-31','2025-01-07',NULL,'GUSTO PAY','GUSTO PAY',750.0,'USD','credit','check',NULL,'Income','Payroll','Gusto',0.95,'gusto_payroll',0.9,'gusto_payroll',NULL,0,0,NULL,NULL,'sofi_pdf','0.1.0','2026-12-30T12:26:57.898392','2026-12-30T12:26:58.362422');
INSERT INTO "transactions" VALUES('917f5032a38cd65f','00cd6b7aec02cf4e1cc28ea89b3ea74f52922bdd2e1716c49fafadae33b7a139','e7b4a3ca35320bd5','sofi','savings','savings','2025-01-01','2025-01-31','2025-01-08',NULL,'From Checking','From Checking',100.0,'USD','credit','unknown',NULL,'FromSofi',NULL,'From',0.3,NULL,NULL,'bank',NULL,0,0,NULL,NULL,'sofi_pdf','0.1.0','2026-12-30T12:26:57.898392','2026-12-30T12:26:58.362444');
INSERT INTO "transactions" VALUES('de6ca4a6516802ce','00cd6b7aec02cf4e1cc28ea89b3ea74f52922bdd2e1716c49fafadae33b7a139','e7b4a3ca35320bd5','sofi','savings','savings','2025-01-01','2025-01-31','2025-01-31',NULL,'Interest earned','Interest earned',1.5,'USD','credit','interest',NULL,'Interest',NULL,'SoFi',0.95,'sofi_interest',0.9,'sofi_interest',NULL,0,0,NULL,NULL,'sofi_pdf','0.1.0','2026-12-30T12:26:57.898392','2026-12-30T12:26:58.362530');
INSERT INTO "transactions" VALUES('1fbbac50e0f9cee3','f4ed3e3395ccff832c39ff5b59d86551d9fde19abc2266d7dd2711ab5cda1a6f','0762414be6fbb19f','chase','credit','credit','2025-02-01','2025-02-28','2025-02-10',NULL,'AUTOMATIC PAYMENT - THANK YOU','AUTOMATIC PAYMENT - THANK YOU',502.0,'USD','credit','payment',NULL,'Credit Card Payment',NULL,'Chase',0.95,'chase_autopay',0.9,'chase_autopay',NULL,1,1,'76008b623214',1.0,'chase_credit_pdf','0.1.0','2026-12-30T12:26:57.899642','2026-12-30T12:26:58.362641');
INSERT INTO "transactions" VALUES('7fcb64f72e97405f','f4ed3e3395ccff832c39ff5b59d86551d9fde19abc2266d7dd2711ab5cda1a6f','0762414be6fbb19f','chase','credit','credit','2025-02-01','2025-02-28','2025-02-05',NULL,'UNKNOWN PLACE 12','UNKNOWN PLACE 12',-9.99,'USD','debit','unknown',NULL,'Uncategorized',NULL,'Known',1.0,'override:m1',0.0,NULL,NULL,0,0,NULL,NULL,'chase_credit_pdf','0.1.0','2026-12-30T12:26:57.899642','2026-12-30T12:26:58.362667');
INSERT INTO "transactions" VALUES('3377c4eaf7a228e0','b49e30b6e46f576f5e7c60d5d8428b3192e9a34a186bb222733e00c7cbcb9bfa','9df045c10746c74e','chase','checking','checking','2025-02-01','2025-02-28','2025-02-15',NULL,'Zelle payment to JANE','Zelle payment to JANE',-42.0,'USD','debit','transfer',NULL,'Transfers','Zelle','Jane',1.0,'override:m2',0.95,'transfer_zelle',NULL,0,0,NULL,NULL,'chase_checking_pdf','0.4.0','2026-12-30T12:26:57.900692','2026-12-30T12:26:58.362796');
INSERT INTO "transactions" VALUES('3454b8a6d34f8d80','b49e30b6e46f576f5e7c60d5d8428b3192e9a34a186bb222733e00c7cbcb9bfa','9df045c10746c74e','chase','checking','checking','2025-02-01','2025-02-28','2025-02-12',NULL,'Online Transfer to SAV','Online Transfer to SAV',-200.0,'USD','debit','transfer',NULL,'Transfers','Bank Transfer','Bank Transfer',0.95,'online_transfer',0.85,'transfer_bank_internal',NULL,1,0,'e397a66e129b',1.0,'chase_checking_pdf','0.4.0','2026-12-30T12:26:57.900692','2026-12-30T12:26:58.362825');
INSERT INTO "transactions" VALUES('663ce04afdcb5aa5','b49e30b6e46f576f5e7c60d5d8428b3192e9a34a186bb222733e00c7cbcb9bfa','9df045c10746c74e','chase','checking','checking','2025-02-01','2025-02-28','2025-02-03',NULL,'DIRECT DEP ACME PAYROLL','DIRECT DEP ACME PAYROLL',3000.0,'USD','credit','deposit',NULL,'Income','Payroll','Direct Dep Acme Payroll',0.3,NULL,0.95,'income_payroll',NULL,0,0,NULL,NULL,'chase_checking_pdf','0.4.0','2026-12-30T12:26:57.900692','2026-12-30T12:26:58.362859');
INSERT INTO "transactions" VALUES('919223744736dd23','b49e30b6e46f576f5e7c60d5d8428b3192e9a34a186bb222733e00c7cbcb9bfa','9df045c10746c74e','chase','checking','checking','2025-02-01','2025-02-28','2025-02-10',NULL,'CHASE CREDIT CRD AUTOPAY 1','CHASE CREDIT CRD AUTOPAY 1',-502.0,'USD','debit','ach',NULL,'Credit Card Payment',NULL,'Chase',0.95,'chase_autopay',0.9,'chase_autopay',NULL,1,1,'76008b623214',1.0,'chase_checking_pdf','0.4.0','2026-12-30T12:26:57.900692','2026-12-30T12:26:58.362996');
INSERT INTO "transactions" VALUES('e7bc432347c40dc6','b49e30b6e46f576f5e7c60d5d8428b3192e9a34a186bb222733e00c7cbcb9bfa','9df045c10746c74e','chase','checking','checking','2025-02-01','2025-02-28','2025-02-20',NULL,'CITY RENT','CITY RENT',-1500.0,'USD','debit','ach',NULL,'Housing',NULL,'City Rent',0.3,NULL,NULL,'rent',NULL,0,0,NULL,NULL,'chase_checking_pdf','0.4.0','2026-12-30T12:26:57.900692','2026-12-30T12:26:58.363025');
INSERT INTO "transactions" VALUES('e8e06d5f174bfccb','8d33615382991249f19a08c4498d83818646449f4f4ec7c5048e3ef527bef951','3d1577d6ff61e28b','deserve','credit','credit','2025-02-01','2025-02-28','2025-02-08',NULL,'CAMPUS CAFE','CAMPUS CAFE',-12.5,'USD','debit','unknown',NULL,'CardStuff',NULL,'Campus Cafe',0.3,NULL,0.7,'cards','1000000000',0,0,NULL,NULL,'deserve_credit_pdf','0.1.0','2026-12-30T12:26:57.901876','2026-12-30T12:26:58.363218');
INSERT INTO "transactions" VALUES('ed099b8edf93b767','8d33615382991249f19a08c4498d83818646449f4f4ec7c5048e3ef527bef951','3d1577d6ff61e28b','deserve','credit','credit','2025-02-01','2025-02-28','2025-02-20',NULL,'PAYMENT','PAYMENT',30.0,'USD','credit','payment',NULL,'Uncategorized',NULL,'Bank Transfer',0.7,'fuzzy:real_time_payment',0.0,NULL,'1000000001',0,0,NULL,NULL,'deserve_credit_pdf','0.1.0','2026-12-30T12:26:57.901876','2026-12-30T12:26:58.363324');
INSERT INTO "transactions" VALUES('4e35f04e3d27321d','1d2166472aef1547abc7b0aaa03ca273cf4de435b6954fcd5b6b63b342eeaf84','7d718e2b8cda47eb','wealthfront','cash_greendot','cash','2025-02-01','2025-02-28','2025-02-14',NULL,'CORNER SHOP','CORNER SHOP',-8.0,'USD','debit','unknown',NULL,'Snacks',NULL,'Corner Shop',0.95,'corner',0.9,'corner',NULL,0,0,NULL,NULL,'wealthfront_greendot_pdf','0.2.0','2026-12-30T12:26:57.903104','2026-12-30T12:26:58.363452');
INSERT INTO "transactions" VALUES('accc196b8b1a8f1a','1d2166472aef1547abc7b0aaa03ca273cf4de435b6954fcd5b6b63b342eeaf84','7d718e2b8cda47eb','wealthfront','cash_greendot','cash','2025-02-01','2025-02-28','2025-02-12',NULL,'ONLINE TRANSFER CHASE','ONLINE TRANSFER CHASE',200.0,'USD','credit','transfer',NULL,'Transfers','Bank Transfer','Bank Transfer',0.95,'online_transfer',0.85,'transfer_bank_internal',NULL,1,0,'e397a66e129b',1.0,'wealthfront_greendot_pdf','0.2.0','2026-12-30T12:26:57.903104','2026-12-30T12:26:58.363488');
INSERT INTO "transactions" VALUES('31765ea647dcb19d','d132a23febc55bc6c6bc08f41fb40446832688d28cc00d0fcf50268a063c6136','064b31624a70940f','sofi','bank','bank','2025-02-01','2025-02-28','2025-02-07',NULL,'GUSTO PAY','GUSTO PAY',750.0,'USD','credit','check',NULL,'Income','Payroll','Gusto',0.95,'gusto_payroll',0.9,'gusto_payroll',NULL,0,0,NULL,NULL,'sofi_pdf','0.1.0','2026-12-30T12:26:57.904254','2026-12-30T12:26:58.363602');
INSERT INTO "transactions" VALUES('6d136ed96514172f','d132a23febc55bc6c6bc08f41fb40446832688d28cc00d0fcf50268a063c6136','064b31624a70940f','sofi','savings','savings','2025-02-01','2025-02-28','2025-02-28',NULL,'Interest earned','Interest earned',1.75,'USD','credit','interest',NULL,'Interest',NULL,'SoFi',0.95,'sofi_interest',0.9,'sofi_interest',NULL,0,0,NULL,NULL,'sofi_pdf','0.1.0','2026-12-30T12:26:57.904254','2026-12-30T12:26:58.363625');
INSERT INTO "transactions" VALUES('1e798f02f18c03f9','1557f6e3f60cbc29bf8d273132b7489eaf3b77847cceec408c5cbee7310d351d','1dac83e4e4268f10','chase','checking','checking','2025-04-01','2025-04-30','2025-04-15',NULL,'Zelle payment to JANE','Zelle payment to JANE',-44.0,'USD','debit','transfer',NULL,'Transfers','Zelle','Jane',1.0,'override:m2',0.95,'transfer_zelle',NULL,0,0,NULL,NULL,'chase_checking_pdf','0.4.0','2026-12-30T12:26:57.905344','2026-12-30T12:26:58.363729');
INSERT INTO "transactions" VALUES('6be9c7ad4c8117c6','1557f6e3f60cbc29bf8d273132b7489eaf3b77847cceec408c5cbee7310d351d','1dac83e4e4268f10','chase','checking','checking','2025-04-01','2025-04-30','2025-04-12',NULL,'Online Transfer to SAV','Online Transfer to SAV',-200.0,'USD','debit','transfer',NULL,'Transfers','Bank Transfer','Bank Transfer',0.95,'online_transfer',0.85,'transfer_bank_internal',NULL,1,0,NULL,NULL,'chase_checking_pdf','0.4.0','2026-12-30T12:26:57.905344','2026-12-30T12:26:58.363757');
INSERT INTO "transactions" VALUES('ad986950b162c13f','1557f6e3f60cbc29bf8d273132b7489eaf3b77847cceec408c5cbee7310d351d','1dac83e4e4268f10','chase','checking','checking','2025-04-01','2025-04-30','2025-04-20',NULL,'CITY RENT','CITY RENT',-1500.0,'USD','debit','ach',NULL,'Housing',NULL,'City Rent',0.3,NULL,NULL,'rent',NULL,0,0,NULL,NULL,'chase_checking_pdf','0.4.0','2026-12-30T12:26:57.905344','2026-12-30T12:26:58.363787');
INSERT INTO "transactions" VALUES('d8ee7fd40e835ed9','1557f6e3f60cbc29bf8d273132b7489eaf3b77847cceec408c5cbee7310d351d','1dac83e4e4268f10','chase','checking','checking','2025-04-01','2025-04-30','2025-04-03',NULL,'DIRECT DEP ACME PAYROLL','DIRECT DEP ACME PAYROLL',3000.0,'USD','credit','deposit',NULL,'Income','Payroll','Direct Dep Acme Payroll',0.3,NULL,0.95,'income_payroll',NULL,0,0,NULL,NULL,'chase_checking_pdf','0.4.0','2026-12-30T12:26:57.905344','2026-12-30T12:26:58.363887');
INSERT INTO "transactions" VALUES('e066007c352b8990','1557f6e3f60cbc29bf8d273132b7489eaf3b77847cceec408c5cbee7310d351d','1dac83e4e4268f10','chase','checking','checking','2025-04-01','2025-04-30','2025-04-10',NULL,'CHASE CREDIT CRD AUTOPAY 1','CHASE CREDIT CRD AUTOPAY 1',-504.0,'USD','debit','ach',NULL,'Credit Card Payment',NULL,'Chase',0.95,'chase_autopay',0.9,'chase_autopay',NULL,1,1,NULL,NULL,'chase_checking_pdf','0.4.0','2026-12-30T12:26:57.905344','2026-12-30T12:26:58.364025');
INSERT INTO "transactions" VALUES('47195a64832631fe','10d18850d195af566ef905a88d6a4d51d293e64bcc42bca61aadd56ced1efcf9','2705b580f9c0850e','amex','credit','credit','2025-01-03','2025-01-28','2025-01-20',NULL,'PENDING DINER','PENDING DINER',-40.0,'USD','debit','unknown',NULL,'Uncategorized',NULL,'Pending Diner',0.3,NULL,0.0,NULL,NULL,0,0,NULL,NULL,'amex_credit_csv','0.1.0','2026-12-30T12:26:57.943920','2026-12-30T12:26:58.364141');
INSERT INTO "transactions" VALUES('510d17343a7d711a','9d6af2eebac0a4eb4ac29585cca3272bce9b3d0d664825cf2454b15051b1d3d1','8d73ef4be2afc197','amex','credit','credit','2025-01-15','2025-02-09','2025-01-28',NULL,'FURNITURE','FURNITURE',-200.0,'USD','debit','unknown',NULL,'Home Office',NULL,'Furniture',0.3,NULL,1.0,'override:category-review:510d17343a7d711a','2',0,0,NULL,NULL,'amex_credit_csv','0.1.0','2026-12-30T12:26:57.982791','2026-12-30T12:26:58.364451');
INSERT INTO "transactions" VALUES('921b70ca2565eec1','10d18850d195af566ef905a88d6a4d51d293e64bcc42bca61aadd56ced1efcf9','2705b580f9c0850e','amex','credit','credit','2025-01-03','2025-01-28','2025-01-03',NULL,'GROCER','GROCER',-50.0,'USD','debit','unknown',NULL,'Uncategorized',NULL,'Grocer',0.3,NULL,0.0,NULL,'1',0,0,NULL,NULL,'amex_credit_csv','0.1.0','2026-12-30T12:26:57.943920','2026-12-30T12:26:58.364270');
INSERT INTO "transactions" VALUES('bd9f5da9c0946060','9d6af2eebac0a4eb4ac29585cca3272bce9b3d0d664825cf2454b15051b1d3d1','8d73ef4be2afc197','amex','credit','credit','2025-01-15','2025-02-09','2025-01-22',NULL,'CAFE 17','CAFE 17',-7.0,'USD','debit','unknown',NULL,'Uncategorized',NULL,'Cafe 17',0.3,NULL,0.0,NULL,NULL,0,0,NULL,NULL,'amex_credit_csv','0.1.0','2026-12-30T12:26:57.982791','2026-12-30T12:26:58.364550');
INSERT INTO "transactions" VALUES('34aa74fc81ff0134','9d6af2eebac0a4eb4ac29585cca3272bce9b3d0d664825cf2454b15051b1d3d1','8d73ef4be2afc197','amex','credit','credit','2025-01-15','2025-02-09','2025-01-20',NULL,'DINER 0042 NY','DINER 0042 NY',-40.0,'USD','debit','unknown',NULL,'Uncategorized',NULL,'Diner',0.3,NULL,0.0,NULL,NULL,0,0,NULL,NULL,'amex_credit_csv','0.1.0','2026-12-30T12:26:57.982791','2026-12-30T12:26:58.364662');
INSERT INTO "transactions" VALUES('3bbbe46367f8fb01','0b2becde9030c4e0459343a8d64697cea6592a0ed5776f20f523c70abaa18c00','ca762d41af326eea','amex','credit','credit','2025-02-09','2025-03-04','2025-02-09',NULL,'SHOES','SHOES',-80.0,'USD','debit','unknown',NULL,'Uncategorized',NULL,'Shoes',0.3,NULL,0.0,NULL,'4',0,0,NULL,NULL,'amex_credit_csv','0.1.0','2026-12-30T12:26:58.019361','2026-12-30T12:26:58.364994');
INSERT INTO "transactions" VALUES('f2c0854c71276d0a','9d6af2eebac0a4eb4ac29585cca3272bce9b3d0d664825cf2454b15051b1d3d1','8d73ef4be2afc197','amex','credit','credit','2025-01-15','2025-02-09','2025-01-15',NULL,'BOOKS','BOOKS',-25.0,'USD','debit','unknown',NULL,'Uncategorized',NULL,'Books',0.3,NULL,0.0,NULL,'3',0,0,NULL,NULL,'amex_credit_csv','0.1.0','2026-12-30T12:26:57.982791','2026-12-30T12:26:58.364783');
INSERT INTO "transactions" VALUES('a74499c47cdb6745','0b2becde9030c4e0459343a8d64697cea6592a0ed5776f20f523c70abaa18c00','ca762d41af326eea','amex','credit','credit','2025-02-09','2025-03-04','2025-03-01',NULL,'AUTOPAY PAYMENT','AUTOPAY PAYMENT',300.0,'USD','credit','payment',NULL,'Credit Card Payment',NULL,'Autopay Payment',0.3,NULL,0.9,'cc_payment','5',1,1,NULL,NULL,'amex_credit_csv','0.1.0','2026-12-30T12:26:58.019361','2026-12-30T12:26:58.365091');
INSERT INTO "transactions" VALUES('b92b5cca49412cc2','0b2becde9030c4e0459343a8d64697cea6592a0ed5776f20f523c70abaa18c00','ca762d41af326eea','amex','credit','credit','2025-02-09','2025-03-04','2025-03-04',NULL,'LAMP','LAMP',-15.0,'USD','debit','unknown',NULL,'CardStuff',NULL,'Lamp',0.3,NULL,0.7,'cards','6',0,0,NULL,NULL,'amex_credit_csv','0.1.0','2026-12-30T12:26:58.019361','2026-12-30T12:26:58.365216');
INSERT INTO "transactions" VALUES('9a3e9a6bb6704f88','aba66c8d2b65f33afff25e0c92b704d4143c8e17aba6cd2ad510bf6e31356294','ad59428fbdb3a135','chase','credit-7777','credit','2025-01-01','2025-01-31','2025-01-06',NULL,'HOTEL','HOTEL',-310.0,'USD','debit','unknown',NULL,'Later','Sub','Hotel',0.3,NULL,NULL,'later',NULL,0,0,NULL,NULL,'chase_credit_pdf','0.1.0','2026-12-30T12:26:58.060799','2026-12-30T12:26:58.365382');
INSERT INTO "transactions" VALUES('7748aa2f896fd7e1','c851b1e6fb6f011691b3676544684bd169004d7ffcbcb0270fda4403b69a688b','13ab69516dc3b5f6','sofi','bank-4567-savings','savings','2025-03-01','2025-03-31','2025-03-08',NULL,'Interest earned','Interest earned',5.0,'USD','credit','interest',NULL,'Interest',NULL,'SoFi',0.95,'sofi_interest',0.9,'sofi_interest',NULL,0,0,NULL,NULL,'sofi_pdf','0.1.0','2026-12-30T12:26:58.102324','2026-12-30T12:26:58.365534');
INSERT INTO "transactions" VALUES('b66fb49c31377daa','c851b1e6fb6f011691b3676544684bd169004d7ffcbcb0270fda4403b69a688b','13ab69516dc3b5f6','sofi','bank-4567','bank','2025-03-01','2025-03-31','2025-03-07',NULL,'GUSTO PAY','GUSTO PAY',10.0,'USD','credit','check',NULL,'Income','Payroll','Gusto',0.95,'gusto_payroll',0.9,'gusto_payroll',NULL,0,0,NULL,NULL,'sofi_pdf','0.1.0','2026-12-30T12:26:58.102324','2026-12-30T12:26:58.365559');
CREATE INDEX idx_raw_txn_transaction
    ON raw_transactions(transaction_id);
CREATE INDEX idx_raw_txn_statement
    ON raw_transactions(statement_id);
CREATE INDEX idx_txn_source_file
    ON transactions(source_file_hash);
CREATE INDEX idx_txn_date
    ON transactions(transaction_date);
CREATE INDEX idx_txn_institution_account
    ON transactions(institution, account_name);
CREATE INDEX idx_txn_category
    ON transactions(category_normalized);
CREATE INDEX idx_txn_merchant
    ON transactions(merchant_normalized);
CREATE INDEX idx_txn_pair
    ON transactions(transfer_pair_id);
CREATE INDEX idx_merchant_rules_label ON merchant_rules(id);
CREATE INDEX idx_merchant_rules_priority ON merchant_rules(priority DESC);
CREATE INDEX idx_category_rules_label ON category_rules(id);
CREATE INDEX idx_category_rules_priority ON category_rules(priority DESC);
CREATE INDEX idx_different_second
    ON different_transactions(second_id);
COMMIT;
