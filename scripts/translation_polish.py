"""Optional subtitle voice pass: DeepSeek proposes, GPT checks each replacement."""

import argparse
import json
from pathlib import Path
import re
import time

from scripts.translate_subtitles import (
    cache, check_translation, digest, export, lines, normalized, parallel_map, put_json, validate_source,
)
from scripts.translation_sub2api import RequestFailed, Sub2API


POLISH = """你为 GTA 电台和播客现成的简中字幕做口语润色。底稿已翻译并审校。
只在句子明显变得更像角色本人说话时才建议替换。区分主持人冷静的旁白、乡土受访者、插嘴和惊叫；用自然中文口语，别套统一的网络腔或中国地域方言。原文有粗口就保留相称力度，别消毒，也不要加码。保留停顿、反讽、梗和回扣。
逐条依据英文与底稿。保留人称、人物关系、数字、否定、事实、含混处和锁定词。看见疑似误听只参考上下文，不擅自补事实。邻句只作参考，不移句、不挪包袱；邻句保留底稿时，单条替换也要接得上。底稿用来揭示双关另一义的词要保留等价线索，不能简化成只加引号；也别加释义来讲解梗。别比底稿更啰嗦。
只返回一个 JSON 对象，键是待润色条目的 id，值是有实质口语改善的替代字幕。没有改善的条目省略；如果都不改，返回 {}。不写理由。"""

CHECK = """你是独立的 GTA 简中字幕审校员。每条有英文原句、已审校的 A 和口语改写 B。
B 与英文、A 的信息等价，且明显更自然或更贴该说话人口吻时才接受；不要因 B 使用口语、粗口、停顿或自然的中文语序而扣分。结合相邻原文判断真实语气，尤其是表面客气的讽刺、粗话强度、乡土口吻和铺垫／包袱。
只要 B 改了数字、人物／亲属指向、否定、时间、暗示、粗口强度或锁定用词，误解笑点，替可疑转录补事实，或者移走了本条应显示的内容，就保留 A。如果同段其他建议被拒绝，接受的 B 也必须能和原邻句衔接。如果 A 本身有语义问题，理由中标注，仍不要借润色自动重译。
特别检查双关：如果 A 在本条给了理解另一层意思所需的提示，B 必须在本条保留等价线索。只给字面词加引号、提示只在英文里、或者前文提过但本条删了揭底，都要保留 A。例如把“大草泽的‘草’成了大麻的‘草’”改成“把‘草’带进大草泽”，删掉了揭底，必须保留 A。
只回一个 JSON 对象，必须逐条返回给出的所有待审 id。每项形如 {"decision":"accept","reason":"不超过30字的具体中文原因"}；不用 B 则 decision 为 keep。不要写替代字幕。"""

POLISH_BUDGET = 16384
CHECK_BUDGET = 8000
BATCH_SIZE = 5


class StageUnavailable(RuntimeError):
    pass


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def ask_object(api, prompt, stage, budget, valid):
    for attempt in range(2):
        try:
            value = api.ask(prompt + ("\n重试：严格遵守 JSON 格式和条目 id。" if attempt else ""),
                            stage, max_output_tokens=budget)
        except RequestFailed as exc:
            # Trying the identical truncated reasoning request again did not help
            # in the previous comparison. Keep the valid GPT draft for this block.
            raise StageUnavailable(str(exc)) from None
        try:
            fenced = re.fullmatch(r"\s*\x60\x60\x60(?:json)?\s*(.*?)\s*\x60\x60\x60\s*", value, re.S | re.I)
            data = json.loads(fenced[1] if fenced else value, object_pairs_hook=unique_object)
            if isinstance(data, dict) and valid(data):
                return data
        except ValueError:
            pass
    raise StageUnavailable("模型响应的 JSON 或 cue ID 不符合要求")


