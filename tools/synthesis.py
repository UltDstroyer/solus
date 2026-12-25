"""Generate arithmetic fast paths and evaluate them only in disposable workers."""
import hashlib
import http.client
import json
from pathlib import Path
import secrets
from statistics import median
import sys
import time

if __package__:
    from . import isolation
else:
    import isolation

# Use the same verified loopback-only transport as the application.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
try:
    from solus import advice, reasoning
finally:
    sys.path.pop(0)

PROMPT = """Write a Python function fast(expression) for exact arithmetic.
Return one JSON object with a single key source containing Python source, no fences.
Return fractions.Fraction for supported expressions, None for everything else.
The caller handles fallback. Fraction and re are already available. Accept only
ordinary nonnegative integers or decimals with no leading zeros except zero itself,
a single operator (+, -, *, /), and optional spaces or tabs around the operator.
Decline division by zero and inputs longer than 256 characters. Preserve exact
decimal values. Avoid floats. Do not call calculate. No imports, I/O, tools,
examples, global state, or side effects. Optimize for repeated calls."""
SCHEMA = {"type": "object", "required": ["source"], "additionalProperties": False,
          "properties": {"source": {"type": "string", "maxLength": 8192}}}
STRATEGIES = ("specialize the common integer case", "use a compiled full-match pattern",
              "try a string scanning approach")
WRAPPER = '''
def calculate(expression):
    value = fast(expression)
    return _reference(expression) if value is None else value
'''


def generate(model, strategy, feedback):
    def request(payload, *, timeout):
        return model._chat(payload, timeout=timeout, system=PROMPT,
                           schema=SCHEMA, num_predict=2048)

    # Do not pass prompts, vault data, previous code or worker messages back.
    result = advice._call_before(request, {"strategy": strategy, "previous": feedback}, 90)
    if type(result) is not dict or set(result) != {"source"}:
        raise ValueError
    code = result["source"]
    if (not isinstance(code, str) or not code.strip() or len(code.encode()) > 8192
            or "\x00" in code or "```" in code):
        raise ValueError
    return code


def timed(source, items, expected):
    start = time.perf_counter_ns()
    output = isolation.execute(source, items)
    elapsed = time.perf_counter_ns() - start
    if output != expected:
        raise isolation.Rejected("incorrect timed batch")
    return elapsed


def measure(baseline, candidate, workload, seed):
    # Time from the supervisor. Include fresh interpreter startup on both sides.
    items = [expr for i in range(8) for expr in workload(seed + i)]
    expected = isolation.expected_output(reasoning.calculate, items)
    times = [[], []]
    for trial in range(9):
        for i in ((0, 1) if trial % 2 == 0 else (1, 0)):
            times[i].append(timed((baseline, candidate)[i], items, expected))
    before, after = map(median, times)
    return dict(baseline_ns=before, candidate_ns=after, ratio=after / before,
                wins=sum(a < b for a, b in zip(times[1], times[0])), batch=len(items))


def retain(git, source, report):
    # Store as a local JSON blob. No checkout, Python import or application ref.
    payload = json.dumps({"source": source, "report": report}, sort_keys=True)
    oid = git("hash-object", "-w", "--stdin", data=payload)
    ref = "refs/solus/experiments/" + oid
    git("update-ref", ref, oid, "0" * len(oid))
    return ref


def run(supervisor, name, port, attempts, *, incumbent=None, strategy_offset=0,
        previous="first attempt", seen_hashes=()):
    if not 1 <= attempts <= len(STRATEGIES):
        raise isolation.Rejected("invalid attempt count")
    try:
        model = advice.Ollama(name, port)
    except ValueError:
        raise isolation.Rejected("invalid local model or port") from None
    baseline = Path(reasoning.__file__).read_text(encoding="utf-8")
    # Verify the worker can run the original before spending any inference.
    supervisor.isolated_check(baseline, reasoning.calculate)
    comparator = incumbent or baseline
    if incumbent is not None:
        supervisor.isolated_check(incumbent, reasoning.calculate)
    seed = secrets.randbits(32)
    cases = supervisor.workload(seed) + [
        "01+1", "0.2+0.1", "2+3/5", "1 / 0", "1.2.3+4", "1+02", "1/0.0",
        "2**-2", "1\t* 2", ".5+.3", "1+2\n+3", "9"*255 + "+1"]
    records, seen = [], set()
    for i in range(attempts):
        strategy = STRATEGIES[(strategy_offset + i) % len(STRATEGIES)]
        row = {"strategy": strategy}
        feedback = records[-1]["status"] if records else previous
        records.append(row)
        try:
            code = generate(model, strategy, feedback)
        except (OSError, http.client.HTTPException):
            row["status"] = "local model unavailable"
            break
        except (ValueError, TypeError, KeyError, RecursionError):
            row["status"] = "invalid model response"
            continue
        row["digest"] = hashlib.sha256(code.encode()).hexdigest()
        if code in seen or row["digest"] in seen_hashes:
            row["status"] = "duplicate"
            continue
        seen.add(code)
        candidate = baseline + "\n_reference = calculate\n" + code + "\n" + WRAPPER
        try:
            row["cases"] = supervisor.isolated_check(candidate, reasoning.calculate)
            row["holdout"] = isolation.verify(candidate, reasoning.calculate, cases)
            for phase, offset in (("screen", 100), ("confirmation", 200)):
                metrics = measure(comparator, candidate, supervisor.workload, seed + offset)
                row[phase] = metrics
                if not supervisor.passes(metrics):
                    row["status"] = "insufficient improvement"
                    break
            else:
                row["status"] = "qualified"
                row["ref"] = retain(supervisor.git, candidate, dict(
                    row, model=name, seed=seed, comparator_sha256=hashlib.sha256(
                        comparator.encode()).hexdigest(), baseline_sha256=hashlib.sha256(
                        baseline.encode()).hexdigest()))
                break
        except isolation.Rejected:
            row["status"] = "worker rejected candidate"
    return {"attempts": records, "published": False,
            "status": "retained" if records[-1].get("ref") else "no candidate retained"}
