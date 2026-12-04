"""GameSub adapters for actual upstream llm-subs and VideoLingo translation stages."""

from importlib.util import module_from_spec, spec_from_file_location
import json
import re
import sys
import time
from types import ModuleType

from scripts.translate_subtitles import (
    STYLE, TARGET, cache, metadata, normalized, parallel_map, put_json, put_lines,
)
from scripts.translation_sub2api import RequestFailed


def timed(times, name, run):
    t0 = time.monotonic()
    value = run()
    times[name] = round(time.monotonic() - t0, 3)
    print(f"{name}: {times[name]:.1f}s", flush=True)
    return value


def route(api, stage):
    from translate_subs.ai.provider import ProviderError

    def ask(prompt):
        try:
            return api.ask(prompt, stage)
        except RequestFailed as exc:
            raise ProviderError(str(exc), retryable=exc.retryable, category="service") from None
    return ask


def llm_subs(resource, rows, locked, out, api, reviewer, workers, version, _checkout):
    from translate_subs.ai.analysis import analyze_episode, EpisodeContext
    from translate_subs.ai.blocks import build_jobs
    from translate_subs.ai.checkpoint import BlockCheckpoint, translate_with_checkpoint
    from translate_subs.ai.provider import CliTranslationProvider, retry_provider_call
    from translate_subs.domain.models import TranslatableUnit
    from translate_subs.memory.rules import build_memory_rules, rules_for_text
    from translate_subs.memory.store import ProjectMemory
    from translate_subs.review.models import Finding, ReviewLine
    from translate_subs.review.reviewer import (
        apply_safe_policy, build_review_prompt, is_single_span_edit, parse_findings,
    )

    units = [TranslatableUnit(id=r["cue_id"].rsplit(":", 1)[1], event_index=i,
                             text=r["source_text"], style="Default",
                             speaker=str(r["speaker"]) if r.get("speaker") is not None else None,
                             start=round(r["start_time"] * 1000), end=round(r["end_time"] * 1000))
             for i, r in enumerate(rows)]
    ids = {u.id: r["cue_id"] for u, r in zip(units, rows)}
    times = {}
    locked_note = "Locked dictionary (when applicable): " + json.dumps(locked, ensure_ascii=False)
    analysis_scope = (
        "Create a compact working sheet, not an annotated transcript. Use at most 8 recurring "
        "characters, 15 glossary entries and 6 short actionable style rules. Do not repeatedly "
        "infer unidentified speakers or repair doubtful ASR. Use an empty field when unsure."
    )
    context = EpisodeContext.model_validate(timed(times, "analysis", lambda: cache(
        out / "analysis.cache.json", ["llm-subs-analysis-2", version, analysis_scope], lambda: analyze_episode(
            units, target=TARGET, runner=route(api, "analysis"),
            prior_known=f"{metadata(resource)}\n{locked_note}\n{STYLE}\n{analysis_scope}").model_dump(mode="json")
    )))
    glossary = dict(context.glossary)
    for key, zh in locked.items():
        for existing in tuple(glossary):
            if existing.casefold() == key.casefold():
                glossary.pop(existing)
        glossary[key] = zh
    context.glossary = glossary
    proposals = {k: v for k, v in glossary.items() if k not in locked}
    memory = ProjectMemory(out, glossary=locked)
    rules = build_memory_rules(memory, context)

    def rules_for(target_lines):
        return [STYLE, locked_note] + rules_for_text(
            rules, " ".join(line.text for line in target_lines), (line.speaker for line in target_lines))

    jobs = build_jobs(units, target=TARGET, rules_for=rules_for)
    signature = f"llm-subs-1|{api.model}|{api.effort}"
    drafts, untranslated = timed(times, "draft", lambda: translate_with_checkpoint(
        CliTranslationProvider(route(api, "draft")), jobs,
        checkpoint=BlockCheckpoint.load(out / "draft.checkpoint.json", signature), parallel=workers,
        on_progress=lambda info: print(f"draft blocks {info.done}/{info.total}", flush=True),
    ))
    if untranslated:
        raise ValueError(f"llm-subs flagged untranslated cues: {untranslated}")
    drafts = {key: normalized(value) for key, value in drafts.items()}
    put_lines(out / "draft.jsonl", ({"cue_id": ids[u.id], "translated_text": drafts[u.id]} for u in units))
    review_lines = {u.id: ReviewLine(id=u.id, event_index=u.event_index, source=u.text,
                                    target=drafts[u.id], speaker=u.speaker) for u in units}
    names = [c.name for c in context.characters]
    genders = {c.name: c.gender for c in context.characters if c.gender in {"male", "female"}}

    def review(job):
        chunk = [review_lines[line.id] for line in job.translate]
        nearby = [f"[{line.id}] {line.text}" for line in job.context_before + job.context_after]
        # Translate nothing outside this block. Upstream supplies the actual review schema and rubric.
        prompt = (f"{STYLE}\nEpisode context: {context.episode_summary}\n"
                  f"Neighboring original cues, for context only: {nearby}\n"
                  "Check false meanings, lost profanity and misplaced punchlines. "
                  "If fixing one cue requires fixing its neighboring cue, return both findings. "
                  "Copy current exactly. Return only findings inside LINES or global findings.\n\n"
                  + build_review_prompt(chunk, glossary=glossary, genders=genders, target=TARGET))
        def fetch():
            items = retry_provider_call(
                lambda: parse_findings(route(reviewer, "review")(prompt)), max_retries=2,
                label=f"Review {job.block_id}")
            apply_safe_policy(items, chunk, genders, glossary, names)
            return [f.model_dump(mode="json") for f in items
                    if f.scope == "global" or f.id in {line.id for line in chunk}]
        return cache(out / f"review-{job.block_id}.json", [version, prompt], fetch)

    batches = timed(times, "review", lambda: parallel_map(review, jobs, workers))
    revised, report = dict(drafts), []
    for item in (r for batch in batches for r in batch):
        f = Finding.model_validate(item)
        proposal = normalized(f.suggested or "")
        fixed = False
        if (f.auto and f.id and f.current == revised[f.id] and proposal
                and (f.kind not in {"glossary", "proper_name", "honorific"}
                     or is_single_span_edit(revised[f.id], proposal))):
            revised[f.id] = proposal
            fixed = True
        report.append(dict(item, cue_id=ids.get(f.id), applied=fixed))
    put_json(out / "review.findings.json", report)
    return ({ids[k]: v for k, v in drafts.items()}, {ids[k]: v for k, v in revised.items()},
            proposals, times)


