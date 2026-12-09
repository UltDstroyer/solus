# Solus offline red-team reasoning exercises

This module classifies the primary security issue in synthetic CTF-style review scenarios. It is advisory only: no target connection, command execution, exploit generation or automatic validation. The eight original concept notes are a small, curated knowledge base, not an exhaustive security reference.

Run from the repository root:
```sh
python3 -B -m solus.security_reasoning < security-fixtures/reasoning.json
python3 -B -m unittest discover -s tests -p test_security_reasoning.py -v
python3 -B -m solus.security_reasoning --model qwen3:8b < security-fixtures/reasoning.json
```

The last command uses the existing trusted loopback Ollama adapter. Keep cloud features disabled. It compares plain and retrieval-assisted prompts on the same cases, with a keyword retrieval-only baseline, paired metrics, per-case predictions, elapsed times and bounded retries for invalid responses. Expected labels and fixture IDs are not forwarded to the model. Use synthetic, non-sensitive observations only.

The initial 16 cases are development fixtures written alongside the notes, not an independent holdout. Do not interpret scores as exploit success or broad security competence. A future independent review dataset should be prepared separately, frozen before comparing prompts, and include ambiguous cases. No persistent memory or actual LLM benchmark result is supplied by this change.
