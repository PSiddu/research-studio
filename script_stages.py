"""Verify immutable script entries. Retry individual failed rows at their own stage."""

from dataclasses import asdict
import re

from orchestrator import ReviewPass, Run, critic, fact_checker, scope_critic
from script_phases import SelectionError, exclusive_scope, verify
from schemas import Claim, CriticResult, FactCheckResult, FinalReport, ResearchResult
from validation import WorkflowError


SCOPE_PATTERNS = {
    "exclusive": r"only|sole|solely|exclusively|unique|alone|no other",
    "universal": r"all|always|every(?:one|thing)?|never|none|no|nobody|nothing|each|without exception|"
                 r"minimum|maximum|at least|at most",
    "ranking": r"first|last|most|least|best|worst|largest|smallest|oldest|youngest|highest|lowest|fastest|greatest|longest|earliest",
    "comparative": r"more|fewer|less|than|compared|versus|twice|greater|higher|lower",
    "absolute": r"permanently|completely|impossible|entirely|absolutely|cannot|independently|unrelated|guaranteed|exactly|100 percent",
    "causal": r"because|caus(?:e[sd]?|ing|al)|led to|leads? to|means that|as a result|due to|therefore|result(?:s|ed)? in|influence[sd]?",
}


def scope_for(assertion):
    return [kind for kind, pattern in SCOPE_PATTERNS.items()
            if re.search(r"\b(?:" + pattern + r")\b", assertion, re.I)]


def review_calls(scopes):
    scoped = [bool(scope) for scope in scopes]
    return 2 * sum(scoped) + int(False in scoped)


def first_pass_calls(entries):
    return 2 * len(entries) + review_calls(scope_for(entry.assertion) for entry in entries)


def downgrade(finding, review):
    finding.verdict = "Insufficient evidence"
    finding.explanation = "Admissible evidence does not establish the entire assertion."
    finding.correction = None
    review.confirmed_findings = []
    review.assessment = "Independent review did not establish a definitive verdict."


def reconcile(finding, review, direct, previous, scoped, *, exclusive=False):
    combined = finding.evidence + review.scope_evidence
    objections = list(review.contradictions)
    if previous:
        combined += previous.checks.findings[0].evidence
        objections.extend(previous.critique.reviews[0].contradictions)
    def decisive(item, stance):
        if not item.full_scope or item.stance != stance:
            return False
        if not exclusive:
            return True
        expected = {"supports": {"classwide_exclusion"},
                    "contradicts": {"other_member", "subject_lacks_predicate"},
                    "qualifies": {"qualifies"}}
        return getattr(item, "basis", None) in expected.get(stance, ())

    counter = [item for item in direct if decisive(item, "contradicts")]
    conflict = any(e.full_scope and e.stance == "supports" for e in combined)
    # Some models call a direct refutation "full". Accept that spelling only
    # with a corroborating checker verdict and direct scope-level refutation.
    corroborated = (finding.verdict == "Contradicted"
                    and finding.scope_assessment in ("full", "counterexample")
                    and any(decisive(e, "contradicts") for e in finding.evidence))
    verified = (counter and not conflict and
                (review.scope_assessment == "counterexample"
                 or (review.scope_assessment == "full" and corroborated)))
    if verified:
        review.scope_assessment = "counterexample"
        finding.verdict = "Contradicted"
        finding.explanation = "Independent counterexample — " + counter[0].relevance
        finding.correction = None
        review.assessment = "Independent evidence contradicts the full assertion."
        review.confirmed_findings = []
        if not review.concerns and not review.contradictions:
            review.needs_research = False
    elif scoped and finding.verdict in ("Supported", "Contradicted", "Misleading"):
        def agreed(assessment, stance, conflicting):
            return (finding.scope_assessment == review.scope_assessment == assessment
                    and all(any(decisive(e, stance) for e in items)
                            for items in (finding.evidence, direct))
                    and not objections
                    and not any(e.stance == "contradicts" or
                                (e.stance == conflicting and e.full_scope) for e in combined))

        supported = finding.verdict == "Supported" and agreed("full", "supports", "qualifies")
        qualified = finding.verdict == "Misleading" and agreed("qualified", "qualifies", "supports")
        if qualified and exclusive:
            def conditions(items):
                return {" ".join(e.witness_phrase.split(" | ", 4)[4].casefold().split())
                        for e in items if decisive(e, "qualifies") and e.witness_phrase
                        and e.witness_phrase.count(" | ") == 4}
            qualified = bool(conditions(finding.evidence) & conditions(direct))
        if not (supported or qualified):
            downgrade(finding, review)
    elif not scoped:
        stances = {e.stance for e in combined}
        needed = {"Contradicted": "contradicts", "Supported": "supports", "Misleading": "qualifies"}
        if (finding.verdict in needed and
                (needed[finding.verdict] not in stances or
                 {"supports", "contradicts"} <= stances or
                 (finding.verdict == "Supported" and (
                     objections or review.scope_assessment in ("counterexample", "qualified")
                     or finding.scope_assessment in ("counterexample", "qualified")
                     or review.assessment.strip(". ").casefold() in ("contradicted", "misleading")
                     or "qualifies" in stances)))):
            downgrade(finding, review)
    for item in combined:
        if item not in finding.evidence:
            finding.evidence.append(item)


