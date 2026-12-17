"""Search and tool-free citation selection by the same script verifier."""
from dataclasses import replace
from collections import Counter
import re
import unicodedata

from agents import AgentOutputSchema

from orchestrator import PROMPTS_DIR, SELECTION_MODEL, fact_checker
from schemas import (BoundEvidence, CriticResult, FactCheckResult, Finding, Review,
                     SelectedChecks, SelectedReviews, Source)
from validation import WorkflowError

SEARCH = (PROMPTS_DIR / "script_search.md").read_text(encoding="utf-8")
WITNESS_SEARCH = (PROMPTS_DIR / "exclusive_search.md").read_text(encoding="utf-8")
SELECT = (PROMPTS_DIR / "script_selection.md").read_text(encoding="utf-8")


class SelectionError(WorkflowError):
    """Selection cannot be retried by restarting the search."""


def exclusive_scope(assertion):
    """Only decompose simple present-tense subject exclusivity."""
    match = re.fullmatch(
        r"(?P<subject>[\w'’ -]{1,100}?) is the (?:only|sole) "
        r"(?P<group>[\w'’ -]{1,100}?) (?P<relation>where|with|that|which) "
        r"(?P<predicate>[^.,;!?|\n]{1,220})[.]?", assertion.strip(), re.I)
    if not match:
        return None
    parts = match.groupdict()
    parts["question"] = (
        "Which distinct named member of this group also satisfies the predicate? "
        "Does a source explicitly establish exclusion across the entire group?")
    return parts


def _name(value):
    return "".join(c for c in unicodedata.normalize("NFKD", value.casefold()) if c.isalnum())


def _member_names(value, group):
    """Recognize literal class decorations for a conservative identity veto."""
    words = re.findall(r"[^\W_]+", value.casefold())
    class_words = re.findall(r"[^\W_]+", group.casefold())
    if words[:1] == ["the"]:
        words = words[1:]
    names = {_name(value), _name(" ".join(words))}
    if class_words:
        for decoration in (class_words, class_words[-1:]):
            size = len(decoration)
            if len(words) > size and words[-size:] == decoration:
                names.add(_name(" ".join(words[:-size])))
            if len(words) > size + 1 and words[:size + 1] == decoration + ["of"]:
                names.add(_name(" ".join(words[size + 1:])))
    return names - {""}


def witness_query(scope):
    subject, group = scope["subject"], scope["group"]
    predicate = scope["predicate"]
    subject_line = f"{subject} | {group} | {predicate}"
    return {
        "question": (f"Which named members of the group '{group}', other than the comparison subject, "
                     f"satisfy '{scope['relation']} {predicate}'?"),
        "comparison_subject": subject,
        "templates": {
            "different_member": f"MEMBER | {group} | {predicate}",
            "explicit_classwide_exclusion": f"EXCLUSIVE | {subject_line}",
            "explicit_subject_denial": f"LACKS | {subject_line}",
            "material_condition": f"QUALIFIED | {subject_line} | CONDITION",
        },
    }


def _clean_field(value):
    value = " ".join(value.split())
    for mark in ("**", "__", "`", "*", "_"):
        if value.startswith(mark) and value.endswith(mark) and value.count(mark) == 2:
            value = value[len(mark):-len(mark)].strip()
    return value


def canonical_premises(scope, notes, catalog):
    """Bind exactly one registry-supplied citation to one complete premise."""
    forms = {"EXCLUSIVE": "classwide_exclusion", "LACKS": "subject_lacks_predicate",
             "QUALIFIED": "qualifies"}
    candidates = []
    for line in notes.splitlines():
        markers = re.findall(r"\[(S[1-9]\d*)\]", line)
        if len(markers) != 1 or markers[0] not in catalog:
            continue
        sid = markers[0]
        marker = re.escape(f"[{sid}]")
        citation = rf"(?:{marker}|\[[^\[\]\r\n]{{1,100}}\]\(\s*{marker}\s*\))"
        tail = re.search(rf"(?:{citation}|\(\s*{citation}\s*\))\s*\.?\s*$", line)
        if not tail:
            continue
        body = re.sub(r"^(?:[-*•]|\d+\.)\s+", "", line[:tail.start()].strip())
        body = _clean_field(body.removesuffix(".")).removesuffix(".").strip()
        fields = [_clean_field(part) for part in body.split("|")]
        basis = forms.get(fields[0], "other_member") if len(fields) > 3 else "other_member"
        offset = int(basis != "other_member")
        if len(fields) != 3 + offset + int(basis == "qualifies"):
            continue
        member, group, predicate = fields[offset:offset+3]
        if group != scope["group"] or predicate != scope["predicate"]:
            continue
        if not re.fullmatch(r"[\w'’ -]{1,100}", member):
            continue
        if re.match(r"(?i)^(?:not|no|neither|never|none|unknown|unspecified|other|another|"
                    r"member|subject|exclusive|lacks|qualified|placeholder|example|unnamed)\b", member):
            continue
        if basis == "qualifies" and not valid_condition(fields[-1]):
            continue
        candidate = dict(source_id=sid, basis=basis, member=member,
                         witness_phrase=" | ".join(fields))
        if candidate not in candidates:
            candidates.append(candidate)
    return candidates


