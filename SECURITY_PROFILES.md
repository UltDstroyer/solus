# Offline security reasoning model profiles

The default deep profile uses qwen3:32b and a 180-second per-case budget. The fast profile uses qwen3:8b and a 45-second per-case budget. Both use the same retrieval-assisted synthetic classification task and report per-case results, completion, accuracy, and summed classification times. These budgets are initial configurable-in-code defaults, not a total contest timer.

Select the profile explicitly according to the exercise time limit. No target interaction or automatic defense detection is implemented. Models must already be installed in a trusted loopback Ollama instance with cloud features disabled. The benchmark never downloads models.

Run from the repository root:

```sh
python3 -B -m solus.security_profiles --profile both < security-fixtures/reasoning.json
python3 -B -m unittest discover -s tests -p test_security_profiles.py -v
```

Override model names using --deep-model or --fast-model. No claim of improved accuracy is made before testing. The existing synthetic fixtures are not an independent holdout.
