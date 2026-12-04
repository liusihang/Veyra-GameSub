"""Offline GameSub translation: source_corpus -> independent review -> import_translations."""

import argparse
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from hashlib import sha256
import json
import math
from pathlib import Path
import re
import subprocess
import time
from unicodedata import category, east_asian_width

from scripts.translation_srt import episode_prompt, load_source, read_reply, render_srt, stamp as srt_stamp
from scripts.translation_sub2api import MODELS, OutputLimit, RequestFailed, Sub2API


TARGET = "Simplified Chinese (zh-Hans)"
PROJECT = Path(__file__).resolve().parents[1]
VIDEO_LINGO = PROJECT / "local/translation-upstream/VideoLingo"
VIDEO_LINGO_REV = "d2d5a046d97526ae4950294cc5663ad520b22f52"
LOCALIZATION_MEMORY = PROJECT / "outputs/GameSub-官方本地化/官方翻译记忆.sqlite"
FULL_SRT_OUTPUT_TOKENS = 32768
STYLE = (
    "This is dialogue from a fictional GTA VI radio show or podcast. Use idiomatic spoken "
    "Simplified Chinese. Preserve every factual detail, the force of profanity, individual "
    "voices, dark comedy, political satire, allusions and wordplay. Keep setups and punchlines "
    "at the cues they are spoken. Treat narrator and guest registers differently. "
    "Use the locked game glossary exactly when referring to the specified entity. "
    "Apparent ASR errors may be interpreted when the episode makes the intended reading clear; "
    "do not invent names, claims, or new jokes when the reading is uncertain. "
    "Keep each source ID and its spoken material in place. Do not omit short reactions or "
    "move content to neighboring cues. When a sentence spans cues, read them together before "
    "translating. A pun must work for an audience that only sees Chinese: keep its setup and "
    "the cue that makes the second meaning clear. Prefer short natural phrases fit for screen reading."
)


def verify_videolingo(checkout):
    rev = subprocess.run(["git", "-C", str(checkout), "rev-parse", "HEAD"],
                         capture_output=True, text=True)
    if rev.returncode or rev.stdout.strip() != VIDEO_LINGO_REV or not (checkout / "core/prompts.py").is_file():
        raise ValueError(f"VideoLingo 缺少固定版本 {VIDEO_LINGO_REV}：{checkout}")
    if subprocess.run(["git", "-C", str(checkout), "diff", "--quiet", "HEAD", "--", "core/prompts.py"],
                      capture_output=True).returncode:
        raise ValueError(f"VideoLingo 提示词文件与固定版本不符：{checkout}")


def lines(path):
    with path.open(encoding="utf-8-sig") as f:
        for line in f:
            if line.strip():
                yield json.loads(line)


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def digest(value):
    return sha256(canonical(value).encode()).hexdigest()


def put(path, text):
    tmp = path.with_suffix(path.suffix + ".part")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


def put_json(path, value):
    put(path, json.dumps(value, indent=2, ensure_ascii=False) + "\n")