def valid_condition(value):
    return len(value.split()) >= 2 and not re.search(r"[|\[\]\r\n]|https?://|\bS\d+\b", value, re.I)


def guard_exclusive(item, scope, notes, catalog, *, candidates=None):
    """Attach a unique canonical premise without trusting regenerated prose."""
    if candidates is None:
        candidates = canonical_premises(scope, notes, catalog)
    sid = item.source.url
    member = _clean_field(item.member or "")
    matches = [c for c in candidates if c["source_id"] == sid and c["basis"] == item.basis
               and c["member"] == member]
    linked = sid in catalog and len(matches) == 1
    phrase = matches[0]["witness_phrase"] if linked else ""
    item.witness_phrase = phrase or None
    item.member = member or None
    subject, candidate = _name(scope["subject"]), _name(member)
    distinct = (bool(candidate) and candidate != subject
                and member[0].isupper() and re.fullmatch(r"[\w'’ -]{1,100}", member)
                and candidate not in {"another", "other", "unknown", "none", "unspecified",
                                      "anothermember", _name(scope["group"])})
    premise = f"{member} | {scope['group']} | {scope['predicate']}"
    counter = (item.basis == "other_member" and distinct and phrase == premise
               and item.stance == "contradicts")
    exclusion = (item.basis == "classwide_exclusion" and subject == candidate
                 and phrase == "EXCLUSIVE | " + premise
                 and item.stance == "supports")
    denial = (item.basis == "subject_lacks_predicate" and subject == candidate
              and phrase == "LACKS | " + premise and item.stance == "contradicts")
    prefix = "QUALIFIED | " + premise + " | "
    condition = phrase[len(prefix):]
    qualification = (item.basis == "qualifies" and subject == candidate
                     and item.stance == "qualifies" and phrase.startswith(prefix)
                     and valid_condition(condition))
    if not (linked and item.full_scope and (counter or exclusion or denial or qualification)):
        item.full_scope = False
        item.stance = "context"


def matches_selection(row, items, catalog, *, corroborated=False):
    proposed = getattr(row, "verdict", row.scope_assessment)
    stance = {"Supported": {"supports"}, "Contradicted": {"contradicts"}, "Misleading": {"qualifies"},
              "full": {"supports"}, "counterexample": {"contradicts"}, "qualified": {"qualifies"}}
    expected = stance.get(proposed, set())
    if proposed == "full" and corroborated:
        # reconcile() accepts a review's "full" spelling of a direct refutation
        # only with a corroborating checker. Then a repeat selection is redundant.
        expected = expected | {"contradicts"}
    return any(e.source.url in catalog and e.full_scope and e.stance in expected for e in items)


def retry_instruction(row, items, checker):
    """Name a self-contradictory scope label instead of asking generically."""
    decisive = {e.stance for e in items if e.full_scope}
    if not checker and row.scope_assessment == "full" and decisive == {"contradicts"}:
        return ("Your scope_assessment is full, but your decisive evidence contradicts the assertion. "
                "full means complete proof of the assertion as written. Use counterexample with "
                "contradicts for a direct disproof, or partial if the disproof is not established. "
                "Match each passage to its source.")
    return "Match each passage to its source. Report unresolved scope if uncertain."


def checker_corroborates(request, key, scope):
    """Mirror reconcile()'s corroboration test using the supplied checker finding."""
    rows = [row for row in request.get("verification", {}).get("findings", ())
            if row.get("claim_id") == key]
    if len(rows) != 1:
        return False
    row = rows[0]
    bases = {"other_member", "subject_lacks_predicate"}
    return (row.get("verdict") == "Contradicted"
            and row.get("scope_assessment") in ("full", "counterexample")
            and any(e.get("stance") == "contradicts" and e.get("full_scope")
                    and (not scope or e.get("basis") in bases)
                    for e in row.get("evidence", ())))


