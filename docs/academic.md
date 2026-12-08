# Academic forecasting (experimental)

The existing recall system stays intact. Academic results are stored in the private Solus state folder, in academic-v1.json, using the existing atomic Store and lock. Nothing writes to source notes or sends grades to an external service. No actual personal grades are committed to Git.

Set up the existing vault as usual. Then use:

    solus academic record --date 2026-10-01 --course "CS 445" --kind exam --score 80 --source "Exam 1"
    solus academic record --date 2026-10-01 --course "CS 445" --topic regression --kind exam --score 90 --source "Exam 1 question group"
    solus academic profile
    solus academic predict --course "CS 445" --kind exam --before 2026-12-08 --practice-score 75 --notes
    solus academic backtest --kind exam
    solus academic forecasts
    solus academic resolve FORECAST_ID --date 2026-12-08 --score 78 --source "Final exam"

All example scores are fictional. For bulk import use solus academic import < grades.csv. CSV headers are date,course,topic,kind,score,source. Dates must reflect when results became available. Scores are percentages, not raw points. Kind is exam, quiz, assignment, course, or practice. Leave topic blank for whole-assessment results; use topic scores only if actual topic-level performance is known. Use consistent course and topic labels, distinct assessment source IDs, and don't enter aggregate and component scores as if they were independent whole assessments.

Record and import are idempotent for matching identifiers. Use solus academic list to find IDs; solus academic correct ID --score 85 corrects a grade; solus academic forget ID deletes it and clears saved forecasts (derived data). Corrections update future forecasts and backtests; existing forecasts remain snapshots of what the model predicted at the time. The current model does not reconstruct historical correction timestamps; backtests on corrected grades are retrospective estimates.

The initial estimator is deliberately simple: historical grades of the same kind and topic, fourfold weight for matching courses, one prior practice observation if available. These weights are hypotheses, not trained parameters. Whole course grades are not mixed with exam scores. The profile reports observed averages and sample sizes separately. A grade dated on or after the forecast cutoff cannot enter the forecast. Backtests use chronological splits without same-day leakage.

Confidence is an empirical historical frequency of being within ten percentage points, only when at least ten comparable rolling predictions exist. The 80% target prediction interval is based on historical absolute error quantiles; it is not a guaranteed interval, and temporal drift can make it unreliable. Explicit practice overrides disable confidence until an equivalent protocol can be validated. Missing confidence is null, never an invented percentage. Small-sample point estimates are provisional; notes provide source-linked context, not quantitative mastery. Current notes cannot safely be used in retrospective backtests.

This is an academic prediction MVP. Automatic quiz generation/grading, topic extraction from ungraded notes, learned feature weights, local audio transcription with consent, general-purpose decision models, and calibrated probabilities beyond this specific error event are not yet implemented. No identity or location discovery for anonymous people is included.
