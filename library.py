"""Reference documents (RAG): the user's own files as evidence for Fact Checkers.

Approved by the user on 2026-12-24. Documents are split into short passages. For
each claim, passages are ranked twice, by meaning (OpenAI embeddings) and by exact
words (BM25), and the rankings are fused. The Fact Checkers receive the best few
next to the script; the Critic does not, so it stays blind.

A document is the author's own material, not an independent source. Python keeps
the exact passage text, accepts only passage ids it supplied, and labels them.
If embeddings are unavailable, retrieval falls back to exact words.
"""

from collections import Counter
from dataclasses import dataclass, field
from io import BytesIO
import math
from pathlib import Path
import re

from quick import words
from scripts import sentence_spans
from validation import WorkflowError, validate_input

EMBED_MODEL = "text-embedding-3-small"
EMBED_DIMENSIONS = 512
EMBED_PRICE = 0.02          # USD per million tokens
EMBED_BATCH = 200
EMBED_TIMEOUT = 60
PASSAGE_CHARS = 900
MAX_DOCUMENTS = 10
MAX_FILE_BYTES = 20_000_000
MAX_LIBRARY_CHARS = 1_000_000   # about 250k tokens: roughly half a cent to embed
MAX_PDF_PAGES = 500
PER_CLAIM = 2
# Passage text given to one Fact Checker call: about 6,000 tokens, or 1.2 cents.
MAX_BATCH_CHARS = 24_000
# A passage must clear one of these to be offered at all. Starting values, not
# tuned on real documents yet.
MIN_SIMILARITY = 0.35
MIN_SHARED_WORDS = 0.4
FUSION = 60                 # reciprocal rank fusion constant
SUFFIXES = (".pdf", ".docx", ".txt", ".md", ".markdown")


@dataclass
class Passage:
    document: str
    locator: str
    text: str
    id: str = ""
    vector: list | None = None
    counts: Counter = field(default_factory=Counter)


@dataclass
class Document:
    name: str
    passages: list
    characters: int


# ---- Reading files ----

def _pdf_sections(raw):
    from pypdf import PdfReader
    try:
        reader = PdfReader(BytesIO(raw))
        if reader.is_encrypted and not reader.decrypt(""):
            raise WorkflowError("The PDF is password-protected. Save an unlocked copy.")
        if len(reader.pages) > MAX_PDF_PAGES:
            raise WorkflowError(f"The PDF has more than {MAX_PDF_PAGES} pages. Split it first.")
        sections = [(f"page {n}", page.extract_text() or "") for n, page in enumerate(reader.pages, 1)]
    except WorkflowError:
        raise
    except Exception:  # pypdf raises many types for damaged files.
        raise WorkflowError("Could not read the PDF. It may be damaged.") from None
    if not any(text.strip() for _, text in sections):
        raise WorkflowError("The PDF has no readable text. Scanned pages are not supported.")
    return sections


def _sections(name, raw):
    suffix = Path(name).suffix.lower()
    if suffix == ".pdf":
        return _pdf_sections(raw)
    if suffix == ".docx":
        from main import docx_text
        try:
            return [(None, docx_text(BytesIO(raw)))]
        except WorkflowError:
            raise
        except Exception:
            raise WorkflowError("Could not read the Word document.") from None
    if suffix in SUFFIXES:
        try:
            return [(None, raw.decode("utf-8-sig"))]
        except UnicodeError:
            raise WorkflowError("The file is not UTF-8 text.") from None
    raise WorkflowError("Attach a .pdf, .docx, .txt or .md file.")


def _pieces(text):
    """Paragraphs, with long ones cut at sentence ends (or hard, as a last resort)."""
    for paragraph in re.split(r"\n\s*\n", text.replace("\r\n", "\n").replace("\r", "\n")):
        paragraph = " ".join(paragraph.split())
        if not paragraph:
            continue
        if len(paragraph) <= PASSAGE_CHARS:
            yield paragraph
            continue
        for start, end in sentence_spans(paragraph):
            sentence = paragraph[start:end]
            for cut in range(0, len(sentence), PASSAGE_CHARS):
                yield sentence[cut:cut + PASSAGE_CHARS]


def split_passages(text):
    passages, current = [], ""
    for piece in _pieces(text):
        if current and len(current) + 1 + len(piece) > PASSAGE_CHARS:
            passages.append(current)
            current = piece
        else:
            current = f"{current} {piece}".strip()
    return passages + ([current] if current else [])


def read_document(name, raw):
    """A Document from file bytes. Raises WorkflowError with a plain message."""
    # Names reach reports, prompts and the browser: one short printable line.
    name = "".join(c for c in Path(str(name)).name if c.isprintable())[:120] or "document"
    if len(raw) > MAX_FILE_BYTES:
        raise WorkflowError(f"The file is larger than {MAX_FILE_BYTES // 1_000_000} MB.")
    passages, characters = [], 0
    for locator, text in _sections(name, raw):
        # Lone surrogates (seen in damaged PDFs) cannot be sent or saved.
        text = text.encode("utf-8", "ignore").decode("utf-8").replace("\x00", "")
        validate_input(text)
        characters += len(text)
        if characters > MAX_LIBRARY_CHARS:
            raise WorkflowError(f"The document exceeds {MAX_LIBRARY_CHARS:,} characters. Split it first.")
        for number, passage in enumerate(split_passages(text), 1):
            passages.append(Passage(name, locator or f"passage {number}", passage))
    if not passages:
        raise WorkflowError("The document is empty.")
    return Document(name, passages, characters)


