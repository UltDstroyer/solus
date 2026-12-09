# Solus Security: offline lab milestone

This branch adds a separate, standard-library-only evidence reviewer. It does not read the personal vault, contact websites, execute commands, or change the existing Solus CLI. It accepts manually supplied JSON on standard input and emits JSON on standard output.

## Run from the repository root

```sh
python3 -B -m solus.security evaluate < security-fixtures/headers.json
python3 -B -m unittest discover -s tests -p test_security.py -v
```

For a manually collected header snapshot from an authorized lab, run:

```sh
python3 -B -m solus.security review < headers.json
```

The input has the form:

```json
{"headers":{"X-Content-Type-Options":"nosniff","Referrer-Policy":"no-referrer"}}
```

Only supply relevant non-sensitive header metadata; omit cookies, tokens and identifiers. Findings are review candidates, not proof of a vulnerability. The current rules check presence or expected value, not policy strength.

## Training targets

Use a locally hosted OWASP Juice Shop or WebGoat instance with test accounts and isolated networking. PortSwigger Web Security Academy and Hacker101 also offer training labs; follow each lab's explicit scope and terms. This module does not automate interaction with external targets. Manually collect relevant observations from permitted labs and label them for offline evaluation.

## Confidence

For human-validated observations, pass an array such as [{"confidence":0.75,"confirmed":true}] to `python3 -B -m solus.security calibrate`. The output is a Brier score, where smaller is better. The confidence must come from an actual assessment; the deterministic header baseline does not produce probabilities.

## Next milestones

- Expand offline fixtures to cover more defensive review categories and benign controls.
- Keep a user-reviewed, separate security findings history inside Solus's existing approved private storage boundary; never ingest it into personal recall automatically.
- Compare local model advisory outputs against independently labeled fixtures.
- Evaluate precision, recall, calibration, and report quality on held-out lab cases.
- Preserve advisory-only behavior; all interaction with training sites is performed manually within their authorized scope.

No model integration, persistent database, active website testing, or real-world vulnerability validation is implemented in this initial milestone.
