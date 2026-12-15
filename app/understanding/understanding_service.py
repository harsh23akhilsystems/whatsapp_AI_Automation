"""Understanding: message -> {language, questions[intent, tests], refers_to_previous}.

Layers, fastest first: taps (ids) -> normalise -> alias -> fuzzy -> semantic -> LLM (only if needed).
Several questions in one message (or a merged burst) become several Questions; follow-ups without a
test name use the test "in focus" from the previous turn.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from app.domain.models import Match, Question, TurnContext, Understanding
from app.knowledge.kb_repository import YamlKnowledgeBase, get_kb
from app.understanding import alias_resolver, fuzzy_resolver, llm_resolver, semantic_resolver
from app.understanding.intents import IntentHit, IntentSpec, detect
from app.understanding.normalizer import normalize
from app.understanding.test_index import TestIndex, build_index

TAPS = {"summary": "report_overview", "out_of_range": "out_of_range_list", "all_tests": "list_tests",
        "talk_lab": "talk_to_human", "get_report": "get_report"}
TAP_PREFIX = {"cat": "category", "test": "test_info", "why": "why_abnormal", "diet": "diet_lifestyle",
              "pick": "pick", "ask": "test_info"}
TEST_INTENTS = {"get_value", "is_normal", "reference_range", "explain_test", "why_abnormal", "trend", "units",
                "test_info", "retest", "test_prep", "which_doctor", "diet_lifestyle", "severity", "group_summary"}
VALUE_INTENTS = {"is_normal", "get_value"}
WHOLE_MESSAGE_ONLY = {"greeting_thanks"}
NOT_IN_REPORT_INTENTS = {"get_value", "is_normal", "reference_range", "test_info", "trend", "units",
                         "severity", "group_summary", "why_abnormal"}
PRONOUNS = {"ye", "yeh", "ya", "isko", "iska", "iski", "ise", "is", "it", "this", "that", "woh", "wo", "uska",
            "uski", "usko", "inka", "these", "those", "them", "इसका", "ये", "यह", "इसे", "वो", "उसका"}
FOLLOW_START = {"aur", "and", "or", "what", "how", "also", "phir", "and what", "और"}
_SPLIT = re.compile(r"[\n?？।!]+")
_AND_SPLIT = re.compile(r"\s+(?:aur|and|also|और)\s+", re.I)


@dataclass
class Segment:
    text: str
    matches: list[Match]
    ambiguous: list[list[str]]
    hits: list[IntentHit]
    missing: list[str]


class UnderstandingService:
    def __init__(self, specs: list[IntentSpec], kb: YamlKnowledgeBase | None = None,
                 use_llm: bool = True) -> None:
        self.specs = specs
        self.kb = kb or get_kb()
        self.use_llm = use_llm

    # ------------------------------------------------------------- public
    async def understand(self, ctx: TurnContext) -> Understanding:
        idx: TestIndex = ctx.extra.get("index") or build_index(ctx.tests, self.kb)
        ctx.extra["index"] = idx
        if ctx.interactive_id:
            q = self._tap(ctx.interactive_id, ctx, idx)
            if q:
                return Understanding(ctx.lang, ctx.script_name, [q])
        segments = [self._segment(s, idx) for s in self._split(ctx.text, idx)]
        questions = [self._question(s, ctx, idx) for s in segments] or [Question("open_question", raw=ctx.text)]
        questions = await self._llm_fill(questions, ctx)
        questions = self._merge(questions)
        refers = any(q.from_context for q in questions)
        return Understanding(ctx.lang, ctx.script_name, questions, refers)

    # ------------------------------------------------------------- steps
    def _tap(self, iid: str, ctx: TurnContext, idx: TestIndex) -> Question | None:
        if iid in TAPS:
            return Question(TAPS[iid], raw=iid)
        kind, _, arg = iid.partition(":")
        intent = TAP_PREFIX.get(kind)
        if not intent:
            return None
        if kind == "cat":
            return Question("category", arg=arg, raw=iid)
        if kind == "diet":
            return Question("diet_lifestyle", group=arg, tests=list(idx.group_tests.get(arg, [])), raw=iid)
        if kind == "pick":  # answer to "did you mean X or Y?"
            return Question(ctx.focus.get("pending_intent") or "test_info", tests=[arg], raw=iid)
        return Question(intent, tests=[arg] if ctx.test(arg) else [], raw=iid)

    def _split(self, text: str, idx: TestIndex) -> list[str]:
        parts = [p.strip() for p in _SPLIT.split(text or "") if p.strip()]
        out: list[str] = []
        for p in parts:  # "cholesterol high hai aur sugar kitna hai" -> two questions
            pieces = _AND_SPLIT.split(p)
            if len(pieces) > 1 and self._independent(pieces, idx):
                out += pieces
            else:
                out.append(p)
        return out or [text]

    def _independent(self, pieces: list[str], idx: TestIndex) -> bool:
        intents = [detect(x, self.specs) for x in pieces]
        if not all(intents) or len({i[0].name for i in intents}) < len(pieces):
            return all(self._has_test(x, idx) for x in pieces) and all(intents)
        return self._has_test(pieces[0], idx)

    def _has_test(self, text: str, idx: TestIndex) -> bool:
        return bool(alias_resolver.resolve(text, idx)[0] or fuzzy_resolver.resolve(text, idx, set())[0])

    def _segment(self, text: str, idx: TestIndex) -> Segment:
        matches, used = alias_resolver.resolve(text, idx)
        fz, ambiguous = fuzzy_resolver.resolve(text, idx, used)
        matches += fz
        hits = detect(_without(text, matches), self.specs) or detect(text, self.specs)
        if matches:  # "b12 theek hai?" is about B12, not a "theek hai" (ok) reply
            hits = [h for h in hits if h.name not in WHOLE_MESSAGE_ONLY]
        missing = [] if matches else self._missing(text)
        if not matches and not missing and (not hits or hits[0].name not in (
                "greeting_thanks", "off_topic", "emergency", "talk_to_human", "lab_services")):
            matches = semantic_resolver.resolve(text, idx, self.kb)
        return Segment(text, matches, ambiguous, hits, missing)

    def _missing(self, text: str) -> list[str]:
        """Tests the patient names that this report does not contain (e.g. "vitamin D?" on a CBC)."""
        found, _ = alias_resolver.resolve(text, _kb_index(self.kb))
        names = [m.target[5:] for m in found if m.target.startswith("test:")]
        return list(dict.fromkeys(names))

    def _question(self, seg: Segment, ctx: TurnContext, idx: TestIndex) -> Question:
        tests, group = self._targets(seg.matches, idx)
        intent = self._pick(seg.hits, bool(tests or seg.missing or ctx.focus.get("tests")))
        q = Question(intent, tests, group, raw=seg.text, missing=seg.missing)
        if not intent and not tests and not normalize(seg.text):  # only emoji / symbols ("👍", "🙏")
            return Question("greeting_thanks", raw=seg.text)
        words = set(normalize(seg.text, roman=True).split())
        focus_tests = [t for t in ctx.focus.get("tests", []) if ctx.test(t)]
        if seg.ambiguous and not tests:
            return Question("clarify", ambiguous=seg.ambiguous[0], arg=intent or "test_info", raw=seg.text)
        if tests and not intent:
            first = normalize(seg.text, roman=True).split()[:1]
            follow = first and first[0] in FOLLOW_START and ctx.focus.get("intent") in TEST_INTENTS
            free_form = len(words) > 6  # "could my tiredness come from my blood results?" -> AI, with focus
            q.intent = ctx.focus["intent"] if follow else "open_question" if free_form else \
                "group_summary" if group else "test_info"
        if not tests and focus_tests and (q.intent in TEST_INTENTS or words & PRONOUNS or not q.intent):
            if q.intent in TEST_INTENTS or words & PRONOUNS:
                q.tests, q.from_context = focus_tests, True
                q.group = ctx.focus.get("group", "")
                short = len(words) <= 4 or (seg.text.split()[:1] and normalize(seg.text.split()[0]) in FOLLOW_START)
                q.intent = q.intent or (ctx.focus.get("intent") if short else "") or "open_question"
        if not q.tests and q.missing and (q.intent or "test_info") in NOT_IN_REPORT_INTENTS:
            q.intent = "not_in_report"
        q.intent = q.intent or "open_question"
        return q

    @staticmethod
    def _pick(hits: list[IntentHit], has_tests: bool) -> str:
        if not hits:
            return ""
        if not has_tests and hits[0].name in TEST_INTENTS:
            other = next((h.name for h in hits if h.name not in TEST_INTENTS), "")
            return other or hits[0].name
        return hits[0].name

    def _targets(self, matches: list[Match], idx: TestIndex) -> tuple[list[str], str]:
        tests: list[str] = []
        group = ""
        for m in matches:
            kind, _, val = m.target.partition(":")
            if kind == "group":
                group = group or val
                tests += [t for t in idx.group_tests.get(val, []) if t not in tests]
            elif val not in tests:
                tests.append(val)
        return tests, group

    async def _llm_fill(self, questions: list[Question], ctx: TurnContext) -> list[Question]:
        """Only for a question that needs a test and none was found by layers 1-3."""
        if not self.use_llm:
            return questions
        for q in questions:
            if q.intent in TEST_INTENTS - {"severity", "diet_lifestyle", "which_doctor", "trend"} \
                    and not q.tests and not q.missing and len(q.raw.split()) >= 2:
                found = await llm_resolver.resolve(q.raw, [t["test"] for t in ctx.tests], ctx.phone)
                q.tests = [m.target[5:] for m in found]
        return questions

    @staticmethod
    def _merge(questions: list[Question]) -> list[Question]:
        """Value questions in one burst become one answer ("cholesterol high?" + "non-hdl kitna?")."""
        out: list[Question] = []
        for q in questions:
            prev = out[-1] if out else None
            if prev and q.intent in VALUE_INTENTS and prev.intent in VALUE_INTENTS and q.tests and prev.tests:
                prev.tests += [t for t in q.tests if t not in prev.tests]
                prev.intent = "is_normal" if "is_normal" in (prev.intent, q.intent) else "get_value"
                prev.raw += "\n" + q.raw
                prev.group = prev.group or q.group
            else:
                out.append(q)
        return out


def _without(text: str, matches: list[Match]) -> str:
    """The message minus the words that named a test."""
    out = f" {normalize(text, roman=True)} "
    for m in matches:
        if m.span:
            out = out.replace(f" {normalize(m.span, roman=True)} ", " ")
    return out.strip()


_kb_idx: dict[int, TestIndex] = {}


def _kb_index(kb: YamlKnowledgeBase) -> TestIndex:
    """Index over every test in the knowledge base (not only this report's)."""
    if id(kb) not in _kb_idx:
        _kb_idx[id(kb)] = build_index([{"test": t.display, "code": t.code} for t in kb.tests.values()], kb)
    return _kb_idx[id(kb)]


_service: UnderstandingService | None = None


def get_service() -> UnderstandingService:
    global _service
    if _service is None:
        from app.handlers.registry import handlers
        specs = [IntentSpec(h.name, h.cues, h.priority, h.whole_message) for h in handlers().values() if h.cues]
        _service = UnderstandingService(specs)
    return _service


def quick_intent(text: str, interactive_id: str = "") -> str:
    """Intent from the message alone, without a report (e.g. while the report is still being read)."""
    if interactive_id:
        return TAPS.get(interactive_id, TAP_PREFIX.get(interactive_id.partition(":")[0], "open_question"))
    if not normalize(text):
        return "greeting_thanks" if text.strip() else "open_question"
    hits = detect(text, get_service().specs)
    return hits[0].name if hits else "open_question"
