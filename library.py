"""Reference documents (RAG): the user's own files as evidence for Fact Checkers.

Approved by the user on 2026-12-24. Documents are split into short passages. For
each claim, passages are ranked twice, by meaning (OpenAI embeddings) and by exact
words (BM25), and the rankings are fused. The Fact Checkers receive the best few
next to the script; the Critic does not, so it stays blind.

A document is the author's own material, not an independent source. Python keeps
the passage text, accepts only passage ids it supplied, and labels them. If
embeddings are unavailable, retrieval falls back to exact words and says so.
"""

from array import array
import asyncio
from collections import Counter
from dataclasses import dataclass, field
from io import BytesIO
import math
from pathlib import Path
import re
from statistics import median
import unicodedata
from urllib.parse import unquote

from quick import STOPWORDS, plain_reason
from scripts import sentence_spans
from validation import URL_SECRET, WorkflowError, validate_input

EMBED_MODEL = "text-embedding-3-small"
EMBED_DIMENSIONS = 512
EMBED_PRICE = 0.02          # USD per million tokens
EMBED_BATCH = 64            # passages per request; EMBED_AT_ONCE requests run together
EMBED_AT_ONCE = 4
EMBED_TIMEOUT = 60
PASSAGE_CHARS = 600
OVERLAP_CHARS = 160         # a sentence up to this long is repeated in the next passage
MAX_DOCUMENTS = 10
MAX_FILE_BYTES = 20_000_000
MAX_LIBRARY_CHARS = 1_000_000   # about 250k tokens: roughly half a cent to embed
MAX_PDF_PAGES = 500
PER_CLAIM = 2
# Passage text given to one Fact Checker call: about 6,000 tokens, or 1.2 cents.
# A full batch of claims always fits its best passages (25 x 600 characters).
MAX_BATCH_CHARS = 24_000
# A passage must clear one of these to be offered at all. Set on 20 labelled
# questions: right passages scored 0.31 or more, irrelevant ones 0.22 or less.
MIN_SIMILARITY = 0.30
MIN_SHARED = 0.27           # share of the claim's words, weighted by how rare they are
FUSION = 60                 # reciprocal rank fusion constant
SUFFIXES = (".pdf", ".docx", ".txt", ".md", ".markdown")


@dataclass
class Passage:
    document: str
    locator: str
    text: str
    heading: str = ""
    id: str = ""
    vector: array | None = None
    counts: Counter = field(default_factory=Counter)


@dataclass
class Document:
    name: str
    passages: list
    characters: int
    note: str | None = None     # something the author should know, such as unreadable pages


# ---- Reading files ----

def _pdf_pages(raw):
    from pypdf import PdfReader
    try:
        reader = PdfReader(BytesIO(raw))
        if reader.is_encrypted and not reader.decrypt(""):
            raise WorkflowError("The PDF is password-protected. Save an unlocked copy.")
        if len(reader.pages) > MAX_PDF_PAGES:
            raise WorkflowError(f"The PDF has more than {MAX_PDF_PAGES} pages. Split it first.")
        pages = [page.extract_text() or "" for page in reader.pages]
    except WorkflowError:
        raise
    except Exception:  # pypdf raises many types for damaged files.
        raise WorkflowError("Could not read the PDF. It may be damaged.") from None
    if not any(text.strip() for text in pages):
        raise WorkflowError("The PDF has no readable text. Scanned pages are not supported.")
    return pages


def _read_text(name, raw):
    suffix = Path(name).suffix.lower()
    if suffix == ".docx":
        from main import docx_text
        try:
            return docx_text(BytesIO(raw), structured=True)
        except WorkflowError:
            raise
        except Exception:
            raise WorkflowError("Could not read the Word document.") from None
    if suffix in SUFFIXES:
        try:
            return raw.decode("utf-8-sig")
        except UnicodeError:
            raise WorkflowError("The file is not UTF-8 text.") from None
    raise WorkflowError("Attach a .pdf, .docx, .txt or .md file.")


