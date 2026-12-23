"""One-off: rebuild the historical EPS analysis of existing assessments from the qradar.log / qradar.old history of their ORIGINAL upload.

No new upload and no reset: the EPS lines of the rotated logs are written as digests into each assessment's extracted tree, the host-wise EPS history,
the host licensing figures and the EPS licensing findings are replaced; everything else is left as it is.
Run from backend/:  python ../tools/refresh_eps_history.py [assessment-id ...]
"""
import sys

from app.analysis import eps_refresh
from app.db.base import session_scope

with session_scope() as db:
    if len(sys.argv) > 1:
        for aid in sys.argv[1:]:
            r = eps_refresh.refresh(db, aid)
            print(aid, "->", "skipped (extracted files or topology not available)" if r is None else f"{len(r.get('views') or [])} view(s)")
    else:
        for aid, res in eps_refresh.refresh_all(db).items():
            print(aid, "->", res)