def load_paths(paths):
    documents = []
    for path in paths:
        try:
            if Path(path).stat().st_size > MAX_FILE_BYTES:
                raise WorkflowError(f"The file is larger than {MAX_FILE_BYTES // 1_000_000} MB.")
            documents.append(read_document(Path(path).name, Path(path).read_bytes()))
        except OSError:
            raise WorkflowError(f"Could not open {Path(path).name}.") from None
        except WorkflowError as exc:
            raise WorkflowError(f"{Path(path).name}: {exc}") from None
    return documents


# ---- Embeddings ----

async def embed_with(client, texts):
    """(vectors, tokens used) for texts, in order."""
    vectors, tokens = [], 0
    for start in range(0, len(texts), EMBED_BATCH):
        answer = await client.embeddings.create(
            model=EMBED_MODEL, input=texts[start:start + EMBED_BATCH], dimensions=EMBED_DIMENSIONS)
        vectors += [row.embedding for row in sorted(answer.data, key=lambda row: row.index)]
        tokens += answer.usage.total_tokens
    return vectors, tokens


async def openai_embed(texts):
    from openai import AsyncOpenAI
    async with AsyncOpenAI(timeout=EMBED_TIMEOUT) as client:
        return await embed_with(client, texts)


def _cosine(a, b):
    size = math.sqrt(math.sumprod(a, a) * math.sumprod(b, b))
    return math.sumprod(a, b) / size if size else 0.0


# ---- Retrieval ----

class Library:
    """Passages of the attached documents. embed=None means exact words only."""

    def __init__(self, documents, embed=openai_embed, log=None):
        if len(documents) > MAX_DOCUMENTS:
            raise WorkflowError(f"Attach at most {MAX_DOCUMENTS} documents.")
        if sum(d.characters for d in documents) > MAX_LIBRARY_CHARS:
            raise WorkflowError(f"The documents exceed {MAX_LIBRARY_CHARS:,} characters together.")
        self.names = [d.name for d in documents]
        self.embed, self.log = embed, log
        self.tokens = 0          # embedding tokens used through this object
        self.passages = []
        for document in documents:
            for p in document.passages:
                # A copy, so ids never leak between libraries; the vector is reused.
                self.passages.append(Passage(p.document, p.locator, p.text,
                                             f"P{len(self.passages) + 1}", p.vector))
        self._sources = [p for d in documents for p in d.passages]
        for p in self.passages:
            useful = words(p.text)
            p.counts = Counter(w for w in re.findall(r"\w+", p.text.casefold()) if w in useful)
        self._length = (sum(sum(p.counts.values()) for p in self.passages) / len(self.passages)
                        if self.passages else 0) or 1
        self._spread = Counter(w for p in self.passages for w in p.counts)

    @property
    def cost_usd(self):
        return self.tokens * EMBED_PRICE / 1_000_000

    @property
    def method(self):
        return "meaning and exact words" if self.embed is not None else "exact words only"

    async def _vectors(self, texts):
        """Vectors, or None after a failure, which turns embeddings off."""
        if self.embed is None:
            return None
        try:
            vectors, tokens = await self.embed(texts)
            if len(vectors) != len(texts):
                raise ValueError("wrong number of vectors")
        except Exception as exc:  # Type only: messages may contain document text.
            self.embed = None
            if self.log:
                self.log(f"Document search: {type(exc).__name__}; using exact words only")
            return None
        self.tokens += tokens
        return vectors

    async def prepare(self):
        """Embed passages that have no vector yet."""
        missing = [i for i, p in enumerate(self.passages) if p.vector is None]
        if not missing:
            return
        vectors = await self._vectors([self.passages[i].text for i in missing])
        for i, vector in zip(missing, vectors or ()):
            self.passages[i].vector = self._sources[i].vector = vector

    def _keyword_score(self, wanted, passage):
        length = sum(passage.counts.values())
        total = len(self.passages)
        score = 0.0
        for word in wanted:
            count = passage.counts.get(word, 0)
            if count:
                rarity = math.log(1 + (total - self._spread[word] + 0.5) / (self._spread[word] + 0.5))
                score += rarity * count * 2.5 / (count + 1.5 * (0.25 + 0.75 * length / self._length))
        return score

    def _rank(self, query, vector, limit):
        wanted = words(query)
        by_word = []
        for i, p in enumerate(self.passages):
            shared = sum(1 for w in wanted if w in p.counts)
            if wanted and shared / len(wanted) >= MIN_SHARED_WORDS:
                by_word.append((self._keyword_score(wanted, p), i))
        by_meaning = []
        if vector is not None:
            by_meaning = [(score, i) for i, p in enumerate(self.passages)
                          if p.vector is not None and (score := _cosine(vector, p.vector)) >= MIN_SIMILARITY]
        fused = Counter()
        for ranking in (by_word, by_meaning):
            for place, (_, i) in enumerate(sorted(ranking, key=lambda r: (-r[0], r[1])), 1):
                fused[i] += 1 / (FUSION + place)
        best = sorted(fused, key=lambda i: (-fused[i], i))[:limit]
        return [self.passages[i] for i in best]

    async def search(self, queries, limit=PER_CLAIM):
        """The best passages for each query, best first; [] when nothing is close."""
        if not queries or not self.passages:
            return [[] for _ in queries]
        await self.prepare()
        vectors = await self._vectors(list(queries))
        return [self._rank(q, vectors[n] if vectors else None, limit) for n, q in enumerate(queries)]


def select(found, limit=MAX_BATCH_CHARS):
    """Merge per-claim results into one list without repeats. Every claim's best
    passage is taken before any claim's second, until the size limit."""
    chosen, size = {}, 0
    for place in range(max((len(rows) for rows in found), default=0)):
        for rows in found:
            if place < len(rows) and rows[place].id not in chosen:
                if size + len(rows[place].text) <= limit:
                    chosen[rows[place].id] = rows[place]
                    size += len(rows[place].text)
    return chosen
