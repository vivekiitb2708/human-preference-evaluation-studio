import sqlite3,json
from contextlib import closing
from datetime import datetime,timezone
class Store:
    def __init__(self,path):
        self.path=path
        with closing(sqlite3.connect(path)) as db, db:
            db.execute('CREATE TABLE IF NOT EXISTS annotations (pair_id TEXT, reviewer TEXT, payload TEXT NOT NULL, PRIMARY KEY(pair_id,reviewer))')
    def save(self,row):
        row=dict(row,updated_at=datetime.now(timezone.utc).isoformat())
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('INSERT INTO annotations VALUES (?,?,?) ON CONFLICT(pair_id,reviewer) DO UPDATE SET payload=excluded.payload',(row['pair_id'],row['reviewer'],json.dumps(row)))
    def rows(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            return [json.loads(r[0]) for r in db.execute('SELECT payload FROM annotations ORDER BY pair_id,reviewer')]
