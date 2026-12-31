#!/usr/bin/env python3
"""Reverse scripts/install_visualizer.py (NFR-6): remove exactly the FR-3 assets.

Removes only what install_visualizer.py created:
- theme "IAM Security" in `_graphThemeStore` (never the built-in Default, never "Demo")
- the 4 canvas actions with keys iam_demo_* that this project created, + their
  `_viewpointActions` links

Pre-existing canvas actions (e.g. "Accessible EC2s", "Public EC2s", "Production
EC2", "Find 2-hop neighbors (default)") and the viewpoint itself are left intact.

With --suite aws it removes the same assets of graph IAM_AWS in
ARANGO_AWS_DATABASE (canvas-action keys iam_aws_*).

Connection settings come from .env.
"""

import sys

from _common import SUITES, connect, load_env, parser, suite_argument

ACTION_KEYS = [
    "iam_demo_blast_radius_reachable_ec2s",
    "iam_demo_who_can_access_this",
    "iam_demo_privilege_escalation_to_admin",
    "iam_demo_expand_all_relationships_1_hop",
]
# suite -> the canvas-action keys install_visualizer.py creates for its graph
SUITE_ACTION_KEYS = {
    "pg": ACTION_KEYS,
    "aws": [
        "iam_aws_blast_radius_reachable_ec2s",
        "iam_aws_who_can_access_this",
        "iam_aws_privilege_escalation_to_admin",
        "iam_aws_expand_all_relationships_1_hop",
    ],
}


def main() -> None:
    ap = parser(__doc__)
    suite_argument(ap)
    suite = SUITES[ap.parse_args().suite]
    env = load_env()
    db = connect(env, suite.database(env))
    result = db.aql.execute(
        """
        LET theme = (FOR t IN _graphThemeStore
            FILTER t.graphId == @g AND t.name == 'IAM Security'
            REMOVE t IN _graphThemeStore RETURN 1)
        LET action_ids = (FOR k IN @keys FILTER LENGTH(FOR a IN _canvasActions FILTER a._key == k RETURN 1) > 0
            RETURN CONCAT('_canvasActions/', k))
        LET act_links = (FOR e IN _viewpointActions FILTER e._to IN action_ids
            REMOVE e IN _viewpointActions RETURN 1)
        LET acts = (FOR k IN @keys FILTER LENGTH(FOR a IN _canvasActions FILTER a._key == k RETURN 1) > 0
            REMOVE k IN _canvasActions RETURN 1)
        RETURN { theme_removed: LENGTH(theme),
                 actions_removed: LENGTH(acts),
                 links_removed: LENGTH(act_links) }
        """,
        bind_vars={"g": suite.graph, "keys": SUITE_ACTION_KEYS[suite.name]},
    )
    r = list(result)[0]
    print(f"removed theme={r['theme_removed']} "
          f"actions={r['actions_removed']} links={r['links_removed']}")


if __name__ == "__main__":
    sys.exit(main())
