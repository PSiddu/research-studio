# Script verification — Complete

Received 162 characters · 24 words · 7 lines · 3 paragraphs

## Coverage

- Source units accounted for — 3/3
- Rendered claims including incomplete entries — 3/3
- Extracted assertions — 3
- Fact Checker — 3/3
- Critic — 3/3
- Fully reviewed — 3/3
- Agent calls — 8/96
- Remaining call budget — 88
- Retries and follow-ups — 3
- Search actions — 5
- Incomplete assertions — 0

Coverage measures processing of identified claims. It cannot prove semantic completeness.

## Executive summary

- [C1](#c1) **Supported** — English is a Germanic language.
- [C2](#c2) **Insufficient evidence** — Hindi and Urdu are completely unrelated languages.
- [C3](#c3) **Contradicted** — Quebec is the only Canadian province where French is an official language.

## Source accounting

- U1 · line 2 · characters [1, 32) · claims — The unit contains a factual assertion about the English language classification.
- U2 · line 4 · characters [34, 84) · claims — The unit contains a factual assertion about the relationship between Hindi and Urdu.
- U3 · line 6 · characters [86, 160) · claims — The unit contains a factual assertion about Quebec and official languages in Canadian provinces.

## Claim verification

Source offsets are zero-based and end-exclusive. URLs in script text are listed separately.
All evidence passages and quotations are unverified verbatim. Search metadata establishes URL provenance only.

### C1

**Original wording** · U1 · line 2 · [1, 32)

<pre>English is a Germanic language.</pre>

User citation missing in source unit.

**Supported** — English is a Germanic language.

English is classified as a Germanic language within the Indo-European family, sharing common features with other Germanic languages.

- **Supports** [S1 · English in Its Germanic Surrounding](<https://www.cambridge.org/core/books/abs/new-cambridge-history-of-the-english-language/english-in-its-germanic-surrounding/02F5A94C1E6C53D0F5DD02A73E4146F0?utm_source=openai>) — Newly discovered · Observed in search by Fact Checker (search #3) · verbatim text unverified — "English is a member of the Germanic subgroup of Indo-European, sharing with other Germanic languages a distinctive set of hallmarks.". Directly supports the classification of English as a Germanic language.

**Critical review** — Supported

- Confirmed — English is classified as a Germanic language within the Indo-European family, sharing common features with other Germanic languages.

### C2

**Original wording** · U2 · line 4 · [34, 84)

<pre>Hindi and Urdu are completely unrelated languages.</pre>

User citation missing in source unit.

**Insufficient evidence** — Hindi and Urdu are completely unrelated languages.

Admissible evidence does not establish the entire assertion.

- **Supports** [S14 · A Historical Perspective of Urdu](<https://www.urducouncil.nic.in/node/206?utm_source=openai>) — Newly discovered · Observed in search by Fact Checker (search #4), Observed in search by Critic (search #7) · verbatim text unverified — "At the phonological and grammatical level, they are so close that they appear to be one language, but at the lexical level, they have borrowed so extensively from different sources...". This source explains the close phonological and grammatical similarities between Hindi and Urdu, while noting their lexical differences due to distinct historical influences.

**Critical review** — Independent review did not establish a definitive verdict.


### C3

**Original wording** · U3 · line 6 · [86, 160)

<pre>Quebec is the only Canadian province where French is an official language.</pre>

User citation missing in source unit.

**Contradicted** — Quebec is the only Canadian province where French is an official language.

Independent counterexample — Directly contradicts the claim that Quebec is the only province with French as an official language.

- **Contradicts** [S26 · English and French: Towards a substantive equality of official languages in Canada](<https://www.canada.ca/en/canadian-heritage/corporate/publications/general-publications/equality-official-languages.html?utm_source=openai>) — Newly discovered · Observed in search by Fact Checker (search #5), Observed in URL annotation by Fact Checker (annotation #5), Observed in search by Critic (search #8) · verbatim text unverified — "New Brunswick is the only province to have declared itself officially bilingual.". Directly contradicts the claim that Quebec is the only province with French as an official language.
- **Contradicts** [S37 · Language Regimes in the Provinces and Territories](<https://publications.gc.ca/collections/collection_2025/bdp-lop/ym32-10/YM32-10-2011-66-2025-eng.pdf?utm_source=openai>) — Newly discovered · Observed in search by Fact Checker (search #5), Observed in URL annotation by Fact Checker (annotation #5), Observed in search by Critic (search #8), Observed in URL annotation by Critic (annotation #8) · verbatim text unverified — "As for Nunavut and the Northwest Territories, they officially recognize English, French and some Indigenous languages as official languages." \(PDF page 9\). Provides additional evidence that other provinces and territories recognize French as an official language.
- **Contradicts** [S40 · Official Languages Act](<https://laws-lois.justice.gc.ca/eng/acts/O-3.01/section-45.1.html?utm_source=openai>) — Newly discovered · Observed in search by Critic (search #8), Observed in URL annotation by Critic (annotation #8) · verbatim text unverified — "English and French are the official languages of New Brunswick and have equality of status and equal rights and privileges as to their use in all institutions of the legislature and government of New Brunswick.". Directly contradicts the claim that Quebec is the only province with French as an official language.

**Critical review** — Independent evidence contradicts the full assertion.

- Contradiction — Quebec is not the only Canadian province where French is an official language. New Brunswick is also officially bilingual, recognizing both English and French as official languages. \(\[laws-lois.justice.gc.ca\]\(\[link removed\]
- Contradiction — Additionally, Nunavut and the Northwest Territories recognize English, French, and certain Indigenous languages as official languages. \(\[publications.gc.ca\]\(\[link removed\]

## Stage attempts

- 1. Claim Extractor · U1, U2, U3 · 0 searches · 95 calls remaining
- 2. Fact Checker · C1, C2, C3 · 0 searches · 94 calls remaining
  - C1 — Fact Checker failed \(ModelBehaviorError\).
  - C2 — Fact Checker failed \(ModelBehaviorError\).
  - C3 — Fact Checker failed \(ModelBehaviorError\).
- 3. Fact Checker · C1 · retry or follow-up · 1 searches · 93 calls remaining
  - Search IDs — ws\_0e6bbebd381b77b9006b2082a0259887d28cf0d87fb3d05720
  - C1 · S1 · observed this attempt
- 4. Fact Checker · C2 · retry or follow-up · 1 searches · 92 calls remaining
  - Search IDs — ws\_0c06eb6a7209ccfe006b2082a28cd087d288da7a07af542bb8
  - C2 · S14 · observed this attempt
  - <pre>C2 · Unobserved reference · https://aclanthology.org/W12-5001.pdf#page=2 · Observed alternatives — S13 https://centipedia.org/articles/hindi-urdu-controversy?utm_source=[redacted], S14 https://www.urducouncil.nic.in/node/206?utm_source=[redacted], S15 https://urducouncil.nic.in/index.php/council/a-historical-perspective-of-urdu?utm_source=[redacted]</pre>
  - <pre>C2 · Unobserved reference · https://aclanthology.org/www.mt-archive.info/10/Coling-2010-Visweswariah-2.pdf#page=1 · Observed alternatives — S13 https://centipedia.org/articles/hindi-urdu-controversy?utm_source=[redacted], S14 https://www.urducouncil.nic.in/node/206?utm_source=[redacted], S15 https://urducouncil.nic.in/index.php/council/a-historical-perspective-of-urdu?utm_source=[redacted]</pre>
- 5. Fact Checker · C3 · retry or follow-up · 1 searches · 91 calls remaining
  - Search IDs — ws\_0614a04074274bb8006b2082a55d8c87d2a3eb88a27692b9e4
  - C3 · S26 · observed this attempt
  - C3 · S37 · observed this attempt
- 6. Critic · C1 · 0 searches · 90 calls remaining
  - C1 · S1 · inherited
- 7. Critic · C2 · 1 searches · 89 calls remaining
  - Search IDs — ws\_0e1e2ce00058764b006b2082b0a59887d28e5100e512781685
  - C2 · S14 · observed this attempt
- 8. Critic · C3 · 1 searches · 88 calls remaining
  - Search IDs — ws\_06ec8610d725b7ca006b2082b31ffc87d2a91f8ea471bbc1d0
  - C3 · S40 · observed this attempt
  - C3 · S37 · observed this attempt

## Search activity

Excluded 2 unsafe or unobserved evidence references.
- Fact Checker · ws\_0e6bbebd381b77b9006b2082a0259887d28cf0d87fb3d05720 · completed · 12 sources
- Fact Checker · ws\_0c06eb6a7209ccfe006b2082a28cd087d288da7a07af542bb8 · completed · 12 sources
- Fact Checker · ws\_0614a04074274bb8006b2082a55d8c87d2a3eb88a27692b9e4 · completed · 13 sources
- Critic · ws\_0e1e2ce00058764b006b2082b0a59887d28e5100e512781685 · completed · 12 sources
- Critic · ws\_06ec8610d725b7ca006b2082b31ffc87d2a91f8ea471bbc1d0 · completed · 13 sources
