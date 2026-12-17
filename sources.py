"""Per-script reference metadata. A reference alone does not prove a search ran."""
from dataclasses import dataclass, field
from collections import Counter
import re
from urllib.parse import urlsplit, unquote

from validation import WorkflowError, source_key, checked_url, pdf_page


_CITATION_ONLY = re.compile(
    r"(?:\[(?:\d+|source|citation)\]|【\d+(?:[†:]\s*source)?】"
    r"|cite(?:turn\d+(?:search|view)\d+)+)", re.I)
_GENERIC_LINK_LABEL = re.compile(r"(?:source|citation|record|reference|[0-9]+)", re.I)
_HOST_LINK_LABEL = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+"
                              r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?", re.ASCII | re.I)


def references(result, spans=None, stats=None):
    if stats is None:
        stats = Counter()
    items = [item for response in result.raw_responses for item in response.output]
    stats["response_batches"] = len(result.raw_responses)
    stats["response_items"] = len(items)
    final_message = next((item for item in reversed(items) if item.type == "message"), None)
    for item in items:
        if item.type == "web_search_call" and item.status == "completed":
            action = item.action
            stats["completed_web_items"] += 1
            if action.type == "search":
                sources = getattr(action, "sources", None)
                stats["search_source_rows"] += len(sources or ())
                stats["searches_without_source_rows"] += not sources
                for source in sources or ():
                    yield "search", source.url
            elif action.type in ("open_page", "find_in_page") and getattr(action, "url", None):
                yield action.type, action.url
        elif item.type == "message" and getattr(item, "status", "completed") == "completed":
            stats["completed_messages"] += 1
            parts = [(part, getattr(part, "text", None)) for part in getattr(item, "content", ())]
            # The SDK joins the final message's text parts without adding separators.
            # Bind offsets only when that exact joined text is the search output.
            bind = (spans is not None and item is final_message
                    and "".join(text for _, text in parts if isinstance(text, str))
                    == getattr(result, "final_output", None))
            offset = 0
            for part, text in parts:
                stats["message_text_parts"] += isinstance(text, str)
                for annotation in getattr(part, "annotations", None) or ():
                    if annotation.type == "url_citation":
                        stats["url_annotations"] += 1
                        start = getattr(annotation, "start_index", None)
                        end = getattr(annotation, "end_index", None)
                        if (bind and isinstance(text, str) and type(start) is int and type(end) is int
                                and 0 <= start < end <= len(text) and offset + end <= 4000):
                            spans.setdefault(annotation.url, set()).add((offset + start, offset + end))
                            stats["bound_annotation_offsets"] += 1
                        elif item is not final_message:
                            stats["nonfinal_annotations"] += 1
                        elif not bind:
                            stats["final_text_mismatches"] += 1
                        else:
                            stats["annotation_offset_rejections"] += 1
                            if isinstance(text, str) and type(start) is int and type(end) is int:
                                stats["zero_width_annotations"] += 0 <= start == end <= len(text)
                                stats["possible_message_relative_offsets"] += (
                                    start < end and 0 <= start - offset < end - offset <= len(text))
                        yield "annotation", annotation.url
                if isinstance(text, str):
                    offset += len(text)


def diagnostic_url(value):
    """Do not include credentials, query values, fragments or opaque paths."""
    if re.fullmatch(r"S[0-9]{1,6}", value):
        return value
    try:
        parts = urlsplit(checked_url(value))
    except WorkflowError:
        return "[unsafe reference]"
    def safe(part):
        if (not re.fullmatch(r"[a-zA-Z0-9._~-]{1,48}", part)
                or re.search(r"(?i)(password|token|credential|secret|signature|^sk-|[a-z0-9]{24,})", part)):
            return "[redacted]"
        return part
    path = "/".join(safe(unquote(part)) if part else "" for part in parts.path.split("/"))
    query = "&".join(safe(p.split("=", 1)[0]) + "=[redacted]" for p in parts.query.split("&") if p)
    page = pdf_page(value)
    return parts._replace(path=path, query=query, fragment=f"page={page}" if page else "").geturl()


@dataclass(frozen=True)
class Passage:
    """An exact span of model-generated search notes, never retrieved page text."""
    passage_id: str
    source_id: str
    attempt: int
    claim: str
    stage: str
    start: int
    end: int
    text: str
    url: str
    kind: str
    context: str = ""