def put_lines(path, rows):
    put(path, "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))


def cache(path, key, run):
    key = digest(key)
    if path.is_file():
        saved = json.loads(path.read_text(encoding="utf-8"))
        if saved["key"] == key:
            return saved["value"]
    value = run()
    put_json(path, {"key": key, "value": value})
    return value


def parallel_map(worker, items, workers):
    with ThreadPoolExecutor(max_workers=workers) as executor:
        return list(executor.map(worker, items))


def validate_source(resource, rows):
    audio_id = resource["audio_id"]
    duration = resource["duration"]
    if resource["transcript_status"] != "ready" or not rows or not math.isfinite(duration):
        raise ValueError(f"没有通过预处理检查的源字幕：{audio_id}")
    ids, last = set(), 0
    for r in rows:
        cue, start, end = r["cue_id"], r["start_time"], r["end_time"]
        if (r["audio_id"] != audio_id or cue in ids or not cue.startswith(audio_id + ":")
                or not (last <= start < end <= duration + .0005)
                or not r["source_text"].strip() or "\n" in r["source_text"]):
            raise ValueError(f"原文 ID、文本或时间轴不一致：{cue}")
        ids.add(cue)
        last = end


def official_terms(resources, *, include_episodes=True):
    # Program and episode title pairs come from the archive, supplied by source_corpus.py.
    result = {}
    for resource in resources:
        for tag in ("official_program_names", "official_titles") if include_episodes else ("official_program_names",):
            titles = resource.get(tag) or {}
            en, zh = titles.get("en"), titles.get("zh-Hans")
            if en and zh:
                result[en] = zh
                short = re.sub(r"^Episode #\d+\s*[-:]\s*", "", en)
                if short != en:
                    result[short] = re.sub(r"^第\s*\d+\s*集\s*[:：]\s*", "", zh)
    return result


def relevant_terms(terms, text, resource):
    official = {(v or {}).get("en") for v in (resource.get("official_program_names"),
                                             resource.get("official_titles"))}
    return {k: v for k, v in terms.items() if k in official or
            re.search(r"(?<!\w)" + re.escape(k) + r"(?!\w)", text, re.IGNORECASE)}


def metadata(resource):
    return {key: resource.get(key) for key in
            ("audio_id", "official_program_names", "official_titles", "episode_number")}


def check_translation(translation, rows):
    expected = {r["cue_id"] for r in rows}
    if set(translation) != expected:
        raise ValueError("译文 cue_id 与原文不一致")
    for cue, translated in translation.items():
        if not isinstance(translated, str) or not translated.strip():
            raise ValueError(f"空译文：{cue}")


def normalized(text):
    return " ".join(text.split())


def semantic_wrap(text):
    def display_width(value):
        return sum(2 if east_asian_width(ch) in {"W", "F"} else 1
                   for ch in value if category(ch) not in {"Mn", "Me"})

    width = display_width(text)
    if width <= 42:
        return text
    choices = [(abs(width - 2 * display_width(text[:m.end()])), m.end())
               for m in re.finditer(r"[，。！？；：、…]+[”’」》）]?", text)
               if 12 <= display_width(text[:m.end()]) <= 48 and
               12 <= display_width(text[m.end():]) <= 48]
    if not choices:
        return text
    at = min(choices)[1]
    return text[:at].rstrip() + "\n" + text[at:].lstrip()


def export(directory, rows, draft, reviewed, *, srt_cues=None):
    for label, texts in (("draft", draft), ("translations", reviewed)):
        check_translation(texts, rows)
        put_lines(directory / (label + ".jsonl"),
                  ({"cue_id": r["cue_id"], "translated_text": texts[r["cue_id"]]} for r in rows))
    with_zh = [dict(r, translated_text=reviewed[r["cue_id"]]) for r in rows]
    put_lines(directory / "reviewed_cues.jsonl", with_zh)
    final = [r["translated_text"] for r in with_zh]
    if srt_cues is not None:
        put(directory / "draft.srt", render_srt(srt_cues, [draft[r["cue_id"]] for r in rows]))
        srt = render_srt(srt_cues, final)
    else:
        srt = "".join(f"{i}\n{srt_stamp(r['start_time'])} --> {srt_stamp(r['end_time'])}\n"
                      f"{r['translated_text']}\n\n" for i, r in enumerate(with_zh, 1))
    put(directory / "zh-Hans.srt", srt)


def translation_memory(resource, rows, shared_terms, memory):
    transcript = "\n".join(r["source_text"] for r in rows)
    locked = relevant_terms(dict(shared_terms, **official_terms([resource])), transcript, resource)
    official = {}
    if memory is not None:
        from scripts.localization_memory import glossary
        from scripts.search_official_subtitles import official_for_cues

        title_text = " ".join(v.get("en", "") for v in (
            resource.get("official_program_names") or {}, resource.get("official_titles") or {}))
        episode = (resource.get("official_titles") or {}).get("en")
        locked.update(glossary(memory, transcript + "\n" + title_text, resource["audio_id"], episode))
        official = official_for_cues(memory, rows)
    return locked, official


def srt_context(resource, rows, cues, locked, official):
    return {"program": metadata(resource), "locked_terms": locked, "official_cues": {
        cue.number: official[row["cue_id"]]["text"] for cue, row in zip(cues, rows, strict=True)
        if row["cue_id"] in official}}


def run_srt_stage(source, cues, context, directory, api, stage, *, draft=None, collect_terms=False):
    """Use the whole episode in every request. Split only after a reported output cap."""
    baseline = None if draft is None else read_reply(draft, cues)[0]

    def output_slice(first, stop, *, parallel=False):
        scope = cues[first:stop]
        scoped_base = None if baseline is None else baseline[first:stop]
        label = f"{scope[0].number}-{scope[-1].number}"
        prompt = episode_prompt(source, cues, context, STYLE, output=scope, draft=draft, collect_terms=collect_terms)

        def fetch():
            correction = ""
            for attempt in range(2):
                try:
                    raw = api.ask(prompt + correction, stage, max_output_tokens=FULL_SRT_OUTPUT_TOKENS)
                    return read_reply(raw, scope, baseline=scoped_base, collect_terms=collect_terms)
                except OutputLimit:
                    return None  # Save evidence of the output cap so a resumed run can skip this size.
                except RequestFailed as exc:
                    if not exc.retryable or attempt:
                        raise
                except ValueError as exc:
                    if attempt:
                        raise ValueError(f"{stage} 第 {label} 条校验失败：{exc}") from exc
                    correction = (f"\nThe previous reply failed validation ({exc}). Use only numbered cues in the "
                                  "requested range, with unchanged timecodes, and follow the response format above.")

        result = cache(directory / f"srt-{stage}-{label}.json",
                       [api.model, api.effort, FULL_SRT_OUTPUT_TOKENS, prompt], fetch)
        if result is None:
            if stop - first == 1:
                raise ValueError(f"{stage} 第 {label} 条：全文输入下仍超过模型输出上限")
            mid = (first + stop) // 2
            if parallel:
                with ThreadPoolExecutor(max_workers=2) as pool:
                    left = pool.submit(output_slice, first, mid)
                    right = pool.submit(output_slice, mid, stop)
                    return left.result() + right.result()
            return output_slice(first, mid) + output_slice(mid, stop)
        texts, terms = result
        official = context["official_cues"]
        return [(label, [official.get(cue.number, text) for cue, text in zip(scope, texts, strict=True)], terms)]

    texts, ranges, proposals = [], [], defaultdict(set)
    for label, output, terms in output_slice(0, len(cues), parallel=True):
        ranges.append(label)
        texts.extend(output)
        for en, zh in terms.items():
            proposals[en].add(zh)
    return texts, {en: next(iter(zh)) for en, zh in proposals.items() if len(zh) == 1}, ranges


def run_resource(args, resource, rows, shared_terms, memory):
    validate_source(resource, rows)
    locked, official = translation_memory(resource, rows, shared_terms, memory)
    full_srt = args.workflow == "full-srt"
    srt_source = args.corpus / "srt" / (resource["audio_id"] + ".srt")
    source, cues = load_source(srt_source, rows) if full_srt else (None, None)
    directory = args.out / resource["audio_id"]
    directory.mkdir(parents=True, exist_ok=True)
    review_profile = args.review_model or args.model
    upstream = VIDEO_LINGO_REV if args.workflow == "videolingo" else None
    put_lines(directory / "source_cues.jsonl", rows)
    put_json(directory / "resource.json", resource)
    if full_srt:
        context = srt_context(resource, rows, cues, locked, official)
        put_json(directory / "context.json", context)
    start = time.monotonic()
    polisher = None
    output_ranges = {}
    if len(official) == len(rows):
        drafts, revised, terms, timings = {}, {}, {}, {}
    else:
        api = Sub2API(args.model, directory / "usage.jsonl", use_local_config=args.local_sub2api)
        reviewer = api if review_profile == args.model else Sub2API(
            review_profile, directory / "usage.jsonl", use_local_config=args.local_sub2api)
        polisher = Sub2API(args.polish_model, directory / "usage.jsonl",
                          use_local_config=args.local_sub2api) if args.polish_model else None
        if full_srt:
            load_start = time.monotonic()
            draft_texts, _, output_ranges["draft"] = run_srt_stage(source, cues, context, directory, api, "draft")
            review_start = time.monotonic()
            draft_srt = render_srt(cues, draft_texts)
            put(directory / "draft.srt", draft_srt)
            print(f"{resource['audio_id']}: {len(cues)} cues drafted; starting review", flush=True)
            revised_texts, terms, output_ranges["review"] = run_srt_stage(
                source, cues, context, directory, reviewer, "review", draft=draft_srt,
                collect_terms=args.learn_terms,
            )
            cue_ids = [r["cue_id"] for r in rows]
            drafts = dict(zip(cue_ids, draft_texts, strict=True))
            revised = dict(zip(cue_ids, revised_texts, strict=True))
            timings = {"draft": round(review_start - load_start, 3),
                       "review": round(time.monotonic() - review_start, 3)}
        else:
            from scripts.translation_workflows import llm_subs, video_lingo

            cache_version = digest([args.workflow, upstream, MODELS[args.model], MODELS[review_profile],
                                    metadata(resource), rows, locked, STYLE])
            workflow = {"llm-subs": llm_subs, "videolingo": video_lingo}[args.workflow]
            drafts, revised, terms, timings = workflow(resource, rows, locked, directory, api, reviewer,
                                                      args.workers, cache_version, args.videolingo)
    for cue_id, official_row in official.items():
        drafts[cue_id] = revised[cue_id] = official_row["text"]
    put_json(directory / "official_applied.json", list(official.values()))
    before_style, style_audit = revised, []
    if polisher is not None:
        from scripts.translation_polish import read_episode, refine

        style_start = time.monotonic()
        revised, style_audit = refine(
            rows, before_style, {**terms, **locked}, directory / "style", polisher, api, args.workers,
            episode=read_episode(directory / "analysis.cache.json", resource), protected=official,
        )
        put_lines(directory / "before_style.jsonl",
                  ({"cue_id": r["cue_id"], "translated_text": before_style[r["cue_id"]]} for r in rows))
        put_json(directory / "style.audit.json", style_audit)
        timings["style"] = round(time.monotonic() - style_start, 3)
    if args.learn_terms:
        from scripts.localization_memory import observe
        with memory:
            observe(memory, rows, terms, revised, MODELS[review_profile if full_srt else args.model][0])
    if args.wrap:
        revised = {key: text if key in official or "\n" in text else semantic_wrap(text)
                   for key, text in revised.items()}
    export(directory, rows, drafts, revised, srt_cues=cues)
    put_json(directory / "terms.proposed.json", terms)
    put_json(directory / "summary.json", {
        "audio_id": resource["audio_id"], "cue_count": len(rows), "duration": resource["duration"],
        "workflow": args.workflow, "model": MODELS[args.model][0], "effort": MODELS[args.model][1],
        "review_model": MODELS[review_profile][0], "review_effort": MODELS[review_profile][1],
        **({"videolingo_revision": upstream} if upstream else {}),
        **({"source_srt": str(srt_source), "source_srt_sha256": sha256(source.encode()).hexdigest(),
            "output_ranges": output_ranges} if full_srt else {"workers": args.workers}),
        "official_cues": len(official),
        "source_digest": digest(rows), "locked_terms": locked,
        "wall_seconds": round(time.monotonic() - start, 3), "stage_seconds": timings,
        "review_edits": sum(normalized(drafts[k]) != normalized(before_style[k]) for k in before_style),
        **({"polish_model": MODELS[args.polish_model][0],
            "polish_effort": MODELS[args.polish_model][1],
            "style_edits": sum(r["decision"] == "accept" for r in style_audit),
            "style_unavailable": sum(r["decision"] == "unavailable" for r in style_audit)}
           if args.polish_model else {}),
    })
    print(f"{resource['audio_id']}: {len(rows)} cues completed", flush=True)


def check_settings(args, resources, groups, ids, shared, db):
    reflection = None
    if args.workflow == "videolingo":
        from scripts.translation_workflows import videolingo_prompts

        reflection = videolingo_prompts(args.videolingo, resources[ids[0]]).load_key("reflect_translate")
    for name in {args.model, args.review_model or args.model, args.polish_model} - {None}:
        Sub2API(name, args.out / "usage.jsonl", use_local_config=args.local_sub2api)
    checks = []
    for audio_id in ids:
        resource, rows = resources[audio_id], groups[audio_id]
        validate_source(resource, rows)
        locked, official = translation_memory(resource, rows, shared, db)
        check = dict(audio_id=audio_id, cues=len(rows), source_digest=digest(rows),
                     source_language=resource.get("source_language"), locked_terms=len(locked),
                     official_cues=len(official))
        if args.workflow == "full-srt":
            path = args.corpus / "srt" / (audio_id + ".srt")
            source, _ = load_source(path, rows)
            check.update(srt=str(path), srt_sha256=sha256(source.encode()).hexdigest())
        checks.append(check)
    mode = (dict(input="complete_srt", output_token_budget=FULL_SRT_OUTPUT_TOKENS,
                 split_output_only_on_model_limit=True) if args.workflow == "full-srt" else
            dict(videolingo_revision=VIDEO_LINGO_REV if reflection is not None else None,
                 reflect_translate=reflection, workers=args.workers))
    print(json.dumps(dict(
        workflow=args.workflow, **mode,
        target=TARGET, source=checks, memory=str(args.memory) if args.memory else None,
        learn_terms=args.learn_terms, draft=MODELS[args.model], review=MODELS[args.review_model or args.model],
        polish=MODELS.get(args.polish_model), wrap=bool(args.wrap), destination=str(args.out),
    ), ensure_ascii=False, indent=2))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("corpus", type=Path, help="Existing source_corpus.py output directory")
    p.add_argument("out", type=Path, help="A separate output directory for this workflow/model combination")
    focus = p.add_mutually_exclusive_group(required=True)
    focus.add_argument("--audio-id", action="append")
    focus.add_argument("--all-ready", action="store_true")
    p.add_argument("--workflow", choices=("full-srt", "videolingo", "llm-subs"), default="full-srt",
                   help="Full-episode SRT by default; other workflows reproduce historical benchmarks")
    p.add_argument("--model", choices=MODELS, default="gpt")
    p.add_argument("--review-model", choices=MODELS)
    p.add_argument("--polish-model", choices=("deepseek", "off"),
                   help="Optional extra voice polish in legacy workflows")
    p.add_argument("--workers", type=int, choices=range(1, 9), default=4, help="Legacy workflow parallelism")
    p.add_argument("--glossary", type=Path, help="Shared JSON mapping English terms to established zh-Hans")
    memory_flags = p.add_mutually_exclusive_group()
    memory_flags.add_argument("--memory", type=Path, help="Hash-aligned GTA localization memory SQLite")
    memory_flags.add_argument("--no-memory", action="store_true", help="Omit memory for controlled comparisons")
    p.add_argument("--learn-terms", action="store_true", help="Record repeated reviewed terms in --memory")
    p.add_argument("--wrap", action=argparse.BooleanOptionalAction,
                   help="Wrap long Chinese cues at punctuation without moving timestamps (default with VideoLingo)")
    p.add_argument("--videolingo", type=Path, help="Path to the pinned VideoLingo checkout")
    p.add_argument("--local-sub2api", action="store_true")
    p.add_argument("--check-settings", action="store_true", help="Validate and print settings without inference or output writes")
    args = p.parse_args()
    if args.workflow == "full-srt":
        args.review_model = args.review_model or ("deepseek" if args.model == "gpt" else "gpt")
        if args.polish_model == "deepseek":
            p.error("full-srt already has an independent review stage; --polish-model is for legacy workflows")
    if args.workflow == "videolingo":
        args.videolingo = args.videolingo or VIDEO_LINGO
        try:
            verify_videolingo(args.videolingo)
        except ValueError as exc:
            p.error(str(exc))
        if args.wrap is None:
            args.wrap = True
        if args.polish_model is None and args.model == "gpt" and args.review_model in (None, "gpt"):
            args.polish_model = "deepseek"
    if args.workflow in {"full-srt", "videolingo"} and not args.no_memory:
        args.memory = args.memory or LOCALIZATION_MEMORY
    if args.polish_model == "off":
        args.polish_model = None
    if args.learn_terms and not args.memory:
        p.error("--learn-terms requires --memory")
    if args.polish_model and (args.model != "gpt" or args.review_model not in (None, "gpt")):
        p.error("--polish-model deepseek requires GPT translation and review")
    resources = {r["audio_id"]: r for r in lines(args.corpus / "resources.jsonl")}
    ids = (list(dict.fromkeys(args.audio_id)) if args.audio_id else
           [k for k, r in resources.items() if r["transcript_status"] == "ready"])
    missing = set(ids) - resources.keys()
    if missing:
        p.error("语料缺少 audio_id：" + ", ".join(sorted(missing)))
    if not ids:
        p.error("未选中就绪音频")
    shared = json.loads(args.glossary.read_text(encoding="utf-8")) if args.glossary else {}
    if not isinstance(shared, dict) or not all(isinstance(k, str) and k.strip() and isinstance(v, str)
                                               and v.strip() for k, v in shared.items()):
        p.error("术语表须为 JSON 对象，原文与译名都须为非空字符串")
    shared.update(official_terms(resources.values(), include_episodes=False))
    groups = defaultdict(list)
    selected = set(ids)
    for r in lines(args.corpus / "source_cues.jsonl"):
        if r["audio_id"] in selected:
            groups[r["audio_id"]].append(r)

    def run(db):
        if args.check_settings:
            check_settings(args, resources, groups, ids, shared, db)
        else:
            for audio_id in ids:
                run_resource(args, resources[audio_id], groups[audio_id], shared, db)

    if args.memory:
        from scripts.localization_memory import connect
        with closing(connect(args.memory, writable=args.learn_terms and not args.check_settings)) as db:
            run(db)
    else:
        run(None)


if __name__ == "__main__":
    main()
