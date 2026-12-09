# Defensive advisory benchmark

Run from the repository root:

```sh
python3 -B -m solus.security_advisory < security-fixtures/policy-evaluation.json
python3 -B -m unittest discover -s tests -p test_security_advisory.py -v
```

To compare an already-installed model on a trusted local Ollama server with cloud features disabled:

```sh
python3 -B -m solus.security_advisory --model qwen3:8b < security-fixtures/policy-evaluation.json
```

The adapter uses the existing Solus loopback-only Ollama client. It sends only normalized, allowlisted header observations and content type, never the fixture's expected labels or unrelated headers. It accepts only enumerated review labels and has no target-access or command-execution interface. Supply synthetic evidence only; even allowlisted headers may contain sensitive data in practice.

The benchmark compares the original header rules, a context-aware deterministic baseline and optional model classifications. Invalid or unavailable model outputs are reported separately; the matched baseline metrics use only successfully classified cases, and model coverage is reported to prevent misleading comparisons.

## Initial evaluation

Twelve synthetic cases, four review categories (48 binary decisions):

| Method | True positives | False positives | False negatives | True negatives | Precision | Recall |
|---|---:|---:|---:|---:|---:|---:|
| Legacy | 11 | 5 | 4 | 28 | 68.75% | 73.33% |
| Context-aware | 15 | 0 | 0 | 33 | 100% | 100% |
| Local LLM | Not measured | | | | | |

Six new tests passed in a local harness containing the new files and the relevant existing dependency functions. A full repository checkout and real Ollama inference were unavailable in that environment. The model adapter was exercised with test doubles only.

These fixtures were authored alongside the implementation and are not an independently reviewed or statistically representative holdout. They measure agreement on defensive policy labels, not exploitability or general security skill. CSP effectiveness, comprehensive privacy policy review, confidence estimation, persistence and broader lab evaluation remain outside this milestone.
