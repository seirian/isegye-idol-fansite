-- Install only in an empty, dedicated trial database with an administrative identity.
-- Endpoint identity: SELECT + INSERT only on these two tables; never grant DDL.
CREATE TABLE melon_trial_attempt (
  slot_utc BIGINT UNSIGNED NOT NULL, chart VARCHAR(16) CHARACTER SET ascii NOT NULL,
  started_utc TIMESTAMP(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  PRIMARY KEY(slot_utc, chart)
) ENGINE=InnoDB;
CREATE TABLE melon_trial_capture (
  slot_utc BIGINT UNSIGNED NOT NULL, chart VARCHAR(16) CHARACTER SET ascii NOT NULL,
  source_sha CHAR(64) CHARACTER SET ascii NOT NULL, ranks_sha CHAR(64) CHARACTER SET ascii NOT NULL,
  source_bytes MEDIUMBLOB NOT NULL, ranks_bytes BLOB NOT NULL,
  stored_utc TIMESTAMP(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  PRIMARY KEY(slot_utc, chart), FOREIGN KEY(slot_utc,chart) REFERENCES melon_trial_attempt(slot_utc,chart)
) ENGINE=InnoDB;