def slices(rows, selected, protected):
    block = []
    for i, row in enumerate(rows):
        key = row["cue_id"]
        if key in selected and key not in protected:
            if block and (i != block[-1]+1 or len(block) == BATCH_SIZE):
                yield block
                block = []
            block.append(i)
    if block:
        yield block


def guard(before, after, locked):
    """Guard format/terms/numerals; the separate reviewer checks semantics and voice."""
    if "\n" in after or "\r" in after or not re.search(r"[\u3400-\u9fff]", after):
        return "改写须为保留原 cue 的单条中文"
    missing = sorted({term for term in locked.values()
                      if term.casefold() in before.casefold() and term.casefold() not in after.casefold()})
    if missing:
        return "遗漏锁定词：" + "、".join(missing)
    number = re.compile(r"[0-9]+(?:\.[0-9]+)?")
    if number.findall(before) != number.findall(after):
        return "数字形式变化，保留底稿"
    return None


def refine(rows, baseline, locked, out, polisher, reviewer, workers, *,
           episode="", only=None, protected=()):
    check_translation(baseline, rows)
    selected = set(baseline) if only is None else set(only)
    if not selected <= baseline.keys():
        raise ValueError("润色范围有不存在的 cue ID")
    full = dict(baseline)
    out.mkdir(parents=True, exist_ok=True)

    def record(row):
        cue = row["cue_id"]
        return dict(id=cue.rsplit(":", 1)[-1], en=row["source_text"],
                    a=normalized(baseline[cue]), speaker=row.get("speaker"))

    def work(block):
        bundle = [record(rows[i]) for i in block]
        ids = {x["id"]: rows[i]["cue_id"] for x, i in zip(bundle, block)}
        common = dict(
            episode=episode[:900],
            locked=locked,
            before=[record(row) for row in rows[max(0, block[0]-2):block[0]]],
            after=[record(row) for row in rows[block[-1]+1:block[-1]+3]],
        )
        serial = lambda m: json.dumps(m, ensure_ascii=False, separators=(",", ":"))
        prefix = f"{block[0]+1:05d}-{block[-1]+1:05d}"
        data = {key: dict(cue_id=cue, base=baseline[cue], candidate=None, decision="unchanged",
                          reason="润色者未建议替换") for key, cue in ids.items()}
        prompt = POLISH + "\n" + serial(dict(common, edit=bundle))
        try:
            proposals = cache(out / f"polish-{prefix}.json", [polisher.model, polisher.effort, POLISH_BUDGET, prompt],
                lambda: ask_object(polisher, prompt, "style_polish", POLISH_BUDGET,
                    lambda v: v.keys() <= ids.keys() and all(isinstance(t, str) and t.strip() for t in v.values())))
        except StageUnavailable as exc:
            for item in data.values():
                item.update(decision="unavailable", reason=str(exc))
            return list(data.values())
        to_check = []
        for x in bundle:
            key, before = x["id"], x["a"]
            if key not in proposals or normalized(proposals[key]) == before:
                continue
            after = proposals[key].strip()
            data[key]["candidate"] = after
            problem = guard(before, after, locked)
            if problem:
                data[key].update(decision="blocked", reason=problem)
            else:
                to_check.append(dict(x, b=after))
        if to_check:
            # The GPT reviewer gets source, framed alternatives and adjacent context,
            # without model names for the two alternatives.
            prompt = CHECK + "\n" + serial(dict(common, neighbors=bundle, judge=to_check))
            wanted = {x["id"] for x in to_check}

            def valid(answer):
                return answer.keys() == wanted and all(
                    isinstance(v, dict) and v.get("decision") in {"accept", "keep"}
                    and isinstance(v.get("reason"), str) and v["reason"].strip() for v in answer.values())

            try:
                decisions = cache(out / f"check-{prefix}.json", [reviewer.model, reviewer.effort, CHECK_BUDGET, prompt],
                    lambda: ask_object(reviewer, prompt, "style_check", CHECK_BUDGET, valid))
                for key, decision in decisions.items():
                    data[key].update(decision=decision["decision"], reason=decision["reason"].strip())
            except StageUnavailable as exc:
                for key in wanted:
                    data[key].update(decision="unavailable", reason=str(exc))
        print(f"style {prefix}: {sum(r['decision']=='accept' for r in data.values())}/{len(bundle)} 改写通过", flush=True)
        return list(data.values())

    batches = list(slices(rows, selected, set(protected)))
    judgments = [r for group in parallel_map(work, batches, workers) for r in group]
    for result in judgments:
        if result["decision"] == "accept":
            full[result["cue_id"]] = result["candidate"]
    return full, judgments


