import sqlite3
from pathlib import Path

DB_PATH = Path(__file__).resolve().parents[3] / "data" / "app.db"

con = sqlite3.connect(DB_PATH)
cur = con.execute(
    "DELETE FROM source_state WHERE source_key = ?",
    ("li:BuiltWorlds",)
)
con.commit()

print(f"Deleted {cur.rowcount} cursor row(s) for li:BuiltWorlds")
con.close()
