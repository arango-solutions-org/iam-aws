#!/usr/bin/env python3
"""Reverse scripts/tt_sample_migrate.py (NFR-6): drop the FR-5 sample collections
(iam_tt_role, iam_tt_can_assume) and their indexes. Production graph untouched.
"""


from _common import connect, load_env, parser

SAMPLE_COLLS = ["iam_tt_can_assume", "iam_tt_role"]  # edge first


def main() -> int:
    parser(__doc__).parse_args()
    env = load_env()
    db = connect(env)
    for name in SAMPLE_COLLS:
        if db.has_collection(name):
            db.delete_collection(name)
            print(f"  dropped {name}")
        else:
            print(f"  {name}: not present")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
