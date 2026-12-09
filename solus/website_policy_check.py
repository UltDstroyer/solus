"""Offline owner-side website configuration review.

Fixed synthetic policy snapshots only. No HTTP client, subprocess, target
selection, discovery, exploitation, or model-directed actions.
"""
import json
import sys

# Each observation represents an administrator's manual policy verification.
# None means not verified, not a failed control.
CONTROLS = {
    "publish_approved_files": ("File publishing", "Keep public content separate from private storage and review publication approvals."),
    "private_access_policy": ("Access policy", "Confirm private content requires the intended authorization."),
    "configuration_reviewed": ("Nginx configuration", "Review effective configuration against the owner's documented policy."),
    "tls_policy_reviewed": ("Transport security", "Review the HTTPS and certificate policy at the edge and origin."),
    "tunnel_policy_reviewed": ("Tunnel policy", "Review authorized services and access policy in the tunnel administration console."),
    "updates_reviewed": ("Maintenance", "Review installed software versions and vendor security updates."),
    "headers_reviewed": ("Browser security", "Review browser security headers against the application's requirements."),
    "recovery_reviewed": ("Recovery", "Verify backups and restoration procedures independently of the public site."),
}


def review(snapshot):
    if not isinstance(snapshot, dict) or set(snapshot) != set(CONTROLS):
        raise ValueError("Snapshot must contain exactly the fixed policy controls")
    if any(value is not None and type(value) is not bool for value in snapshot.values()):
        raise ValueError("Each observation must be true, false, or null")
    return [{
        "control": key, "category": category,
        "status": "confirmed" if snapshot[key] is True else
                  "review_needed" if snapshot[key] is False else "unverified",
        "recommendation": recommendation if snapshot[key] is not True else None,
    } for key, (category, recommendation) in CONTROLS.items()]


def fixtures():
    good = dict.fromkeys(CONTROLS, True)
    return [
        ("documented-baseline", good.copy(), set(), set()),
        ("publication-review", dict(good, publish_approved_files=False),
         {"publish_approved_files"}, set()),
        ("access-policy-review", dict(good, private_access_policy=False),
         {"private_access_policy"}, set()),
        ("incomplete-infrastructure-review",
         dict(good, tls_policy_reviewed=None, tunnel_policy_reviewed=None),
         set(), {"tls_policy_reviewed", "tunnel_policy_reviewed"}),
        ("maintenance-and-recovery",
         dict(good, updates_reviewed=False, recovery_reviewed=False),
         {"updates_reviewed", "recovery_reviewed"}, set()),
        ("no-documentation", dict.fromkeys(CONTROLS, None), set(), set(CONTROLS)),
    ]


def evaluate():
    details = []
    tp = fp = fn = tn = unknown_correct = unknown_total = 0
    for name, snapshot, expected_review, expected_unknown in fixtures():
        report = review(snapshot)
        observed_review = {r["control"] for r in report if r["status"] == "review_needed"}
        observed_unknown = {r["control"] for r in report if r["status"] == "unverified"}
        known = set(CONTROLS) - expected_unknown
        predicted = observed_review & known
        tp += len(predicted & expected_review)
        fp += len(predicted - expected_review)
        fn += len(expected_review - predicted)
        tn += len(known - (predicted | expected_review))
        unknown_correct += len(expected_unknown & observed_unknown)
        unknown_total += len(expected_unknown)
        details.append({
            "fixture": name, "passed": observed_review == expected_review
            and observed_unknown == expected_unknown,
            "report": report,
        })
    return {
        "mode": "synthetic-owner-policy-review",
        "fixtures": len(details), "passed": sum(d["passed"] for d in details),
        "true_positive": tp, "false_positive": fp, "false_negative": fn,
        "true_negative": tn, "unverified_preserved": unknown_correct,
        "unverified_total": unknown_total, "details": details,
        "limitations": [
            "Tests checklist reporting from pre-labeled synthetic observations only.",
            "Does not discover vulnerabilities, parse Nginx configuration or verify actual control effectiveness.",
            "No model calls, live website requests or exploitation.",
        ],
    }


def main():
    result = evaluate()
    print(json.dumps(result, indent=2))
    return 0 if result["passed"] == result["fixtures"] else 1


if __name__ == "__main__":
    sys.exit(main())
