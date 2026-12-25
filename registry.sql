CREATE TABLE IF NOT EXISTS tools (
 name TEXT PRIMARY KEY NOT NULL,
 description TEXT NOT NULL,
 dataset TEXT NOT NULL,
 enabled INTEGER NOT NULL DEFAULT 1 CHECK(enabled IN (0,1))
);
INSERT OR IGNORE INTO tools(name,description,dataset)
VALUES ('get_service_health','Look up service health by service ID','health');