def _clean(text):
    """Undo what typesetting does to words, and drop links that carry credentials."""
    # Lone surrogates (seen in damaged PDFs) cannot be sent or saved.
    text = text.encode("utf-8", "ignore").decode("utf-8").replace("\x00", "")
    text = unicodedata.normalize("NFC", text.replace("\r\n", "\n").replace("\r", "\n"))
    text = re.sub("[\ufb00-\ufb06]", lambda m: unicodedata.normalize("NFKC", m[0]), text)  # ligatures
    text = re.sub("\u00ad\\n?|[\u200b\u2060\ufeff]", "", text)  # soft hyphens, invisible marks

    def rejoin(match):
        """A word split at a line end; real hyphens (well-known, 1909-1916) stay."""
        left, right = match[1], match[2]
        hyphenated = f"{left}-{right}"
        real = (left[-1].isdigit() or right[0].isdigit() or right[0].isupper() and not left.isupper()
                or re.search(rf"\b{re.escape(hyphenated)}\b", text, re.IGNORECASE))
        return hyphenated if real else left + right
    text = re.sub(r"(\w+)-[ \t]*\n[ \t]*(\w+)", rejoin, text)
    return re.sub(r'(?i)https?://[^\s<>"\']+',
                  lambda m: "[link removed]" if URL_SECRET.search(
                      unquote(unquote(m[0])).replace("&amp;", "&")) else m[0], text)


def _is_heading(line):
    return (0 < len(line) <= 80 and len(line.split()) <= 12 and line[-1] not in ".!?;:,"
            and line[0] not in "-*\u2022|" and any(c.isalpha() for c in line) and "|" not in line)


def _mark_pdf_headings(text):
    """PDF text has no blank lines. Set apart lines that look like headings: much
    shorter than the column, after a finished sentence and before a new one."""
    lines = [line.strip() for line in text.split("\n") if line.strip()]
    usual = median([len(line) for line in lines if len(line) > 20] or [0])
    out = []
    for i, line in enumerate(lines):
        after, before = lines[i + 1:i + 2], lines[i - 1:i] if i else []
        if (_is_heading(line) and len(line) < 0.6 * usual and (line[0].isupper() or line[0].isdigit())
                and after and (after[0][0].isupper() or after[0][0].isdigit())
                and (not before or before[0][-1] in ".!?:" or before[0].isdigit())):
            out.append(f"\n# {line}\n")
        else:
            out.append(line)
    return "\n".join(out)


def _sections(text, heading=""):
    """(heading, blocks) in order. A block is a paragraph or a list of table rows.
    A heading's own words open its first block, so no text is ever dropped."""
    blocks = []
    for part in re.split(r"\n\s*\n", re.sub(r"(?m)^[ \t]*(#{1,6}[ \t]+\S.*)$", r"\n\1\n", text)):
        lines = [" ".join(line.split()) for line in part.split("\n") if line.strip()]
        if not lines:
            continue
        if len(lines) > 1 and all("|" in line for line in lines):
            blocks.append([line for line in lines if not re.fullmatch(r"[|:\- ]+", line)])
        else:
            blocks.append(" ".join(lines))
    sections = [(heading, [])]
    for i, block in enumerate(blocks):
        if isinstance(block, str):
            marked = re.match(r"#{1,6} +(.+)", block)
            title = (marked[1] if marked else block).strip("#*_ ")
            following = blocks[i + 1] if i + 1 < len(blocks) else None
            # Short lines in a row are a list, not a stack of headings.
            if title and (marked or _is_heading(block) and following is not None
                          and not (isinstance(following, str) and _is_heading(following))):
                sections.append((title[:80], [title]))
                continue
        sections[-1][1].append(block)
    return [(title, body) for title, body in sections if body]


