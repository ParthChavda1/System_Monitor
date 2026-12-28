CREATE TABLE sessions(id TEXT PRIMARY KEY, serial TEXT, boot TEXT, build TEXT, mode TEXT, started TEXT, state TEXT, settings TEXT);
CREATE INDEX identity ON sessions(serial,boot);
CREATE TABLE records(seq INTEGER PRIMARY KEY, sid TEXT REFERENCES sessions, kind TEXT, utc TEXT, mono REAL, payload TEXT);
CREATE INDEX history ON records(sid,kind,seq);
PRAGMA user_version=1;