def videolingo_prompts(checkout, resource):
    if not checkout or not (checkout / "core/prompts.py").is_file():
        raise ValueError("--videolingo 必须指向固定版本的 VideoLingo 检出")
    settings = {"target_language": TARGET, "reflect_translate": True, "translation_style": STYLE}
    # The prompt module depends on three settings lookups from core.utils. Supply those
    # without importing its OpenAI transport or video/transcription stack.
    lookup = ModuleType("core.utils")
    lookup.load_key = settings.__getitem__
    lookup.load_key_or = settings.get
    lookup.get_source_language = lambda: resource.get("source_language", "en")
    spec = spec_from_file_location("gamesub_videolingo_prompts", checkout / "core/prompts.py")
    module = module_from_spec(spec)
    original = sys.modules.get("core.utils")
    sys.modules["core.utils"] = lookup
    try:
        spec.loader.exec_module(module)
    finally:
        if original is None:
            del sys.modules["core.utils"]
        else:
            sys.modules["core.utils"] = original
    return module


def videolingo_chunks(rows):
    # Match VideoLingo _4_2_translate.py defaults without taking ownership of timestamps.
    chunks = []
    batch, chars = [], 0
    for row in rows:
        n = len(row["source_text"]) + 1
        if batch and (chars + n > 600 or len(batch) == 10):
            chunks.append(batch)
            batch, chars = [], 0
        batch.append(row)
        chars += n
    if batch:
        chunks.append(batch)
    return chunks


def ask_json(api, prompt, stage, valid):
    for attempt in range(3):
        try:
            text = api.ask(prompt, stage)
            match = re.fullmatch(r"\s*\x60\x60\x60(?:json)?\s*(.*?)\s*\x60\x60\x60\s*", text, re.S | re.I)
            parsed = json.loads(match[1] if match else text)
            if valid(parsed):
                return parsed
        except RequestFailed as exc:
            if not exc.retryable:
                raise
        except (json.JSONDecodeError, TypeError):
            pass
        if attempt < 2:
            time.sleep(1 + attempt)
    raise ValueError(f"VideoLingo {stage}: API did not return the expected schema after 3 attempts")