def _cut(text):
    """Pieces no longer than a passage, cut at spaces where there are any."""
    while len(text) > PASSAGE_CHARS:
        at = text.rfind(" ", PASSAGE_CHARS // 2, PASSAGE_CHARS + 1)
        at = PASSAGE_CHARS if at < 0 else at
        yield text[:at].rstrip()
        text = text[at:].lstrip()
    if text:
        yield text


def split_passages(text, heading=""):
    """[(heading, passage)]. A passage never crosses a heading. One that continues
    a section repeats the last short sentence, or the table's column names."""
    passages = []
    for title, blocks in _sections(text, heading):
        current = ""

        def add(piece, joint, repeat):
            nonlocal current
            if current and len(current) + len(joint) + len(piece) > PASSAGE_CHARS:
                passages.append((title, current))
                fits = repeat and len(repeat) + len(joint) + len(piece) <= PASSAGE_CHARS
                current = repeat + joint + piece if fits else piece
            else:
                current = current + joint + piece if current else piece
        for block in blocks:
            if isinstance(block, list):
                for row in block:
                    for piece in _cut(row):
                        add(piece, "\n", block[0] if row is not block[0] else "")
                continue
            joint, last = "\n", ""
            for start, end in sentence_spans(block):
                for piece in _cut(block[start:end].strip()):
                    add(piece, joint, last if len(last) <= OVERLAP_CHARS else "")
                    joint, last = " ", piece
        if current:
            passages.append((title, current))
    return passages


def read_document(name, raw):
    """A Document from file bytes. Raises WorkflowError with a plain message."""
    # Names reach reports, prompts and the browser: one short printable line.
    name = "".join(c for c in Path(str(name)).name if c.isprintable())[:120] or "document"
    if len(raw) > MAX_FILE_BYTES:
        raise WorkflowError(f"The file is larger than {MAX_FILE_BYTES // 1_000_000} MB.")
    pdf = Path(name).suffix.lower() == ".pdf"
    parts = _pdf_pages(raw) if pdf else [_read_text(name, raw)]
    if sum(map(len, parts)) > MAX_LIBRARY_CHARS:
        raise WorkflowError(f"The document exceeds {MAX_LIBRARY_CHARS:,} characters. Split it first.")
    passages, heading = [], ""
    for page, text in enumerate(parts, 1):
        text = _clean(text)
        validate_input(text)
        for title, passage in split_passages(_mark_pdf_headings(text) if pdf else text, heading):
            place = f"page {page}" if pdf else f"passage {len(passages) + 1}"
            passages.append(Passage(name, f"{place}, \u201c{title}\u201d" if title else place, passage, title))
            heading = title
    if not passages:
        raise WorkflowError("The document is empty.")
    blank = sum(1 for text in parts if not text.strip())
    note = (f"{blank} of {len(parts)} pages have no readable text (blank or scanned) and were skipped"
            if blank else None)
    return Document(name, passages, sum(map(len, parts)), note)


def load_paths(paths):
    documents = []
    for path in paths:
        try:
            if Path(path).stat().st_size > MAX_FILE_BYTES:
                raise WorkflowError(f"The file is larger than {MAX_FILE_BYTES // 1_000_000} MB.")
            documents.append(read_document(Path(path).name, Path(path).read_bytes()))
        except OSError:
            raise WorkflowError(f"Could not open {path}. Check the path, or use the full one.") from None
        except WorkflowError as exc:
            raise WorkflowError(f"{Path(path).name}: {exc}") from None
    return documents


# ---- Matching words ----

COMMON = STOPWORDS | frozenset(
    "all any can did does each get got how new now off one only our out own per put see too two use "
    "used was way what when where why you your".split())
NUMBERS = {word: str(n) for n, word in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen "
    "sixteen seventeen eighteen nineteen twenty".split())}
CJK = re.compile("[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]")


def terms(text):
    """Comparable words: no accents, 1,500 as 1500, fourteen as 14, boats as boat."""
    text = unicodedata.normalize("NFKD", text.casefold())
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = unicodedata.normalize("NFC", text)
    text = re.sub(r"(?<=\d),(?=\d{3}(?!\d))", "", text)
    found = []
    for word in re.findall(r"\d+(?:\.\d+)?|\w+", text):
        word = NUMBERS.get(word, word)
        if word[0].isdigit():
            found.append(word)
        elif CJK.search(word):  # No spaces between words: use pairs of characters.
            found += [word[i:i + 2] for i in range(len(word) - 1)] or [word]
        elif len(word) > 2 and word not in COMMON:
            found.append(next((word[:-len(end)] for end in ("ing", "ed", "es", "s")
                               if word.endswith(end) and len(word) - len(end) >= 4), word))
    return found


# ---- Embeddings ----

async def embed_with(client, texts):
    """(vectors, tokens used) for texts, in order."""
    answer = await client.embeddings.create(model=EMBED_MODEL, input=texts, dimensions=EMBED_DIMENSIONS)
    return ([row.embedding for row in sorted(answer.data, key=lambda row: row.index)],
            answer.usage.total_tokens)


async def openai_embed(texts):
    from openai import AsyncOpenAI
    async with AsyncOpenAI(timeout=EMBED_TIMEOUT) as client:
        return await embed_with(client, texts)


def _unit(vector):
    size = math.sqrt(math.sumprod(vector, vector)) or 1.0
    return array("d", (v / size for v in vector))


# ---- Retrieval ----

