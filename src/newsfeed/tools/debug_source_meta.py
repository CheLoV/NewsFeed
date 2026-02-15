from pathlib import Path
from newsfeed.db.connection import db_connect
from newsfeed.db.schema import db_init
from newsfeed.db.sources_repo import get_source_meta

DB = Path("data/app.db")

con = db_connect(DB)
db_init(con)

for k, t, n in [
    ("wa:MEA PropTech Collective", "whatsapp", "wa_groups_v1"),
    ("rss:ConstructionDive", "rss", "rss_news_v1"),
    ("li:BuiltWorlds", "linkedin_company", "linkedin_companies_v1"),
    ("rss:UNKNOWN_FEED", "rss", "rss_news_v1"),  # fallback test
]:
    meta = get_source_meta(con, source_key=k, fallback_source_type=t, fallback_source_name=n)
    print(meta)

con.close()
