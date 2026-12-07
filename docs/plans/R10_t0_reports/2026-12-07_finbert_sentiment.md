# T0 外部评估报告 — FinBERT 类金融情绪模型（本地推理）

> 检索日期: 2026-12-07 · 生成: R10 T0 尽职调查子代理（AI 生成研究笔记，未删改转录）
> 用途: `docs/plans/R10-realtime-market-intelligence-master-plan-20261207.md` 证据附件

---

# T0 Due Diligence: FinBERT-class Sentiment Models for Local Inference

All sources retrieved 2026-12-07. Machine-tested reachability noted where done.

## 1. Identity & maturity
| | ProsusAI/finbert | yiyanghkust/finbert-tone |
|---|---|---|
| Origin | Prosus (MIH AI B.V.) research project; Araci 2019, arXiv:1908.10063 | HKUST (Huang, Wang, Yang); Contemporary Accounting Research 2022 / arXiv:2006.08097 |
| Architecture | BERT-base uncased, 12L/768H/12A, ~110M params (documented) | BERT-base, custom vocab 30,873 (config.json) |
| Training | Domain pretrain on Reuters TRC2 subset; fine-tuned on Financial PhraseBank (itself CC BY-NC-SA 3.0) | Domain pretrain 4.9B tokens (10-K/10-Q 2.5B, earnings calls 1.3B, analyst reports 1.1B); fine-tuned on 10k hand-annotated analyst-report sentences |
| Labels | positive(0)/negative(1)/neutral(2) — config.json id2label | Neutral(0)/Positive(1)/Negative(2) — config.json; **label order differs — integration trap** |
| Maturity | 3.3M downloads/mo, 1.3k likes, 12 community quantizations | 354k downloads/mo, 229 likes |
| Stance | Card says "not an official Prosus product", no support/maintenance promised | Card claims "superior performance on financial tone analysis" — unbenchmarked marketing phrasing |

Sources: huggingface.co/ProsusAI/finbert; huggingface.co/yiyanghkust/finbert-tone (+ raw README.md, config.json via /raw/main/).

## 2. License analysis (CRITICAL)
**ProsusAI/finbert — cc-by-nc-sa-4.0** (HF tag + cardData; quoted from card): "The FinBERT model weights are made available under CC BY-NC-SA 4.0" and "This license restricts commercial use. Use is permitted for non-commercial purposes only, and any adaptations must be shared under the same license." Copyright MIH AI B.V. So: confirmed license, but (a) **non-commercial only** — whether a personal, pre-revenue research platform qualifies is an operator ruling, not mine to assume; (b) **ShareAlike** — fine-tunes/adaptations must also be CC BY-NC-SA; (c) downstream data license contagion: Financial PhraseBank is CC BY-NC-SA 3.0 (documented on card). Verdict: **RESTRICTED** (usable for research-only stages pending recorded NC ruling; hard-blocked from any monetized/commercial use).

**yiyanghkust/finbert-tone — NO license.** API `cardData.license: None`; file listing (with blobs=true) shows **no LICENSE file** (only .gitattributes, README, config, pytorch_model.bin, tf_model.h5, vocab.txt); README has no license statement. Its GitHub repo (github.com/yya518/FinBERT) is Apache-2.0 but **covers code only** — "no explicit license statement specifically covering the trained model weights". Unlicensed weights = all rights reserved by default. Per our gate (hard-block on unconfirmed license): **BLOCKED**.

## 3. Local inference viability (Windows 11, CPU-only)
- Footprint (documented, HF API): ProsusAI model.safetensors 437,965,908 B (~418 MiB) fp32; tone pytorch_model.bin 439,101,405 B, **no safetensors, no tokenizer_config.json in repo**. RAM in-process: ~0.6–1 GB peak (inference, estimate).
- Throughput: **estimate, not vendor-documented** — BERT-base text classification on a modern laptop CPU: single-digit to low-tens sentences/sec PyTorch fp32 at short lengths; ONNX int8 typically 2–4x faster. External anchors: ~50 examples/s CPU (news.ycombinator.com/item?id=29563043); 3,000 inf/s on optimized 36-core server (about.roblox.com/newsroom/2020/05/scaled-bert-serve-1-billion-daily-requests-cpus). Daily news volumes here are trivially within budget. Must be validated by measurement at integration time.
- Toolchain: standard `BertForSequenceClassification` + pipeline; no custom code, no trust_remote_code — works on any current transformers 4.x. ONNX path: `optimum` export + dynamic int8 quantization; 12 community quantizations exist for ProsusAI (documented ecosystem evidence the path works). **Verdict: viable.**

## 4. Input/output contract
- Both: BERT `max_position_embeddings=512`; ProsusAI tokenizer_config `model_max_length: 512`, `do_lower_case: true` (uncased). WordPiece; headline+summary must fit ≤512 tokens after truncation (~350–400 English words) — long summaries get silently truncated; practice: score headline and summary separately and aggregate (inference/design note).
- Output: softmax over 3 classes; batch inference supported via pipeline list input (README example shows `nlp(sentences)`).
- Tone model has no tokenizer_config.json — must pass `BertTokenizer` explicitly per README.

## 5. Honest capability boundary (fact, no promise)
Both models output sentiment polarity/tone of financial text. They do **not** predict market direction, returns, or price moves. Whether they add incremental value over an LLM-as-analyst (DeepSeek gateway already present on this machine) is an empirical R6/R7 question; zero performance claims are made here.

## 6. Alternatives (one line each)
- **FinGPT** (github.com/AI4Finance-Foundation/FinGPT): code MIT, but weights live per-model on HF and inherit upstream base-model licenses (Llama-2 etc., not enumerated) — heavier 7B-class CPU inference, murkier license surface. Documented from repo README.
- **LLM-judge via existing DeepSeek gateway**: no new license/data-rights surface, budget-bounded; **not offline** — fails the local-inference property this T0 was scoped for; useful as R6/R7 comparison arm.
- **Loughran-McDonald lexicon**: "free for use in academic research"; "For commercial licenses, please contact loughranmcdonald@gmail.com" (sraf.nd.edu/loughranmcdonald-master-dictionary) — same NC determination needed; deterministic, ~0 footprint, but coarse (no negation/context handling).

## 7. Reproducibility from China network (tested from this machine, 2026-12-07)
- huggingface.co API: **HTTP 200 in 1.29s** — direct HF currently reachable.
- hf-mirror.com: **HTTP 308** (redirect, host reachable) — viable fallback via `HF_ENDPOINT=https://hf-mirror.com` (standard mirror usage; only reachability tested, not a download).
- One-time download: ~0.5 GB for one model (safetensors 418 MiB + vocab 226 KB). Weights were NOT downloaded (scope rule respected).

## 8. Recommendation
**REUSE ProsusAI/finbert** — license is the only fully confirmed one of the pair, model is mature (3.3M dl/mo), tiny (418 MiB), standard-transformers, CPU-viable with a documented quantization path, and integration cost is near-zero; decide keep-vs-skip on empirical R6/R7 comparison vs LLM-judge, not on this report.
**License verdicts:** ProsusAI/finbert: **RESTRICTED** (CC BY-NC-SA 4.0 — usable only after operator records a non-commercial ruling; ShareAlike applies to adaptations; BLOCKED for any future monetized use). yiyanghkust/finbert-tone: **BLOCKED** (no license on weights — fails the unconfirmed-license hard gate; do not integrate unless HKUST adds a license or grants written permission).
finbert-tone's domain pretraining (analyst reports/earnings calls) is scientifically attractive — if desired, the honest path is contacting the authors, not using unlicensed weights.