@dataclass(frozen=True)
class Observation:
    stage: str
    attempt: int
    claims: tuple[str, ...]
    kind: str
    original_url: str


@dataclass
class Registry:
    passages: dict[str, Passage] = field(default_factory=dict)
    urls: dict[str, str] = field(default_factory=dict)
    ids: dict[str, str] = field(default_factory=dict)
    seen: dict[str, list[Observation]] = field(default_factory=dict)
    uses: list[tuple[str, str, int, bool]] = field(default_factory=list)
    # Page comes from the proposed URL, never from model-written locator prose.
    admissions: list[tuple[tuple[str, str, int, bool], str, str | None]] = field(default_factory=list)

    annotation_spans: dict[int, dict[str, set[tuple[int, int]]]] = field(default_factory=dict)

    def observe(self, response, attempt, number):
        spans = self.annotation_spans.setdefault(number, {})
        stats = getattr(attempt, "handoff", None)
        if stats is None:
            stats = Counter()
        for kind, url in references(response, spans, stats):
            try:
                key = source_key(url)
            except WorkflowError:
                stats["unsafe_source_urls"] += 1
                continue
            sid = self.ids.setdefault(key, f"S{len(self.ids)+1}")
            link = url.split("#", 1)[0] if pdf_page(url) else url
            self.urls.setdefault(sid, link)
            obs = Observation(attempt.stage, number, attempt.ids, kind, url)
            records = self.seen.setdefault(sid, [])
            if obs not in records:
                records.append(obs)

    def available(self, claim, *, exclude_attempts=()):
        return {sid: self.urls[sid] for sid, rows in self.seen.items()
                if any(claim in r.claims and r.attempt not in exclude_attempts for r in rows)}

    def catalog_for_attempt(self, claim, number, notes, *, bind=False, stats=None):
        if stats is None:
            stats = Counter()
        # A search candidate list is not a list of citations. Keep exact
        # annotation URLs (including PDF pages) or literal observed links.
        annotations, observed = {}, {}
        for sid, rows in self.seen.items():
            for row in rows:
                if claim in row.claims and row.attempt == number:
                    target = annotations if row.kind == "annotation" else observed
                    target[row.original_url] = sid
        candidates = observed | annotations
        stats["registered_search_urls"] = len(observed)
        stats["registered_annotation_urls"] = len(annotations)
        stats["note_characters"] = len(notes)
        stats["note_lines"] = len(notes.splitlines())
        stats["inconclusive_notes"] = int(notes.strip().upper() == "INCONCLUSIVE")
        links = []
        for match in re.finditer(r'https?://[^\s<>"\[\])]+', notes):
            raw = match.group()
            url = raw if raw in candidates else raw.rstrip(".,;:!?")
            links.append((match.start(), match.end(), url))
        stats["literal_urls"] = len(links)
        stats["unobserved_literal_urls"] = sum(url not in candidates for _, _, url in links)

        spans = [(start, end, url)
                 for url, intervals in self.annotation_spans.get(number, {}).items()
                 for start, end in intervals if end <= len(notes)]
        blocked = set()
        annotated_sentences = []
        eligible = dict.fromkeys(url for url in annotations
                                 if url not in self.annotation_spans.get(number, {}))
        placeholders = []
        for start, end, url in spans:
            overlapping = [(a, b, link) for a, b, link in links if a < end and start < b]
            others = [(a, b, link) for a, b, link in spans
                      if a < end and start < b and (a, b, link) != (start, end, url)]
            # A Markdown annotation may wrap one exact matching URL.
            # Partial overlaps, competing annotations and different targets
            # cannot establish which source supports the nearby text.
            if others or (overlapping and not (
                    len(overlapping) == 1 and overlapping[0][2] == url
                    and start <= overlapping[0][0] and overlapping[0][1] <= end)):
                blocked.update(overlapping)
                stats["ambiguous_annotation_spans"] += 1
                continue
            if url in annotations:
                eligible[url] = None
                span = notes[start:end]
                token = span.strip()
                if token.startswith("cite") and not _CITATION_ONLY.fullmatch(token):
                    stats["unrecognized_native_markers"] += 1
                if not overlapping and _CITATION_ONLY.fullmatch(token):
                    # Replace only the marker, retaining any surrounding
                    # whitespace, especially line breaks at span boundaries.
                    offset = start + span.index(token)
                    placeholders.append((offset, offset + len(token), url))
                    stats["annotation_markers"] += 1
                elif not overlapping and token and "\n" not in token:
                    offset = start + span.index(token)
                    stop = offset + len(token)
                    left = notes.rfind("\n", 0, offset) + 1
                    right = notes.find("\n", stop)
                    if (not notes[left:offset].strip()
                            and not notes[stop:right if right >= 0 else len(notes)].strip()):
                        annotated_sentences.append((offset, stop, url))
                        stats["whole_line_annotations"] += 1
                    else:
                        stats["partial_line_annotations"] += 1
                elif overlapping:
                    stats["annotations_wrapping_urls"] += 1
                else:
                    stats["empty_or_multiline_annotations"] += 1
        for link in links:
            if link not in blocked and link[2] in candidates:
                eligible[link[2]] = None
        # Only unambiguous occurrences contribute document page locators.
        pages, catalog = {}, {}
        for url in eligible:
            sid = candidates[url]
            pages.setdefault(sid, set()).add(pdf_page(url))
            catalog.setdefault(sid, url)
        catalog = {sid: url for sid, url in catalog.items()
                   if len(pages[sid]) == 1}
        catalog = dict(list(catalog.items())[:24])
        stats["catalog_url_candidates"] = len(catalog)

        if bind:
            # Bind from original offsets, before any marker rewriting. Never
            # parse model-authored S/P tokens as citations.
            anchors = [link for link in links if link not in blocked] + placeholders
            def register(url, offset, text, kind, *, cited_paragraph=False, context=""):
                sid = candidates.get(url)
                if (sid not in catalog or not 8 <= len(text) <= 900 or len(text.split()) < 3
                        or re.search(r"\[[SP]\d+\]", text)
                        or (not cited_paragraph and re.search(r"https?://", text))):
                    stats["passage_text_or_source_rejections"] += 1
                    return
                pid = f"P{number}_{offset}"
                stage = next(r.stage for r in self.seen[sid]
                             if claim in r.claims and r.attempt == number)
                self.passages.setdefault(pid, Passage(pid, sid, number, claim, stage,
                                                       offset, offset + len(text), text, url, kind, context))

            for start, end, url in annotated_sentences:
                register(url, start, notes[start:end], "annotation")
            for start, end, url in sorted(anchors):
                left = notes.rfind("\n", 0, start) + 1
                right = notes.find("\n", end)
                if right == -1:
                    right = len(notes)
                prefix, suffix = notes[left:start], notes[end:right]
                context = ""
                line_anchors = [(a, b, target) for a, b, target in anchors if left <= a < right]
                if (len(line_anchors) > 1 and start == min(a for a, _, _ in line_anchors)
                        and len(notes[left:right]) <= 1800
                        and not any(left <= a < right for a, _, _ in blocked)
                        and len(notes[left:right].splitlines()) == 1
                        and len(re.findall(r"https?://", notes[left:right], re.I)) == len(line_anchors)
                        and all(candidates.get(target) in catalog and any(
                            target == u and left <= x <= a and b <= y <= right
                            for x, y, u in spans) for a, b, target in line_anchors)):
                    context = notes[left:right]
                    suffix = notes[end:end+2] if notes[end:end+2] == "))" else notes[end:end+1]
                trailing = ""
                match = re.fullmatch(r"\)\)?\s+((?:This means|Therefore|Consequently)\b.+)", suffix)
                if match:
                    trailing = match[1]
                if not trailing and not re.fullmatch(r"[\s).]*", suffix):
                    stats["citations_with_trailing_text"] += 1
                    continue
                label = re.search(r"\s*\(?\s*\[([^\[\]]{1,100})\]\(\s*$", prefix)
                if context and (not label or not prefix[:label.start()].rstrip().endswith((".", "!", "?"))
                                or not any(target == url and left + label.start() <= a <= start
                                           and end <= b <= end + 2 for a, b, target in spans)):
                    stats["ambiguous_citation_lines"] += 1
                    continue
                if label:
                    # The clickable text can carry a condition or a negation.
                    # A native citation may also display only its source hostname.
                    display = label[1].strip()
                    if not _GENERIC_LINK_LABEL.fullmatch(display):
                        host = (urlsplit(url).hostname or "").removeprefix("www.") if url in candidates else ""
                        display_host = display.lower().removeprefix("www.")
                        if not (_HOST_LINK_LABEL.fullmatch(display)
                                and (host == display_host or host.endswith("." + display_host))):
                            stats["non_generic_link_labels"] += 1
                            continue
                        # The annotation can cover the URL, its Markdown wrapper
                        # or an outer parenthesis. Its exact URL must still match.
                        if (not suffix.startswith(")") or not any(
                                target == url and left + label.start() <= a <= start
                                and end <= b <= right for a, b, target in spans)):
                            stats["hostname_labels_without_url_annotation"] += 1
                            continue
                        if not prefix[:label.start()].rstrip().endswith((".", "?", "!")):
                            stats["hostname_labels_without_sentence_end"] += 1
                            continue
                        stats["matched_hostname_labels"] += 1
                    prefix = prefix[:label.start()]
                if trailing:
                    if (not label or not prefix.rstrip().endswith((".", "?", "!"))
                            or len(notes[left:right].splitlines()) != 1
                            or len(re.findall(r"https?://", notes[left:right], re.I)) != 1
                            or not any(target == url and left + label.start() <= a <= start
                                       and end <= b <= end + 2 for a, b, target in spans)):
                        stats["citations_with_trailing_text"] += 1
                        continue
                prefix = re.sub(r"\s*\(\s*$", "", prefix)
                text = notes[left:right].strip() if trailing else prefix.strip()
                if ((not context and sum(left <= a < right for a, _, _ in anchors) != 1)
                        or any(left <= a < right for a, _, _ in blocked)
                        or any(a < start and b > left and target != url
                               for a, b, target in spans)):
                    stats["ambiguous_citation_lines"] += 1
                    continue
                offset = left + len(prefix) - len(prefix.lstrip())
                kind = "annotation" if any(a <= start and b >= end and u == url
                                           for a, b, u in spans) else "literal"
                register(url, offset, text, kind, cited_paragraph=bool(trailing), context=context)

        # Apply edits from right to left so offsets still refer to original notes.
        edits = []
        for start, end, url in links:
            sid = None if (start, end, url) in blocked else candidates.get(url)
            edits.append((start, end, f"[{sid}]" if sid in catalog else "[uncatalogued link]"))
        for start, end, url in placeholders:
            sid = annotations.get(url)
            if sid in catalog:
                edits.append((start, end, f" [{sid}]"))
        for start, end, replacement in sorted(edits, reverse=True):
            notes = notes[:start] + replacement + notes[end:]
        return catalog, notes

    def admit(self, items, claim, number, attempt, *, exclude_attempts=()):
        available = self.available(claim, exclude_attempts=exclude_attempts)
        accepted, independent = [], []
        for item in items:
            raw = item.source.url
            try:
                by_id = re.fullmatch(r"S[1-9]\d*", raw)
                sid = raw if by_id else self.ids.get(source_key(raw))
                if sid not in available:
                    raise WorkflowError("Unobserved reference")
                if by_id and not any(r.attempt < number and claim in r.claims
                                     and r.attempt not in exclude_attempts for r in self.seen[sid]):
                    raise WorkflowError("ID was not in the supplied catalog")
            except WorkflowError as exc:
                safe = diagnostic_url(raw)
                host = urlsplit(safe).hostname if safe.startswith("http") else None
                ranked = sorted(available.items(), key=lambda pair: urlsplit(pair[1]).hostname != host)
                alternatives = ", ".join(f"{k} {diagnostic_url(v)}"
                                         for k, v in ranked[:3])
                attempt.diagnostics.append(f"{claim} · {exc} · {safe} · "
                                           f"Observed alternatives — {alternatives or 'none'}")
                continue
            item.source.url = self.urls[sid]
            page = pdf_page(raw)
            if page:
                item.passage_or_locator += f" (PDF page {page})"
            direct = any(r.attempt == number and claim in r.claims for r in self.seen[sid])
            use = (claim, sid, number, direct)
            self.uses.append(use)
            self.admissions.append((use, item.model_dump_json(), page))
            accepted.append(item)
            if direct:
                independent.append(item)
        return accepted, independent
