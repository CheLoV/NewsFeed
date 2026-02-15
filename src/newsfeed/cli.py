from __future__ import annotations

import sys

from newsfeed.services.ingest_runner import run_ingest_forever
from newsfeed.services.outbox_worker import run_outbox_worker_forever
from newsfeed.services.linkedin_runner import run_linkedin_forever
from newsfeed.services.rss_runner import run_rss_forever
from newsfeed.services.tg_listener import run_tg_listener_forever
from newsfeed.services.expand_runner import run_expand_worker_forever
from newsfeed.services.ai_signal_runner import run_ai_signal_worker_forever
from newsfeed.services.ai_signal_notifier import run_ai_signal_notifier_forever

from newsfeed.services.run_all import run_all  # optional, if you have it


def main() -> int:
    cmd = sys.argv[1] if len(sys.argv) > 1 else "ingest"

    if cmd == "ingest":
        run_ingest_forever()
        return 0

    if cmd == "linkedin":
        run_linkedin_forever()
        return 0

    if cmd == "rss":
        run_rss_forever()
        return 0

    if cmd == "outbox":
        run_outbox_worker_forever()
        return 0

    if cmd == "tglisten":
        run_tg_listener_forever()
        return 0

    if cmd == "expand":
        run_expand_worker_forever()
        return 0

    if cmd == "ai_signal":
        run_ai_signal_worker_forever()
        return 0

    if cmd == "all":
        run_all()
        return 0

    if cmd == "ai_notify":
        run_ai_signal_notifier_forever()
        return 0

    print(
        "Unknown command. Use: ingest | linkedin | rss | outbox | tglisten | expand | ai_signal | ai_notify | all"
    )
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
