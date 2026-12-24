"""Comment discussion: a follow-up conversation about one fact-check comment.

This is the fourth application role, approved by the user on 2026-12-17 for
the web interface. It can explain and search, but never changes a verdict.
A suggested re-check reruns the normal three-role script pipeline.
"""

from agents import Agent, ModelSettings, Runner, WebSearchTool
from openai.types.shared import Reasoning

from orchestrator import MODEL, REASONING_EFFORT, instructions_for, invoke
from schemas import Record, Source
from validation import WorkflowError, source_key, validate_input

MAX_MESSAGES = 40
MAX_MESSAGE_CHARS = 4000
MAX_REPLY_CHARS = 3000
MAX_ASSISTANT_CHARS = 8000
MAX_FIELD_CHARS = 6000
MAX_EVIDENCE = 40


class ChatReply(Record):
    reply: str
    recheck_suggested: bool
    sources: list[Source]


discussion = Agent(
    name="Comment Discussion", model=MODEL, instructions=instructions_for("comment_chat.md"),
    output_type=ChatReply, tools=[WebSearchTool()],
    model_settings=ModelSettings(
        reasoning=Reasoning(effort=REASONING_EFFORT) if REASONING_EFFORT else None,
        response_include=["web_search_call.action.sources"]),
)


def text_field(value, name, limit=MAX_FIELD_CHARS, optional=False):
    if value is None and optional:
        return None
    if not isinstance(value, str) or len(value) > limit:
        raise WorkflowError(f"Invalid {name}.")
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        raise WorkflowError(f"Invalid {name}: broken character.") from None
    return value


def strings(values, name):
    if not isinstance(values, list) or len(values) > MAX_EVIDENCE:
        raise WorkflowError(f"Invalid {name}.")
    return [text_field(v, name) for v in values]


def comment_context(comment):
    """Keep only the known comment fields, with size limits."""
    if not isinstance(comment, dict):
        raise WorkflowError("Invalid comment.")
    evidence = comment.get("evidence") or []
    if not isinstance(evidence, list) or len(evidence) > MAX_EVIDENCE:
        raise WorkflowError("Invalid evidence.")
    rows = []
    for row in evidence:
        if not isinstance(row, dict):
            raise WorkflowError("Invalid evidence.")
        rows.append({key: text_field(row.get(key), "evidence")
                     for key in ("title", "url", "stance", "passage", "relevance")})
        if row.get("excerpt"):  # Exact text from one of the author's own documents.
            rows[-1]["excerpt"] = text_field(row["excerpt"], "evidence")
    review = comment.get("review")
    if review is not None:
        if not isinstance(review, dict):
            raise WorkflowError("Invalid review.")
        review = {"assessment": text_field(review.get("assessment", ""), "review"),
                  **{key: strings(review.get(key, []), "review")
                     for key in ("confirmed", "context", "contradictions", "concerns")}}
    return {"sentence": text_field(comment.get("wording"), "sentence"),
            "assertion": text_field(comment.get("assertion"), "assertion"),
            "verdict": text_field(comment.get("verdict"), "verdict", 64, optional=True),
            "status": text_field(comment.get("status"), "status", 32),
            "explanation": text_field(comment.get("explanation", ""), "explanation"),
            "correction": text_field(comment.get("correction"), "correction", optional=True),
            "evidence": rows, "critic_review": review}


def conversation(messages):
    if not isinstance(messages, list) or not 1 <= len(messages) <= MAX_MESSAGES:
        raise WorkflowError("Invalid conversation.")
    turns = []
    for message in messages:
        if not isinstance(message, dict) or message.get("role") not in ("user", "assistant"):
            raise WorkflowError("Invalid conversation.")
        limit = MAX_MESSAGE_CHARS if message["role"] == "user" else MAX_ASSISTANT_CHARS
        content = text_field(message.get("content"), "message", limit)
        if not content.strip():
            raise WorkflowError("Empty message.")
        turns.append({"role": message["role"], "content": content})
    if turns[-1]["role"] != "user":
        raise WorkflowError("The last message must be the author's question.")
    for turn in turns:
        if turn["role"] == "user":
            validate_input(turn["content"])
    return turns


def keys(urls):
    result = set()
    for url in urls:
        try:
            result.add(source_key(url))
        except WorkflowError:
            continue
    return result


async def run_chat(comment, messages, runner=Runner.run):
    context = comment_context(comment)
    turns = conversation(messages)
    payload = {"comment": context, "conversation": turns[:-1], "question": turns[-1]["content"]}
    audit = []
    reply = await invoke(discussion, payload, audit, runner)
    observed = keys(url for call in audit if call.status == "completed" for url in call.urls or ())
    allowed = observed | keys(row["url"] for row in context["evidence"])
    sources, removed, seen = [], 0, set()
    for source in reply.sources:
        try:
            key = source_key(source.url)
        except WorkflowError:
            removed += 1
            continue
        if key not in allowed:
            removed += 1
            continue
        if key in seen:
            continue
        seen.add(key)
        # Show the normalized URL that matched, not the model's own spelling.
        sources.append({"title": source.title, "url": key, "observed": key in observed})
    text = reply.reply if len(reply.reply) <= MAX_REPLY_CHARS else reply.reply[:MAX_REPLY_CHARS] + "…"
    return {"reply": text, "recheck_suggested": reply.recheck_suggested,
            "sources": sources, "removed_sources": removed,
            "searched": any(call.status == "completed" for call in audit)}
