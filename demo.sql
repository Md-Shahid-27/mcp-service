-- Synthetic single-tenant export. Publish only approved fields here.
CREATE TABLE IF NOT EXISTS published (
 dataset TEXT, item TEXT, value TEXT NOT NULL, PRIMARY KEY(dataset,item)
);
INSERT OR IGNORE INTO published VALUES ('health','checkout','healthy'),('errors','checkout','3');
