#!/usr/bin/env python3
"""Reverse scripts/upload_ontology_pgt.py (NFR-6): drop the entire IAM_ONTOLOGY
database. Because the ontology lives in its own database, teardown is a single,
complete drop — it cannot affect the IAM application database or other demos.
"""


from _common import connect, load_env, ontology_database_name, parser


def main() -> int:
    parser(__doc__).parse_args()
    env = load_env()
    db_name = ontology_database_name(env)
    sys_db = connect(env, "_system")
    if sys_db.has_database(db_name):
        sys_db.delete_database(db_name)
        print(f"dropped database {db_name}")
    else:
        print(f"database {db_name}: not present (nothing to do)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
