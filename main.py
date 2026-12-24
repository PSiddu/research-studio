import argparse
import asyncio
import re
import sys
import zipfile
from xml.etree import ElementTree
from pathlib import Path
from tempfile import NamedTemporaryFile

from orchestrator import run_research
from reporting import plain, render, render_script
from scripts import MAX_AGENT_CALLS, receipt, run_script
from validation import WorkflowError, validate_input


def save_report(report, path):
    with NamedTemporaryFile("w", dir=path.parent, encoding="utf-8", delete=False) as temp:
        pending = Path(temp.name)
        try:
            temp.write(report)
            temp.close()
            pending.replace(path)
        finally:
            pending.unlink(missing_ok=True)


WORD = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
MAX_DOCX_BYTES = 20_000_000


def docx_text(path, structured=False):
    """Paragraph text of a Word document using only the standard library.
    structured keeps what reference documents need: headings start with # and
    each table row is one line of cells separated by |."""
    with zipfile.ZipFile(path) as archive:
        info = archive.getinfo("word/document.xml")
        if info.file_size > MAX_DOCX_BYTES:
            raise WorkflowError("Word document is too large.")
        root = ElementTree.fromstring(archive.read(info))

    def text_of(paragraph):
        parts = []
        for node in paragraph.iter():
            if node.tag == WORD + "t" and node.text:
                parts.append(node.text)
            elif node.tag == WORD + "tab":
                parts.append("\t")
            elif node.tag in (WORD + "br", WORD + "cr"):
                parts.append("\n")
        return "".join(parts)

    def blocks(parent):
        for node in parent:
            if node.tag == WORD + "p":
                style = node.find(f"{WORD}pPr/{WORD}pStyle")
                heading = style is not None and re.match("(?i)heading|title", style.get(WORD + "val", ""))
                text = text_of(node)
                yield f"# {' '.join(text.split())}" if heading and text.strip() else text
            elif node.tag == WORD + "tbl":
                yield "\n".join(" | ".join(
                    " ".join(" ".join(text_of(p) for p in cell.iter(WORD + "p")).split())
                    for cell in row.iter(WORD + "tc")) for row in node.iter(WORD + "tr"))
            else:
                yield from blocks(node)

    paragraphs = blocks(root) if structured else map(text_of, root.iter(WORD + "p"))
    return re.sub(r"\n{3,}", "\n\n", "\n\n".join(p for p in paragraphs if p.strip())) + "\n"


def read_input(args, stdin):
    if args.file:
        for filename in ("research_report.md", "research_report.incomplete.md"):
            if Path(filename).exists() and args.file.samefile(filename):
                raise WorkflowError("Input conflicts with an output path. Choose a separate script file.")
        if args.file.suffix.lower() == ".docx":
            try:
                return docx_text(args.file), True
            except (KeyError, zipfile.BadZipFile, ElementTree.ParseError):
                raise WorkflowError("Could not read the Word document. Save it as .docx, .txt or .md.") from None
        if args.file.suffix.lower() not in (".txt", ".md", ".markdown"):
            raise WorkflowError("Use a .docx, or a UTF-8 .txt or .md script.")
        return args.file.read_bytes().decode("utf-8-sig"), True
    if args.stdin or not stdin.isatty():
        if stdin.isatty():
            print("Paste your script, then press Ctrl-D on a new line.")
        if hasattr(stdin, "buffer"):
            return stdin.buffer.read().decode("utf-8-sig"), True
        return stdin.read(), True
    return input("What would you like to research or fact-check?\n> ").strip(), False


def main(argv=None):
    parser = argparse.ArgumentParser(description="Research a question or verify a full script.")
    parser.add_argument("--call-limit", type=int, help=f"Script call ceiling (1 to {MAX_AGENT_CALLS})")
    parser.add_argument("--careful", action="store_true",
                        help="Agentic mode: Fact Checkers use medium reasoning (slower, slightly more cost)")
    parser.add_argument("--mode", choices=("agentic", "quick", "legacy"), default="agentic",
                        help="Script mode: agentic (three strong-model agents, default), quick "
                             "(one check call plus a second check) or legacy (original pipeline)")
    parser.add_argument("--quick", action="store_true", help="Same as --mode quick")
    parser.add_argument("--docs", type=Path, nargs="+", default=[], metavar="FILE",
                        help="Agentic mode: your own reference documents (.pdf, .docx, .txt, .md) "
                             "for the Fact Checkers to consult")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--file", type=Path, help="Word (.docx), UTF-8 text or Markdown script")
    mode.add_argument("--stdin", action="store_true", help="Read a multiline script until EOF")
    args = parser.parse_args(argv)
    if args.quick:
        args.mode = "quick"
    if args.call_limit is not None and not 1 <= args.call_limit <= MAX_AGENT_CALLS:
        parser.error(f"--call-limit must be between 1 and {MAX_AGENT_CALLS}")
    print("\n=== Research Studio ===\n")
    try:
        text, script_mode = read_input(args, sys.stdin)
        validate_input(text)
        if not text.strip():
            raise WorkflowError("Please enter a question or nonempty script.")
    except (OSError, UnicodeError, EOFError):
        print("Could not read input. Check the file and UTF-8 encoding.")
        return 1
    except WorkflowError as exc:
        print(exc)
        return 1

    if (args.quick or args.mode != "agentic") and not script_mode:
        print("--mode and --quick apply to scripts; pass --file or --stdin.")
        return 1

    if args.docs and (args.mode != "agentic" or not script_mode):
        print("--docs applies to scripts checked in agentic mode.")
        return 1

    received = receipt(text)
    print(received, flush=True)
    print("\nResearching...\n")
    audit = []
    complete = True
    try:
        if script_mode:
            options = {} if args.call_limit is None else {"call_limit": args.call_limit}
            def progress(used, limit, stage):
                print(f"\r  agent call {used}/{limit} · {stage[:40]:<40}", end="", file=sys.stderr, flush=True)
            if sys.stderr.isatty():
                options["progress"] = progress
            if args.mode == "quick":
                import quick
                script = asyncio.run(quick.run_quick(text, **options))
                render_mode = quick.render_quick
            elif args.mode == "agentic":
                import agentic
                if args.docs:
                    from library import Library, load_paths
                    from quick import log_problem
                    options["library"] = Library(load_paths(args.docs), log=log_problem)
                    for note in options["library"].notes:
                        print(f"Note: {note}.")
                script = asyncio.run(agentic.run_agentic(text, careful=args.careful, **options))
                render_mode = agentic.render_agentic
            else:
                script = asyncio.run(run_script(text, **options))
                render_mode = render_script
            if sys.stderr.isatty():
                print(file=sys.stderr)
            complete = script.complete
            report = render_mode(script, received)
        else:
            report = render(asyncio.run(run_research(text, audit=audit)))
        path = Path("research_report.md" if complete else "research_report.incomplete.md")
        save_report(report, path)
    except WorkflowError as exc:
        print(f"Report not saved. {exc}")
        for call in audit:
            print(call.stage, plain(call.status), len(call.urls or ()), "sources")
        return 1
    except OSError:
        print("Unable to save report. Check write permissions and available space.")
        return 1
    print(report)
    print(f"Report saved to {path}")
    return 0 if complete else 1


if __name__ == "__main__":
    raise SystemExit(main())