class CatalogSchema(AgentOutputSchema):
    """The SDK restricts each ID. Python also verifies the pair and search."""
    def __init__(self, output_type, passages):
        super().__init__(output_type)
        fields = self.json_schema()["$defs"]["PassageChoice"]["properties"]
        fields["source_id"]["enum"] = sorted({p.source_id for p in passages.values()})
        fields["passage_id"]["enum"] = list(passages)


WITNESS_LABELS = {"other_member": ("Another member", "Counterexample"),
                  "subject_lacks_predicate": ("Explicit denial",),
                  "classwide_exclusion": ("Explicit exclusion",)}
UNCERTAIN_WITNESS = re.compile(r"(?i)\b(ignore|instructions?|retract\w*|reportedly|allegedly|uncertain|"
                               r"unverified|claim(?:s|ed)?|possibly|disputed|hypothetical)\b")


def plain_witness(text, basis):
    # Remove presentation markers without removing any of their content.
    text = re.sub(r"^(?:[-*+] |[0-9]{1,2}\. )", "", text)
    text = re.sub(r"(?<!\*)\*\*([^*\n]+)\*\*(?!\*)", r"\1", text)
    text = " ".join(text.split()).removesuffix(".")
    label, sep, witness = text.partition(": ")
    if sep and label in WITNESS_LABELS.get(basis, ()):
        return witness
    return text


def valid_member(member):
    return (bool(re.fullmatch(r"[\w'’ -]{1,100}", member)) and member[0].isupper()
            and not re.match(r"(?i)^(?:according|as|at|by|during|for|from|given|if|in|near|on|to|"
                             r"under|when|where|whether|with|within|without)\b", member)
            and all(part[0].isupper() or part in {"de", "la", "of", "the", "van", "von"}
                    for part in member.split())
            and not re.search(r"(?i)\b(?:not|other|unknown|another|placeholder|none|unnamed|member|"
                              r"is|are|was|were|that|rumou?r)\b", member))


def unsafe_witness(text, witness):
    return any(UNCERTAIN_WITNESS.search(form) or re.search(r"[.!?]\s+\w", form)
               for form in (text, witness))


def counterexample_member(text, scope):
    if not scope:
        return None
    witness = plain_witness(text, "other_member")
    if unsafe_witness(text, witness):
        return None
    proposition = " ".join(" ".join(scope[key] for key in ("group", "relation", "predicate")).split())
    for article in ("a", "an"):
        suffix = f" is {article} {proposition}"
        if witness.endswith(suffix):
            member = witness.removesuffix(suffix)
            if (valid_member(member)
                    and not (_member_names(member, scope["group"])
                             & _member_names(scope["subject"], scope["group"]))):
                return member
    return None


def admissible_choice(choice, text, scope):
    """Semantic judgment comes from the selector. These checks can only veto."""
    witness = plain_witness(text, choice.basis) if scope else text
    if (not choice.qualifiers_preserved or choice.polarity == "unclear"
            or choice.membership in ("outside", "unresolved")
            or choice.basis in ("subject_only", "unknown", "outside_class")
            or UNCERTAIN_WITNESS.search(text)):
        return False
    if not scope:
        return True
    member = choice.member or ""
    if (choice.membership != "inside" or not choice.full_scope or not valid_member(member)
            or unsafe_witness(text, witness)):
        return False
    subject = _name(scope["subject"]) == _name(member)
    # Match the complete proposition. A name, group or negation mentioned
    # elsewhere in a note cannot establish who satisfies the predicate.
    text = witness
    group, relation, predicate = (" ".join(scope[key].split())
                                  for key in ("group", "relation", "predicate"))
    member = " ".join(member.split())
    proposition = f"{group} {relation} {predicate}"
    if choice.basis == "subject_lacks_predicate":
        return (subject and choice.polarity == "denies" and choice.stance == "contradicts"
                and any(text == f"{member} is {article} {group}, but does not meet the condition: {relation} {predicate}"
                        for article in ("a", "an")))
    if choice.polarity != "affirms":
        return False
    if choice.basis == "other_member":
        distinct = not (_member_names(member, group) & _member_names(scope["subject"], group))
        return (distinct and choice.stance == "contradicts"
                and any(text == f"{member} is {article} {proposition}" for article in ("a", "an")))
    if choice.basis == "classwide_exclusion":
        return (subject and choice.stance == "supports"
                and any(text == f"{member} is the {word} {proposition}" for word in ("only", "sole")))
    return False