def read_episode(path, resource):
    summary = ""
    if path.is_file():
        context = json.loads(path.read_text(encoding="utf-8")).get("value") or {}
        summary = context.get("episode_summary") or context.get("theme") or ""
    name = (resource.get("official_program_names") or {}).get("zh-Hans", "")
    title = (resource.get("official_titles") or {}).get("zh-Hans", "")
    return f"{name} {title}\n{summary}".strip()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("baseline", type=Path, help="Existing per-resource GPT translation output directory")
    p.add_argument("out", type=Path)
    p.add_argument("--cue-ranges", help="One-based source row ranges, e.g. 25,36-43")
    p.add_argument("--workers", type=int, choices=range(1, 9), default=4)
    p.add_argument("--local-sub2api", action="store_true")
    args = p.parse_args()
    if args.out.resolve() == args.baseline.resolve():
        p.error("Choose a separate output directory from the GPT run")
    b = args.baseline
    meta = json.loads((b / "summary.json").read_text(encoding="utf-8"))
    if meta["model"] != "gpt-6.1-sol" or meta["review_model"] != "gpt-6.1-sol":
        p.error("The baseline must be the reviewed GPT-6.1 Sol output")
    resource = json.loads((b / "resource.json").read_text(encoding="utf-8"))
    rows = list(lines(b / "source_cues.jsonl"))
    validate_source(resource, rows)
    if meta["audio_id"] != resource["audio_id"] or meta["source_digest"] != digest(rows):
        p.error("The source snapshot no longer matches the reviewed GPT run")
    translations = list(lines(b / "translations.jsonl"))
    base = {r["cue_id"]: r["translated_text"] for r in translations}
    if len(base) != len(translations):
        p.error("The GPT baseline has duplicate cue IDs")
    protected = [r["cue_id"] for r in json.loads((b / "official_applied.json").read_text(encoding="utf-8"))]
    only = None
    if args.cue_ranges:
        only = set()
        for piece in args.cue_ranges.split(","):
            low, _, high = piece.partition("-")
            if not low.isdigit() or (high and not high.isdigit()):
                p.error("Invalid --cue-ranges")
            i, j = int(low), int(high or low)
            if not 1 <= i <= j <= len(rows):
                p.error("--cue-ranges outside the source rows")
            only.update(r["cue_id"] for r in rows[i-1:j])
    args.out.mkdir(parents=True, exist_ok=True)
    t0 = time.monotonic()
    clients = [Sub2API(m, args.out / "usage.jsonl", use_local_config=args.local_sub2api)
               for m in ("deepseek", "gpt")]
    refined, audit = refine(rows, base, meta["locked_terms"], args.out, *clients, args.workers,
                            episode=read_episode(b / "analysis.cache.json", resource),
                            only=only, protected=protected)
    export(args.out, rows, base, refined)
    put_json(args.out / "style.audit.json", audit)
    put_json(args.out / "style.summary.json", dict(
        seconds=round(time.monotonic()-t0, 3), workers=args.workers, audio_id=resource["audio_id"],
        checked=len(audit), adopted=sum(r["decision"] == "accept" for r in audit),
        proposed=sum(r["candidate"] is not None for r in audit),
        unavailable=sum(r["decision"] == "unavailable" for r in audit),
    ))


if __name__ == "__main__":
    main()
