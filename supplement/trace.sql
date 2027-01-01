-- Constructed example for Section D. Run on a new in-memory SQLite connection.
CREATE TABLE visits(
  user_id INTEGER PRIMARY KEY,
  login TEXT, age_code TEXT,
  site_id INTEGER, user_type TEXT
);
INSERT INTO visits VALUES
  (1,'Ada','60+',4,'Senior Citizen'),
  (2,'Bea','60+',4,'Guest'),
  (3,'Cal','55+',7,'Senior Citizen');
-- Draft 1
SELECT login FROM visits
WHERE age_code = 'Senior Citizen'
ORDER BY site_id, user_id;
-- Draft 2
SELECT DISTINCT login FROM visits
WHERE lower(age_code) = 'senior citizen'
ORDER BY site_id;
-- The hand-written repair
SELECT login FROM visits
WHERE user_type = 'Senior Citizen'
ORDER BY user_id;
