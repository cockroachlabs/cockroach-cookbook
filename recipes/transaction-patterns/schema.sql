-- The on-call schedule from the CockroachDB docs' isolation examples.
-- The rule the application keeps: at least one doctor is on call every day.
-- Safe to run more than once.

CREATE TABLE IF NOT EXISTS doctors (
  id INT PRIMARY KEY,
  name TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS schedules (
  day DATE NOT NULL,
  doctor_id INT NOT NULL REFERENCES doctors (id),
  on_call BOOL NOT NULL,
  PRIMARY KEY (day, doctor_id)
);

INSERT INTO doctors (id, name) VALUES
  (1, 'Abe'),
  (2, 'Betty'),
  (3, 'Carlos'),
  (4, 'Dana'),
  (5, 'Esi')
ON CONFLICT (id) DO NOTHING;
