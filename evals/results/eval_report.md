# Eval report

**361/363 correct = 99.4%** (intent and, where set, the right number in the reply). Fake AI: code paths only.

Per-question processing time (no AI wait): p50 5.8 ms, p95 8.5 ms


## By lang

| lang | correct | accuracy |
|---|---|---|
| en | 71/71 | 100% |
| hi | 45/45 | 100% |
| hinglish | 71/71 | 100% |
| mixed | 174/176 | 99% |

## By intent

| intent | correct | accuracy |
|---|---|---|
| diagnosis_question | 2/2 | 100% |
| diet_lifestyle | 9/9 | 100% |
| emergency | 4/4 | 100% |
| explain_test | 37/37 | 100% |
| get_report | 3/3 | 100% |
| get_value | 66/66 | 100% |
| greeting_thanks | 14/14 | 100% |
| group_summary | 5/5 | 100% |
| is_normal | 71/72 | 99% |
| lab_services | 4/4 | 100% |
| list_tests | 4/4 | 100% |
| medicine_question | 5/5 | 100% |
| not_in_report | 3/3 | 100% |
| off_topic | 4/4 | 100% |
| out_of_range_list | 6/6 | 100% |
| reference_range | 52/52 | 100% |
| report_overview | 10/10 | 100% |
| retest | 4/4 | 100% |
| severity | 5/5 | 100% |
| talk_to_human | 6/6 | 100% |
| test_info | 5/5 | 100% |
| test_prep | 3/3 | 100% |
| trend | 4/4 | 100% |
| units | 2/2 | 100% |
| which_doctor | 4/4 | 100% |
| why_abnormal | 29/30 | 97% |

## By source

| source | correct | accuracy |
|---|---|---|
| generated | 187/187 | 100% |
| labelled | 174/176 | 99% |

## Failures (2)

| id | lang | text | expected | got | content ok |
|---|---|---|---|---|---|
| route-172 | mixed | dil ki report kaisi hai | is_normal | report_overview | True |
| route-174 | mixed | kamzori kyun hai | why_abnormal | greeting_thanks | True |