class Library:
    """Passages of the attached documents. embed=None means exact words only."""

    def __init__(self, documents, embed=openai_embed, log=None):
        if len(documents) > MAX_DOCUMENTS:
            raise WorkflowError(f"Attach at most {MAX_DOCUMENTS} documents.")
        if sum(d.characters for d in documents) > MAX_LIBRARY_CHARS:
            raise WorkflowError(f"The documents exceed {MAX_LIBRARY_CHARS:,} characters together.")
        self.names = [d.name for d in documents]
        self.notes = [f"{d.name}: {d.note}" for d in documents if d.note]
        self.embed, self.log = embed, log
        self.failure = None      # why embeddings stopped, in plain words
        self.searched = False
        self.tokens = 0          # embedding tokens used through this object
        self.passages = []
        for document in documents:
            for p in document.passages:
                # A copy, so ids never leak between libraries; the vector is reused.
                self.passages.append(Passage(p.document, p.locator, p.text, p.heading,
                                             f"P{len(self.passages) + 1}", p.vector,
                                             Counter(terms(f"{p.heading} {p.text}"))))
        self._sources = [p for d in documents for p in d.passages]
        self._length = (sum(sum(p.counts.values()) for p in self.passages) / len(self.passages)
                        if self.passages else 0) or 1
        self._spread = Counter(w for p in self.passages for w in p.counts)

    @property
    def cost_usd(self):
        return self.tokens * EMBED_PRICE / 1_000_000

    @property
    def method(self):
        if not self.searched:
            return "not searched"
        return "meaning and exact words" if self.embed is not None else "exact words only"

    @property
    def warning(self):
        """What made document search weaker than usual in this run, or None."""
        lost = [f"Searching by meaning failed because {self.failure}, so only exact words were matched"
                ] if self.failure else []
        return ". ".join([*lost, *self.notes]) + "." if lost or self.notes else None

    async def _vectors(self, texts):
        """A unit vector for each text, or None where embeddings are off or failed.
        One failure turns them off for this run; vectors that arrived are kept."""
        found = [None] * len(texts)
        slots = asyncio.Semaphore(EMBED_AT_ONCE)

        async def batch(start):
            async with slots:
                part = texts[start:start + EMBED_BATCH]
                if self.embed is None:
                    return
                try:
                    vectors, tokens = await self.embed(part)
                    self.tokens += tokens
                    if len(vectors) != len(part):
                        raise ValueError("wrong number of vectors")
                    found[start:start + EMBED_BATCH] = [_unit(v) for v in vectors]
                except Exception as exc:  # Type only: messages may contain document text.
                    kind = type(exc).__name__
                    self.embed, self.failure = None, plain_reason(f"it stopped with an error ({kind})")
                    if self.log:
                        self.log(f"Document search: {kind}; using exact words only")
        await asyncio.gather(*(batch(n) for n in range(0, len(texts), EMBED_BATCH)))
        return found

    async def prepare(self):
        """Embed passages that have no vector yet, with their file name and heading."""
        missing = [i for i, p in enumerate(self.passages) if p.vector is None]
        vectors = await self._vectors([
            f"{Path(p.document).stem}. {p.heading}\n{p.text}" for p in (self.passages[i] for i in missing)])
        for i, vector in zip(missing, vectors):
            self.passages[i].vector = self._sources[i].vector = vector

    def _rarity(self, word):
        return math.log(1 + (len(self.passages) - self._spread[word] + 0.5) / (self._spread[word] + 0.5))

    def _rank(self, query, vector, limit):
        wanted = {w: self._rarity(w) for w in terms(query)}
        total = sum(wanted.values())
        by_word, by_meaning = [], []
        for i, p in enumerate(self.passages):
            shared = {w: rarity for w, rarity in wanted.items() if w in p.counts}
            if shared and sum(shared.values()) >= MIN_SHARED * total:
                scale = 1.5 * (0.25 + 0.75 * sum(p.counts.values()) / self._length)
                by_word.append((sum(r * p.counts[w] * 2.5 / (p.counts[w] + scale)
                                    for w, r in shared.items()), i))
            if vector is not None and p.vector is not None:
                score = math.sumprod(vector, p.vector)
                if score >= MIN_SIMILARITY:
                    by_meaning.append((score, i))
        fused = Counter()
        for ranking in (by_word, by_meaning):
            for place, (_, i) in enumerate(sorted(ranking, key=lambda r: (-r[0], r[1])), 1):
                fused[i] += 1 / (FUSION + place)
        best = {}  # The same text in two files takes one place.
        for i in sorted(fused, key=lambda i: (-fused[i], i)):
            best.setdefault(self.passages[i].text, self.passages[i])
            if len(best) == limit:
                break
        return list(best.values())

    async def search(self, queries, limit=PER_CLAIM):
        """The best passages for each query, best first; [] when nothing is close."""
        if not queries or not self.passages:
            return [[] for _ in queries]
        self.searched = True
        await self.prepare()
        vectors = await self._vectors(list(queries))
        # In a thread: a long document would otherwise pause every other call.
        return await asyncio.to_thread(
            lambda: [self._rank(q, v, limit) for q, v in zip(queries, vectors)])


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
