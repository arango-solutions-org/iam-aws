#!/usr/bin/env python3
"""Reverse scripts/install_indexes.py (NFR-6): drop exactly the iam_-prefixed
persistent indexes it created. Leaves every pre-existing index untouched.

Connection settings come from .env.
"""


from _common import connect, load_env, parser

# Must mirror install_indexes.py INDEXES (collection, index name).
INDEX_NAMES = [
    ("aws_ebs_volume", "iam_ebs_encrypted_tenant"),
]


def main() -> int:
    parser(__doc__).parse_args()
    env = load_env()
    db = connect(env)
    for coll_name, name in INDEX_NAMES:
        coll = db.collection(coll_name)
        match = next((ix for ix in coll.indexes() if ix.get("name") == name), None)
        if not match:
            print(f"  {coll_name}.{name}: not present (nothing to do)")
            continue
        coll.delete_index(match["id"])
        print(f"  {coll_name}.{name}: dropped")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