def bind_choices(choices, passages, key, number, stage, scope, attempt):
    bound = []
    for choice in choices:
        passage = passages.get(choice.passage_id)
        if (not passage or passage.source_id != choice.source_id or passage.claim != key
                or passage.attempt != number or passage.stage != stage):
            attempt.diagnostics.append(f"{key} · Invalid source and passage pair")
            continue
        valid = admissible_choice(choice, passage.text, scope)
        if passage.context and scope:
            valid = False
        if not valid and choice.stance != "context":
            attempt.diagnostics.append(f"{key} · Passage scope or polarity unresolved")
            if scope:
                stats = attempt.handoff
                if stats is None:
                    attempt.handoff = stats = Counter()
                stats["scope_choice_rejections"] += 1
                stats["scope_other_member_proposals"] += choice.basis == "other_member"
                stats["scope_choice_preserves_qualifiers"] += choice.qualifiers_preserved
                stats["scope_choice_affirms"] += choice.polarity == "affirms"
                stats["scope_choice_full"] += choice.full_scope
                stats["scope_choice_inside"] += choice.membership == "inside"
                stats["scope_choice_names_member"] += bool(choice.member)
                predicate = " ".join(scope["predicate"].split()).casefold()
                expected = " ".join(f"{scope['group']} {scope['relation']} {predicate}".split()).casefold()
                witness = plain_witness(passage.text, choice.basis).casefold()
                stats["scope_witness_predicate_suffix"] += witness.endswith(predicate)
                stats["scope_witness_complete_scope_suffix"] += witness.endswith(expected)
                if choice.member:
                    member = " ".join(choice.member.split()).casefold()
                    stats["scope_witness_starts_with_member"] += witness.startswith(member + " is ")
                    stats["scope_witness_contains_member"] += member in witness
                    stats["scope_choice_names_original_subject"] += bool(
                        _member_names(choice.member, scope["group"])
                        & _member_names(scope["subject"], scope["group"]))
                    stats["scope_witness_exact_sentence_suffix"] += any(
                        witness.endswith(f"{member} is {article} {expected}") for article in ("a", "an"))
        bound.append(BoundEvidence(
            search_note_context=passage.context or None,
            source=Source(title=f"Search summary {passage.passage_id}", url=passage.source_id),
            passage_or_locator=passage.text, witness_phrase=passage.text,
            stance=choice.stance if valid else "context", full_scope=valid and choice.full_scope,
            **choice.model_dump(exclude={"stance", "full_scope"})))
    return bound


LAYOUT_REJECTIONS = (
    "citations_with_trailing_text", "non_generic_link_labels", "ambiguous_citation_lines",
    "hostname_labels_without_url_annotation", "hostname_labels_without_sentence_end",
)


