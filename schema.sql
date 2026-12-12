CREATE TABLE IF NOT EXISTS calls (
  id TEXT PRIMARY KEY,
  agent TEXT NOT NULL,
  booking TEXT NOT NULL,
  kind TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'Queued',
  created INTEGER NOT NULL,
  report TEXT,
  error TEXT
);
