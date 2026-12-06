> Copy of the generated Phase 15 results overview, kept as generated. The original (git-ignored) is `storage/evaluation/soccernet-gsr/20261005T190256Z-b2071b05c157/results_overview.md`; the JSON and CSV files it mentions are beside the original.

# Phase 15: real SoccerNet-GSR evaluation

On three deterministically selected SoccerNet-GSR validation clips from three distinct source games, detection F1 was 87.01%, tracking IDF1 was 76.44%, and automatic team accuracy was 6.12%. Only 3 of 49 eligible identities received a known team; 46 were Unknown. The 100% classified-only accuracy applies to those three identities and does not establish reliable team classification.

## Source, selection and alignment

Official release: [SoccerNet/SN-GSR-2025](https://huggingface.co/datasets/SoccerNet/SN-GSR-2025), revision `ce84ee7d9acb2f9fe999ceed2b38e303ffa5efb9`, `valid.zip`; every selected annotation declares version 1.3. The public release was ungated. Selected ZIP members passed length/CRC32 checks and retain local SHA-256 hashes. The full 11.17 GB archive hash was not verified because only selected byte ranges were downloaded.

The metadata-only sorted scan selected SNGS-021/game 2, SNGS-039/game 3 and SNGS-078/game 5. All 37 skipped clips were from already represented games; the complete audit is in the frozen selection/provenance. No accuracy, jersey colour or apparent difficulty influenced selection. No fourth/fifth clip was added.

Each clip uses consecutive source JPEGs 000001..000150, corresponding to evaluator and production frames 0..149: 150 frames at 25 FPS, 1920 x 1080, six seconds. Total: 450 frames / 18 seconds. Every frame passed an exact decoded-pixel comparison through production VideoFrames; mismatches: 0. Frames 0/75/149 (source 000001/000076/000150) were also visually checked against GT boxes. This was assistant inspection, not a new human annotation.

## Coverage

Human keyframe labels plus source interpolation provide persistent clip-local IDs. Score outfield players and goalkeepers; ignore referee boxes consistently. No GT box repairs/clipping were needed.

| Clip | Game | Frames | Scored GT boxes | GT/team-labelled identities | Ignored referee boxes |
| --- | --- | ---: | ---: | ---: | ---: |
| SNGS-021 | 2 | 150 | 2250 | 15 / 15 | 300 |
| SNGS-039 | 3 | 150 | 2653 | 21 / 21 | 192 |
| SNGS-078 | 5 | 150 | 1700 | 13 / 13 | 150 |
| Total | 3 games | 450 | 6603 | 49 / 49 | 642 |

## Detection

One-to-one matching at IoU >= 0.50. AP50 is confidence-ranked all-points AP on saved predictions (confidence floor 0.25), not COCO mAP. Matched referee candidates are ignored; other unlabelled person candidates can count as FP.

| Clip | Predictions | Ignored predictions | TP | FP | FN | Precision | Recall | F1 | Mean matched IoU | AP50 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| SNGS-021 | 2230 | 185 | 1950 | 95 | 300 | 95.35% | 86.67% | 90.80% | 0.8209 | 86.02% |
| SNGS-039 | 2823 | 112 | 2254 | 457 | 399 | 83.14% | 84.96% | 84.04% | 0.7661 | 74.61% |
| SNGS-078 | 1773 | 164 | 1438 | 171 | 262 | 89.37% | 84.59% | 86.91% | 0.7837 | 83.10% |
| OVERALL | 6826 | 461 | 5642 | 723 | 961 | 88.64% | 85.45% | 87.01% | 0.7895 | 81.40% |

## Tracking

Existing motmetrics CLEAR MOT/Identity aggregation, with IDs scoped per clip. MOTP is mean 1-IoU distance; lower is better.

| Clip | IDF1 | MOTA | MOTP distance | ID switches | FP | FN | Fragmentations |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| SNGS-021 | 87.64% | 81.42% | 0.1762 | 6 | 83 | 329 | 16 |
| SNGS-039 | 66.61% | 66.83% | 0.2292 | 28 | 274 | 578 | 73 |
| SNGS-078 | 76.94% | 71.82% | 0.2149 | 24 | 78 | 377 | 26 |
| OVERALL | 76.44% | 73.09% | 0.2065 | 58 | 435 | 1284 | 115 |

## Automatic teams

Mapping used **jersey-color references extracted from human-labelled SoccerNet team annotations**: fixed GT outfield torso crops on frames 0,15,30; median CIE Lab and ascending (L,a,b) ordering. SNGS-021/039: left -> Team A, right -> Team B. SNGS-078: right -> Team A, left -> Team B. References and mappings were frozen before inference. No manual overrides, accuracy-maximizing permutation or threshold tuning were used.

Team metrics use spatial GT/predicted-track identity association, independent of team labels. Unassociated eligible GT identities count as Unknown. Class precision is unavailable when no identity is predicted for that class.

| Clip | Eligible GT identities | Associated | Accuracy | Unknown | Unknown rate | Coverage | Classified-only accuracy |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| SNGS-021 | 15 | 14 | 20.00% | 12 | 80.00% | 20.00% | 100.00% |
| SNGS-039 | 21 | 19 | 0.00% | 21 | 100.00% | 0.00% | Unavailable |
| SNGS-078 | 13 | 13 | 0.00% | 13 | 100.00% | 0.00% | Unavailable |
| OVERALL | 49 | 46 | 6.12% | 46 | 93.88% | 6.12% | 100.00% |

| Clip | Class | Precision | Recall | F1 | Support |
| --- | --- | ---: | ---: | ---: | ---: |
| SNGS-021 | team_a | Unavailable | 0.00% | 0.00% | 7 |
| SNGS-021 | team_b | 100.00% | 37.50% | 54.55% | 8 |
| SNGS-039 | team_a | Unavailable | 0.00% | 0.00% | 11 |
| SNGS-039 | team_b | Unavailable | 0.00% | 0.00% | 10 |
| SNGS-078 | team_a | Unavailable | 0.00% | 0.00% | 5 |
| SNGS-078 | team_b | Unavailable | 0.00% | 0.00% | 8 |
| OVERALL | team_a | Unavailable | 0.00% | 0.00% | 23 |
| OVERALL | team_b | 100.00% | 11.54% | 20.69% | 26 |

Aggregate confusion matrix (rows GT, columns prediction):

| GT | Team A | Team B | Unknown |
| --- | ---: | ---: | ---: |
| team_a | 0 | 0 | 23 |
| team_b | 0 | 3 | 23 |

## Processing diagnostics (not accuracy)

| Clip | Detections | Unique predicted tracks | Known team tracks | Unknown tracks |
| --- | ---: | ---: | ---: | ---: |
| SNGS-021 | 2230 | 25 | 3 | 22 |
| SNGS-039 | 2823 | 49 | 0 | 49 |
| SNGS-078 | 1773 | 35 | 0 | 35 |

## CPU runtime

WSL2, Intel Core i5-1250P, 16 logical CPUs; Python 3.14.4, PyTorch 2.14.1+cpu, Ultralytics headless 8.4.170, CUDA=False. Models were loaded twice: first-clip smoke and then the remaining-clips process. The first clip was reused, without repeated YOLO. No heavyweight regression tests ran concurrently with inference.

| Clip | Frames / duration | Model construction s | Detection s | Detection effective FPS | Tracking s | Team classification s |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| SNGS-021 | 150 / 6 s | 0.354 | 16.919 | 8.866 | 0.311 | 40.078 |
| SNGS-039 | 150 / 6 s | 0.352 | 16.702 | 8.981 | 0.345 | 69.274 |
| SNGS-078 | 150 / 6 s | Not repeated | 16.006 | 9.372 | 0.236 | 39.934 |

Detection stages total 49.627 s (9.068 effective FPS across 450 frames), tracking 0.892 s, team classification 149.286 s. Stage timers total 199.805 s; adding the two model-construction timers gives **200.510 s**. These sums exclude downloading, lossless preparation, provenance/hash validation, Python/torch imports and evaluator time. Scoring itself took 3.129 s and is not inference throughput.

Detection timing includes decoding, CSV writes and first-call lazy setup. Model construction excludes the prior torch environment probe. Team timing includes bounded sampled-frame decoding and colour extraction; the 150-frame denominator describes source footage, not 150 jersey crops. Lossless MOV seeking on /mnt/d differs from ordinary compressed-upload performance.

| Clip | YOLO calls total s | First call s | Remaining 149 calls s |
| --- | ---: | ---: | ---: |
| SNGS-021 | 6.720 | 1.591 | 5.129 |
| SNGS-039 | 7.187 | 2.105 | 5.083 |
| SNGS-078 | 5.163 | 0.045 | 5.118 |

## Unavailable coordinates and limitations

Calibration/held-out homography and player pitch-coordinate error remain unavailable. Four verified image/world fit pairs plus independent validation landmarks were not established from the selected line polylines; there are no explicit camera-parameter records. Camera motion also prevents assuming one fixed calibration. No homography was fitted from player GT positions. External SoccerNet pitch estimates are preserved but are not surveyed athlete measurements. `coordinate_metrics.csv` is intentionally absent.

This is 18 seconds of moving-camera broadcast 11v11 footage, not broad football validation or an official SoccerNet leaderboard submission. Resolution, compression, zoom, player scale, occlusion, lighting and stadium conditions differ from arbitrary user footage and 5v5 recordings. Short intervals and conservative jersey evidence requirements can limit team coverage; this run does not isolate the causes of Unknown predictions. The observed Unknown rate is a substantive weakness. No production algorithm or threshold was changed to improve these results. No Phase 16 work was performed.

## Evidence

`evaluation_summary.json` holds complete per-clip results, source provenance, frozen references and exact runtime details. `configuration.json` records input/source/weights hashes. Detection/tracking/team/runtime and confusion-matrix CSVs are beside this overview. Source/frozen manifests live in `data/external/soccernet_gsr/`; cached real predictions live in `storage/evaluation_inputs/soccernet-gsr-distinct-games-v1/`. All runtime data remains outside Git/SQLite. The initial one-clip report remains in `storage/evaluation/soccernet-gsr-smoke/`.

## Final verification

118 focused evaluator/adapter/plumbing tests and 227 CV regression tests passed.
The complete backend suite ran once: 1,079 passed, 0 failed, 0 errors, 0 skipped
in 611.22 seconds. Four existing JUnit record_property warnings are recorded.
Ruff check/format (208 files), evaluation CLI and WSL FastAPI import/lifespan/health
passed. Production, evaluator, dataset and weights fingerprints still match this
run. See verification.json and the retained JUnit paths. Windows startup lacked
the existing reportlab dependency; the complete WSL environment passed without
unrelated package installation. Frontend functionality/tests were untouched.

Phase 15 is complete. Phase 16 remains pending.