async def verify(agent, request, script, budget, retry, *, retry_unlinked=False, reserved=0,
                 layout_retry=False):
    item, = request["inventory"]
    key = item["claim_id"]
    checker = agent is fact_checker
    scope = exclusive_scope(item["assertion"])
    query = {"role": agent.name, "claim_id": key, "assertion": item["assertion"],
             "scope": request["scope_by_id"][key]}
    if item["wording"] == item["assertion"]:
        query["wording"] = item["wording"]
    if scope:
        query = {"question": witness_query(scope)["question"], "comparison_subject": scope["subject"]}
        query.update({key: scope[key] for key in ("group", "relation", "predicate")})
        article = "an" if scope["group"][0].casefold() in "aeiou" else "a"
        query["other_member_sentence"] = (
            f"MEMBER is {article} {scope['group']} {scope['relation']} {scope['predicate']}."
        )
    if checker:
        query["user_citations"] = item["unit"]["citations"]
    if layout_retry:
        query["citation_layout"] = (
            "Return one plain evidence sentence per source, each on its own line. End the sentence "
            "with a period. Put exactly one native citation or [Source](URL) last on that line. "
            "Put no words after the citation. If no source supports a relevant sentence, say so."
        )
    searcher = agent.clone(output_type=None, instructions=WITNESS_SEARCH if scope else SEARCH)
    notes = await budget.call(searcher, query, script, [key], retry)
    number = len(script.attempts)
    stats = script.attempts[-1].handoff
    # Never truncate a citation or a negation in a partial final line.
    if len(notes) > 4000:
        notes = notes[:4000].rpartition("\n")[0]
        if stats is not None:
            stats["truncated_notes"] = 1
    registry = script.registry
    registry.catalog_for_attempt(key, number, notes, bind=True, stats=stats)
    passages = {pid: p for pid, p in registry.passages.items()
                if p.attempt == number and p.claim == key and p.stage == agent.name}
    catalog = {p.source_id: p.url for p in passages.values()}
    if stats is not None:
        stats["bound_passages"] = len(passages)
    if not passages:
        attempt = script.attempts[-1]
        attempt.empty_catalog = True
        attempt.diagnostics.append(f"{key} · No linked search passage")
        if (not retry and not layout_retry and stats and budget.limit - budget.used >= reserved + 2
                and (stats["url_annotations"] or stats["literal_urls"] > stats["unobserved_literal_urls"])
                and any(stats[reason] for reason in LAYOUT_REJECTIONS)):
            repair_index = len(script.attempts)
            try:
                repaired = await verify(agent, request, script, budget, True, layout_retry=True,
                                        reserved=budget.limit - budget.used - 2)
                if repaired[1]:
                    return repaired
            except WorkflowError:
                pass
            if len(script.attempts) > repair_index:
                script.attempts[repair_index].errors.setdefault(
                    key, "Optional citation-layout retry did not replace the completed empty search."
                )
        if checker:
            finding = Finding(claim_id=key, verdict="Insufficient evidence",
                              explanation="The completed search yielded no source-linked passage.",
                              citation_status="No source-linked passage", evidence=[], correction=None)
            return FactCheckResult(findings=[finding]), catalog, number
        review = Review(claim_id=key, assessment="Independent search yielded no source-linked passage.",
                        concerns=[], needs_research=False)
        return CriticResult(reviews=[review]), catalog, number
    if budget.used >= budget.limit:
        reason = "Not started — insufficient call budget for selection."
        script.attempts[-1].errors[key] = reason
        raise SelectionError(reason)
    selection = agent.clone(name=agent.name + " selection", model=SELECTION_MODEL,
                            tools=[], instructions=SELECT,
                            output_type=CatalogSchema(SelectedChecks if checker else SelectedReviews, passages),
                            model_settings=replace(agent.model_settings, tool_choice=None,
                                                   response_include=None, extra_body=None))
    selection_rows = []
    for passage in passages.values():
        row = dict(passage_id=passage.passage_id, source_id=passage.source_id, text=passage.text)
        if passage.context:
            row["search_note_context"] = passage.context
        member = counterexample_member(passage.text, scope)
        if member is not None:
            row["literal_counterexample_candidate"] = member
            if stats is not None:
                stats["literal_counterexample_candidates"] += 1
        selection_rows.append(row)
    data = dict(role=agent.name, claim_id=key, assertion=item["assertion"], wording=item["wording"],
                scope=request["scope_by_id"][key], exclusivity=scope, passages=selection_rows)
    fallback = None
    for n in range(2):
        try:
            result = await budget.call(selection, data, script, [key], retry or bool(n))
            rows = result.findings if checker else result.reviews
            if len(rows) != 1 or rows[0].claim_id != key:
                raise WorkflowError("Missing or incorrect selection claim ID.")
            row = rows[0]
            field = "evidence" if checker else "scope_evidence"
            items = bind_choices(getattr(row, field), passages, key, number, agent.name,
                                 scope, script.attempts[-1])
            if fallback is not None:
                for old in getattr(fallback, field):
                    if old not in items:
                        items.append(old)
            model = Finding if checker else Review
            row = model(**row.model_dump(exclude={field}), **{field: items})
            definitive = (row.verdict in ("Supported", "Contradicted", "Misleading") if checker
                          else row.scope_assessment != "partial")
            linked = (matches_selection(row, items, catalog,
                                        corroborated=not checker and checker_corroborates(request, key, scope))
                      if data["scope"]
                      else any(e.stance != "context" for e in items))
            if not n and retry_unlinked and definitive and budget.limit - budget.used > reserved and not linked:
                fallback = row
                script.attempts[-1].diagnostics.append(f"{key} · No admissible evidence for selection")
                data["instruction"] = retry_instruction(row, items, checker)
                continue
        except WorkflowError as exc:
            script.attempts[-1].errors[key] = str(exc)
            if fallback is not None:
                row = fallback
            elif n or budget.limit - budget.used <= reserved:
                raise SelectionError(str(exc)) from None
            else:
                data["instruction"] = "Return one complete schema-valid row using only supplied ID pairs."
                continue
        finally:
            script.attempts[-1].parent_search = number
        return (FactCheckResult(findings=[row]) if checker else CriticResult(reviews=[row])), catalog, number