async def process_batch(script, entries, budget, later_calls=0):
    inventory = {e.claim_id: e for e in entries}
    calls = {k: [] for k in inventory}
    findings, reviews, previous = {}, {}, {}
    dropped = dict.fromkeys(inventory, 0)
    scopes = {k: scope_for(e.assertion) for k, e in inventory.items()}
    reserved = 0

    def snapshot(k):
        # Adapt the immutable inventory to the shared question/report contract.
        claim = Claim(claim_id=k, text=inventory[k].assertion, evidence=[])
        return ReviewPass(ResearchResult(claims=[claim]), FactCheckResult(findings=[findings[k]]),
                          CriticResult(reviews=[reviews[k]]))

    def payload(agent, keys, exclude_attempts):
        data = {"inventory": [asdict(inventory[k]) for k in keys],
                "scope_by_id": {k: scopes[k] for k in keys},
                "sources_by_id": {k: script.registry.available(k, exclude_attempts=exclude_attempts)
                                  for k in keys}}
        if agent is not fact_checker:
            data["verification"] = {"findings": [findings[k].model_dump() for k in keys]}
            for key, row in zip(keys, data["verification"]["findings"]):
                for item, evidence in zip(findings[key].evidence, row["evidence"]):
                    context = getattr(item, "search_note_context", None)
                    if context:
                        evidence["search_note_context"] = context
        if agent is scope_critic:
            claim = keys[0]
            data["required_scope"] = scopes[claim]
            # Batch search metadata includes unrelated sibling topics. Keep
            # admitted claim sources, including prior evidence under review.
            cited = {item.source.url for item in findings[claim].evidence}
            if claim in previous:
                cited.update(item.source.url for item in previous[claim].checks.findings[0].evidence)
            data["sources_by_id"][claim] = {
                sid: url for sid, url in data["sources_by_id"][claim].items() if url in cited}
        if any(k in previous for k in keys):
            data["previous_review"] = {k: previous[k].payload() for k in keys if k in previous}
        return data

    async def stage(agent, keys, retry=False, recover=False):
        nonlocal reserved
        if not keys:
            return
        phased = budget.two_phase and (agent is fact_checker or agent is scope_critic)
        if phased and len(keys) > 1:
            for key in keys:
                await stage(agent, [key], retry, recover)
            return
        if budget.two_phase and not retry:
            reserved -= 2 if phased else 1
        start = len(script.searches)
        attempt_index = len(script.attempts)
        errors = {}
        gaps = []
        scoped_result = None
        # A completed empty search counts as a review stage but its URLs
        # cannot ground inherited evidence from a later ordinary Critic.
        exclude_attempts = ()
        if budget.two_phase and agent is critic:
            exclude_attempts = {n for n, attempt in enumerate(script.attempts, 1)
                                if attempt.empty_catalog or (attempt.stage == "Fact Checker" and attempt.errors)}
        try:
            request = payload(agent, keys, exclude_attempts)
            if recover and agent is scope_critic:
                claim = keys[0]
                catalog = {sid: url for sid, url in script.registry.available(claim).items()
                           if any(obs.attempt == attempt_index and obs.stage == agent.name
                                  and claim in obs.claims for obs in script.registry.seen[sid])}
                request["sources_by_id"] = {claim: catalog}
                request["instruction"] = (
                    "Your prior review did not supply direct evidence. Search again independently. "
                    "The catalog contains only prior Critic observations. Reuse an ID only if "
                    "observed again, or provide a newly observed URL. Evaluate the original "
                    "assertion in either direction. Report partial scope if inconclusive.")
            elif recover:
                request["instruction"] = (
                    "No admissible evidence for this ID. Search specifically for this assertion. "
                    "Return a precise locator and observed source, or Insufficient evidence.")
            elif retry:
                request["instruction"] = (
                    "Return one compact schema-valid record for the supplied ID. "
                    "Use concise paraphrases, short locators and supplied source IDs where possible. "
                    "Complete the required independent search.")
            repeated = retry or any(k in previous for k in keys)
            if phased:
                retry_unlinked = (agent is scope_critic and not previous
                                  and script.counts["Critic"] + 1 == len(script.inventory))
                output, catalog, number = await verify(agent, request, script, budget, repeated,
                                                       retry_unlinked=retry_unlinked, reserved=reserved)
            else:
                output = await budget.call(agent, request, script, keys, repeated)
                number = attempt_index + 1
            attempt = script.attempts[number - 1]
            rows = output.findings if agent is fact_checker else output.reviews
            unknown = [row.claim_id for row in rows if row.claim_id not in keys]
            if unknown:
                safe = [k if re.fullmatch(r"C[0-9]{1,10}", k) else "[redacted]"
                        for k in unknown[:5]]
                raise WorkflowError("Unknown claim ID — " + ", ".join(safe))
            for k in keys:
                matches = [row for row in rows if row.claim_id == k]
                if len(matches) != 1:
                    errors[k] = f"{'Duplicate' if matches else 'Missing'} claim ID {k}."
                    continue
                row = matches[0]
                items = row.evidence if agent is fact_checker else row.scope_evidence
                if phased:
                    supplied = []
                    for item in items:
                        url = catalog.get(item.source.url)
                        if url is None:
                            attempt.diagnostics.append(f"{k} · ID was not in the supplied catalog")
                            continue
                        # Resolve only IDs from this search before normal admission.
                        item.source.url = url
                        supplied.append(item)
                elif agent is scope_critic:
                    supplied = [e for e in items if not re.fullmatch(r"S[1-9]\d*", e.source.url)
                                or e.source.url in request["sources_by_id"][k]]
                    for _ in range(len(items) - len(supplied)):
                        attempt.diagnostics.append(f"{k} · ID was not in the supplied catalog")
                else:
                    supplied = items
                valid, direct = script.registry.admit(supplied, k, number, attempt,
                                                      exclude_attempts=exclude_attempts)
                dropped[k] += len(items) - len(valid)
                if agent is fact_checker:
                    row.evidence = valid
                    if row.verdict == "Contradicted" and valid and all(
                            e.stance == "supports" for e in valid):
                        attempt.diagnostics.append(
                            f"{k} · Contradicted verdict conflicts with uniformly supporting evidence")
                    if not valid and row.verdict != "Non-verifiable":
                        attempt.diagnostics.append(f"{k} · No admissible evidence for proposed verdict")
                        gaps.append((k, not items))
                    findings[k] = row
                elif agent is scope_critic:
                    row.scope_evidence = valid
                    scoped_result = row, direct
                else:
                    row.scope_evidence = valid
                    reconcile(findings[k], row, direct, previous.get(k), bool(scopes[k]))
                    reviews[k] = row
                if not recover:
                    script.counts[agent.name] += 1
        except SelectionError as exc:
            for key in keys:
                script.failed[key] = f"{agent.name} selection — {exc}"
            return
        except WorkflowError as exc:
            errors = dict.fromkeys(keys, str(exc))
        finally:
            for k in keys:
                calls[k].extend(script.searches[start:])
        # Recover an empty proposal from a mixed batch. A lone rejected
        # reference stays with the Critic. Preserve review calls and up to two
        # calls per later assertion (verification and review).
        if gaps and len(keys) > 1 and not retry and not previous:
            later = len(script.inventory) - script.inventory.index(entries[-1]) - 1
            reserve = (2 * later + sum(bool(scopes[k]) for k in keys)
                       + int(any(not scopes[k] for k in keys)) + len(errors))
            for k, empty in gaps:
                if not empty and len(gaps) == 1:
                    continue
                if budget.limit - budget.used <= reserve:
                    break
                await stage(fact_checker, [k], retry=True, recover=True)
        if not errors:
            return scoped_result
        if len(script.attempts) > attempt_index:
            script.attempts[attempt_index].errors.update(errors)
        if recover:
            # Keep the original finding for conservative independent review.
            return
        if retry or budget.used >= budget.limit:
            for k, reason in errors.items():
                script.failed[k] = f"{agent.name} — {reason}"
        else:
            for k in errors:
                if budget.two_phase and budget.limit - budget.used < reserved + (2 if phased else 1):
                    script.failed[k] = f"{agent.name} — {errors[k]}"
                    continue
                retried = await stage(agent, [k], True)
                if agent is scope_critic:
                    return retried

    async def review_scope(k, remaining):
        start = budget.used
        first = await stage(scope_critic, [k])
        if first is None:
            return
        review, direct = first
        finding = findings[k]
        later = len(script.inventory) - script.inventory.index(entries[-1]) - 1
        missing_direct = not direct and finding.verdict in ("Supported", "Contradicted", "Misleading")
        if missing_direct:
            script.attempts[-1].diagnostics.append(f"{k} · No independent scope evidence")
        # Share the singleton retry with malformed output and avoid replaying
        # a review that has already requested a full research follow-up.
        if (not budget.two_phase and missing_direct and not review.needs_research and k not in previous
                and budget.used == start + 1 and budget.limit - budget.used > remaining + 2 * later):
            second = await stage(scope_critic, [k], retry=True, recover=True)
            if second is not None and not second[1]:
                script.attempts[-1].diagnostics.append(f"{k} · No independent scope evidence")
            if second is not None:
                candidate, fresh = second
                # A previous observation can retain conflicting context, but
                # only this attempt's direct sources can prove a verdict.
                if fresh:
                    review, candidate, direct = candidate, review, fresh
                for field in ("scope_evidence", "contradictions", "concerns", "contextual_caveats"):
                    target = getattr(review, field)
                    target.extend(item for item in getattr(candidate, field) if item not in target)
                review.needs_research |= candidate.needs_research
        reconcile(finding, review, direct, previous.get(k), True,
                  exclusive=budget.two_phase and exclusive_scope(inventory[k].assertion) is not None)
        reviews[k] = review

    async def check_and_review(keys, later_calls=0):
        nonlocal reserved
        review_budget = review_calls(scopes[k] for k in keys) if budget.two_phase else 0
        reserved = later_calls + 2 * len(keys) + review_budget if budget.two_phase else 0
        if budget.two_phase:
            # Finish independent review of already checked claims before
            # spending calls on new searches whose review could not run.
            checked = []
            for k in keys:
                # Room for this claim's search and selection plus the reviews
                # of every live checked claim, including its own.
                alive = [c for c in checked if c not in script.failed] + [k]
                owed = review_calls(scopes[c] for c in alive)
                if checked and budget.limit - budget.used < owed + 2:
                    script.failed[k] = ("Fact Checker — Not started — remaining calls reserved for "
                                        "independent review of checked claims.")
                    reserved -= 2  # Its search and selection will never be spent.
                    continue
                await stage(fact_checker, [k])
                checked.append(k)
        else:
            await stage(fact_checker, keys)
        keys = [k for k in keys if k not in script.failed]
        if budget.two_phase:
            for k in keys:
                if not scopes[k] and k in findings and findings[k].verdict == "Contradicted":
                    # One search summary cannot establish that an ordinary claim is false.
                    # Require an independent Critic search; reconcile() downgrades to
                    # Insufficient evidence unless it directly confirms the contradiction.
                    scopes[k] = ["independent_contradiction_check"]
            reserved += review_calls(scopes[k] for k in keys) - review_budget
        await stage(critic, [k for k in keys if not scopes[k]])
        scoped_keys = [k for k in keys if scopes[k]]
        for index, k in enumerate(scoped_keys):
            await review_scope(k, len(scoped_keys) - index - 1)
        return [k for k in keys if k in reviews and k not in script.failed and reviews[k].needs_research]

    def publish():
        for k in inventory:
            if k in script.failed:
                continue
            result = snapshot(k)
            report = FinalReport(ordered_ids=[k], summary_ids=[k])
            script.runs[k] = Run(result.research, result.checks, result.critique, report,
                                 calls[k], dropped[k], previous.get(k))

    async def follow_up(keys):
        for k in keys:
            previous[k] = snapshot(k)
            for stage_name in ("Fact Checker", "Critic"):
                script.counts[stage_name] -= 1
        for k in await check_and_review(keys):
            if budget.two_phase:
                downgrade(findings[k], reviews[k])
                reviews[k].contextual_caveats.append("Further research remained unresolved after follow-up.")
            else:
                script.failed[k] = "Critic — Still requires research after follow-up."
                script.counts["Critic"] -= 1

    pending = await check_and_review(list(inventory), later_calls)
    if budget.two_phase and pending:
        async def recover_after_first_pass(first_pass_complete):
            for k in pending:
                needed = 4 if scopes[k] else 3
                if first_pass_complete and needed <= budget.limit - budget.used:
                    await follow_up([k])
                else:
                    if findings[k].verdict != "Insufficient evidence":
                        downgrade(findings[k], reviews[k])
                    reviews[k].contextual_caveats.append("Further research was requested and deferred.")
            publish()
        return recover_after_first_pass
    if pending:
        await follow_up(pending)
    publish()