def video_lingo(resource, rows, locked, out, api, reviewer, workers, version, checkout):
    prompts = videolingo_prompts(checkout, resource)
    times = {}
    transcript = "\n".join(r["source_text"] for r in rows)
    extras = [{"src": k, "tgt": v, "note": "Game glossary; fixed"} for k, v in locked.items()]
    analysis_prompt = (
        f"{STYLE}\nProgram and episode: {metadata(resource)}\n"
        "In the theme, capture any clearly distinguishable speaker registers and recurring joke setups "
        "that materially affect translation. Do not infer speaker identities from unclear audio.\n"
        + prompts.get_summary_prompt(transcript, {"terms": extras})
    )
    def valid_summary(data):
        return (isinstance(data, dict) and isinstance(data.get("theme"), str) and data["theme"].strip()
                and isinstance(data.get("terms"), list) and all(
                    isinstance(t, dict) and all(isinstance(t.get(k), str) for k in ("src", "tgt", "note"))
                    for t in data["terms"]))
    context = timed(times, "analysis", lambda: cache(
        out / "analysis.cache.json", [version, analysis_prompt], lambda: ask_json(
            api, analysis_prompt, "analysis", valid_summary)))
    proposals = {t["src"]: t["tgt"] for t in context["terms"]
                 if t["src"].casefold() not in {k.casefold() for k in locked}}
    terms = context["terms"] + extras
    chunks = videolingo_chunks(rows)
    sources = [[r["source_text"] for r in chunk] for chunk in chunks]

    def batch(stage, index, prior=None):
        origin = sources[index]
        text = "\n".join(origin)
        preceding = sources[index - 1][-3:] if index > 0 else []
        following = sources[index + 1][:2] if index + 1 < len(sources) else []
        notes = "\n".join(f"{t['src']}: {t['tgt']} ({t['note']})" for t in terms
                          if t["src"].casefold() in (" ".join(preceding + origin + following)).casefold()
                          or t in extras)
        shared = prompts.generate_shared_prompt(preceding, following, context["theme"], notes)
        keys = {str(i) for i in range(1, len(origin) + 1)}
        field = "direct" if stage == "draft" else "free"
        if stage == "draft":
            prompt = prompts.get_prompt_faithfulness(text, shared)
        else:
            # Keep the original English sourced locally; never map by the model's echoed original.
            direct = {str(i): {"origin": src, "direct": prior[str(i)]["direct"]}
                      for i, src in enumerate(origin, 1)}
            prompt = prompts.get_prompt_expressiveness(direct, text, shared)
        def valid(data):
            return isinstance(data, dict) and set(data) == keys and all(
                isinstance(v, dict) and isinstance(v.get(field), str) and v[field].strip()
                for v in data.values())
        model = api if stage == "draft" else reviewer
        return cache(out / f"{stage}-{index:03d}.json", [version, prompt],
                     lambda: ask_json(model, f"{STYLE}\n\n{prompt}", stage, valid))

    def flatten(results, field):
        return {r["cue_id"]: normalized(b[str(i)][field]) for b, chunk in zip(results, chunks)
                for i, r in enumerate(chunk, 1)}

    staged = timed(times, "draft", lambda: parallel_map(
        lambda i: batch("draft", i), range(len(chunks)), workers))
    draft = flatten(staged, "direct")
    put_lines(out / "draft.jsonl", ({"cue_id": r["cue_id"], "translated_text": draft[r["cue_id"]]} for r in rows))
    reviewed = timed(times, "review", lambda: parallel_map(
        lambda i: batch("review", i, staged[i]), range(len(chunks)), workers))
    put_json(out / "review.findings.json", [
        {"cue_id": r["cue_id"], "note": b[str(i)].get("reflect"),
         "applied": normalized(b[str(i)]["free"]) != draft[r["cue_id"]]}
        for b, chunk in zip(reviewed, chunks) for i, r in enumerate(chunk, 1)])
    return draft, flatten(reviewed, "free"), proposals, times
