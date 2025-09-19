Compact thread summarization — ideas and options

Goal

Provide Phase 4 with a compact, useful extractive summary of a whole thread. Summaries should be compact (one short paragraph or a small list of sentences), deterministic, and traceable (every sentence points back to a message_id and sender). The summary should help Phase 4 derive features about thread intent, topicality, and signal without shipping the full thread text.

Contract (inputs/outputs)

- Inputs: ordered thread messages with cleaned `body_clean_no_sig`, `message_id`, `sender`, `date_iso`, `depth`, `file_path`.
- Outputs (per-thread):
  - `summary.short_paragraph` (string): 1–3 short sentences (~150–350 chars)
  - `summary.summary_sentences` (array): 2–6 sentence objects {`text`,`message_id`,`sender`,`position`}
  - `summary.summary_method` (string): algorithm tag, e.g. `tfidf-mmr-v1` or `embed-mmrv1`
  - `summary.char_count` (int): character length of `short_paragraph`

Design rationale

- Extractive, not generative: keeps provenance, avoids hallucination, is cheap and auditable.
- Prefer diversity-aware selection (MMR or embeddings+clustering) to avoid redundant sentences.
- Use month-level IDF or corpus-level stats where available to favor distinguishing tokens.

Candidate algorithms & libraries

1) TF-IDF + MMR (scikit-learn)
- Tools: `scikit-learn`'s `TfidfVectorizer` + small MMR implementation.
- Pros: fast, simple, deterministic, low memory; leverages Phase 3 month-level IDF.
- Cons: lexically-driven; misses paraphrases.

2) TextRank / LexRank (Sumy or small TextRank impl)
- Tools: `sumy` (provides TextRank, LexRank, Luhn, LSA), or a custom TextRank implementation.
- Pros: unsupervised centrality-based selection, widely used for extractive summarization.
- Cons: can pick redundant sentences; sensitive to noisy input.

3) YAKE / RAKE for keyword-driven selection
- Tools: `yake`, `rake-nltk`.
- Pros: finds local keywords; can bias sentence selection toward sentences containing high-value keywords.
- Cons: keyword-focused summaries may miss structure/intent.

4) Sentence embeddings + clustering or MMR (sentence-transformers)
- Tools: `sentence-transformers` (e.g., `all-MiniLM-L6-v2`), scikit-learn for clustering or faiss for ANN.
- Pros: captures semantic similarity, robust to lexical variation, good diversity with MMR/clustering.
- Cons: model download required; higher CPU/memory; still deterministic for extractive selection.

5) spaCy utilities
- Tools: `spaCy` for sentence segmentation, tokenization, language detection, and NER (already used elsewhere).
- Pros: reliable sentence splitting and language support; fast.
- Cons: language-specific models may be needed for non-English.

Recommended pipelines

A — Default (fast, minimal infra)
- Preprocess message bodies (reuse current cleaning): remove quotes/code, collapse whitespace.
- Extract sentences with spaCy (fallback to simple punctuation split if spaCy is unavailable).
- Build TF-IDF on candidate sentences for the thread; compute month-level IDF if available.
- Score sentences by TF-IDF relevance; apply MMR to select up to N sentences (N=3).
- Reorder selected sentences by original position; join to form `short_paragraph`.
- Output sentence provenance.

B — Improved (diversity + month context)
- Use month-level corpus to compute IDF (Phase 3 may already compute token stats).
- Apply TF-IDF scoring then MMR with explicit diversity parameter (lambda) to balance relevance vs diversity.
- Optionally prioritize sentences from root messages or messages with high participant influence.

C — Semantic (recommended if allowed)
- Sentence-split + embed all sentences using `sentence-transformers` (all-MiniLM-L6-v2 recommended).
- Compute thread centroid or cluster sentence embeddings (KMeans or agglomerative).
- Choose representative sentence per cluster (closest to centroid) up to budget; apply MMR if needed.
- Reorder by original position for readability.

Schema suggestion to attach to Phase 3 JSONL

"summary": {
  "short_paragraph": "...",
  "summary_sentences": [
    {"text":"...","message_id":"...","sender":"...","position":0},
    ...
  ],
  "summary_method":"tfidf-mmr-v1",
  "char_count": 234
}

Parameters to expose (configurable)

- `method`: tfidf-mmr | textrank | embed-mmrv1
- `sentence_limit`: default 3
- `char_budget`: default 300
- `candidate_pool_limit`: default 30
- `embed_model`: default `all-MiniLM-L6-v2` (if embeddings used)

Edge cases & handling

- Very large threads: chunk messages (e.g., blocks of 100 messages), summarize each chunk, then summarize the chunk summaries.
- Short threads: return the first non-quoted sentence or a short excerpt.
- Multilingual threads: detect primary language; filter or run per-language pipeline.
- High-code/noise threads: tighten code-detection thresholds; favor subject lines and non-code sentences.

Evaluation ideas

- Human eval on a sample set: score coverage, conciseness, and non-redundancy.
- Automatic checks: ensure char_count within budget, sentences map to unique message_ids where possible, and pairwise similarity below threshold for diversity.
- If you have labeled summaries, compute ROUGE (optional).

Runtime & resource notes

- TF-IDF/MMR and TextRank are CPU-light and scale well.
- Sentence-transformers requires downloading models (20–100MB) and more CPU; inference is still fast for short texts and can be batched.
