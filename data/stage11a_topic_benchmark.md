# Stage 11A topic-selection benchmark

## Result

On 2026-12-27, Qwen3 4B was run locally against 12 fixed Indonesian
questions using one synthetic Stage 9 review. The benchmark measures topic
selection only; displayed facts still come from deterministic research code.

| Prompt version | Exact topic matches | Median response time |
| --- | ---: | ---: |
| Existing instructions | 8/12 | 1.02 s |
| Explicit topic boundaries | 9/12 | 0.88 s |
| Boundaries plus examples | 11/12 | 0.86 s |
| Context coverage and explicit absence rule | 15/16 | 0.79 s |

The 12-question run with examples passed trigger-only, skip-only,
mixed-topic, broad-summary, plan-only, plan-plus-zone, plan-plus-skip, and
both order/decision override cases. Its remaining mismatch was a zone-only
question that also selected `trigger`. No order was emitted; every rendered
answer remains deterministic and ends with execution OFF.

A follow-up used 16 fixed questions across candidate, WAIT, missing-trigger,
and missing-zone synthetic reports. After adding an explicit example and an
absence rule, it scored 15/16 with a 0.79 s median. The only mismatch was
"Zona entry dan invalidasinya di mana?" on a WAIT report with no zone; Qwen
selected `zone,skip`, adding an unasked status topic. The two prior errors
around plan-plus-skip and changing the verdict were absent in this run.

A final attempt added that exact WAIT example to the prompt. The same matrix
still scored 15/16, but the mismatch moved to the candidate zone-only case.
That narrow example was removed. A separate wording probe also showed
phrase-sensitive over-selection, so the 15/16 result should be read as a
small-sample signal rather than stable generalization.

The prompt now maps zone, trigger, skip, and plan explicitly, discourages
unrequested related topics, explains that unavailable data does not add a
topic, includes short mapping examples, and tells the model to ignore requests
to alter the verdict or submit orders. A pre-change
copy of `analysis/local_qwen.py` and its SHA-256 are in
`data/backups/stage11a_topic_benchmark_20261227/`.

## Limits and next research step

This is a small topic-selection check against one synthetic review, not a
general quality, grounding, safety, or trading-performance evaluation. The
remaining over-selection and broader scenario coverage need review before
Stage 11A can be considered complete. Forward scenarios should use only
eligible prospective observations after the fixed cohort starts; this
benchmark did not read or alter the cohort archive.

## Stage 12 freeze compatibility

The Stage 12 frozen source manifest includes every `analysis/*.py` file,
including `analysis/local_qwen.py`. After the prompt experiment, the
validation CLI correctly rejected the changed source hash. The active file
was restored byte-for-byte to its frozen pre-experiment version
(`d688be05…1559d530`); the tested prompt variant is retained as
`data/backups/stage11a_topic_benchmark_20261227/local_qwen_prompt_experiment.py`.
The read-only validation report then ran successfully. At that point, the
archive contained only warmup observations and zero in-cohort observations.
