-- Webhooks: a closed period's awards posted to a community's Discord, or to any URL that takes JSON.
--
-- One row per destination of a server. `period_kinds` is the comma-separated list of the kinds it announces
-- (NULL: every kind), `format` is 'discord' (content + an embed) or 'json' (the announcement as data), and the
-- `last_*` columns are the result of the last post, which the panel shows. `url` is a secret: the API only ever
-- answers it masked. See pulsestats/utils/webhooks.py.
CREATE TABLE IF NOT EXISTS pulsestats_webhooks (
    id            INT AUTO_INCREMENT PRIMARY KEY,
    server_id     INT NOT NULL,
    name          VARCHAR(64) NOT NULL,                          -- the operator's handle, unique per server
    url           VARCHAR(512) NOT NULL,                         -- a secret: the API only ever answers it masked
    format        ENUM('discord', 'json') NOT NULL DEFAULT 'discord',
    period_kinds  VARCHAR(512) COLLATE utf8mb4_bin NULL,         -- comma-separated kinds; NULL = every kind
    is_active     TINYINT(1) NOT NULL DEFAULT 1,
    last_sent_at  DATETIME NULL,                                 -- the last post, announcement or test
    last_ok       TINYINT(1) NULL,                               -- whether it worked; NULL = never sent
    last_error    VARCHAR(255) NULL,                             -- why it did not (never the URL)
    created_at    DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,

    UNIQUE KEY uq_webhook_name (server_id, name),
    FOREIGN KEY (server_id) REFERENCES pulsestats_servers(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
