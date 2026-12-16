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
from app.understanding.coverage import unread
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
# decided by code whatever else the message says: the small model can never talk the bot out of these
SAFETY_INTENTS = {"emergency", "medicine_question", "diagnosis_question", "talk_to_human", "doctor_contact"}
# answers built from a fixed text: a question with extra words ("can I eat mango?") gets an AI answer instead
FIXED_TEXT_INTENTS = {"diet_lifestyle"}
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
        real = [q for q in questions if q.intent != "greeting_thanks"]
        questions = real or questions[:1]  # "hii, sugar kitna hai": answer the question, no greeting
        refers = any(q.from_context for q in questions)
        return Understanding(ctx.lang, ctx.script_name, questions, refers)

    def find_tests(self, text: str, idx: TestIndex) -> tuple[list[str], str]:
        """Only the tests (and panel) named in a text."""
        return self._targets(self._segment(text, idx).matches, idx)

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
        if normalize(text, roman=True) != "hai":  # "hy" (a greeting) is also how people type "hai" (is)
            hits = [h for h in hits if not (h.name in WHOLE_MESSAGE_ONLY and h.cue == "hai")]
        if matches:  # "b12 theek hai?" is about B12, not a "theek hai" (ok) reply
            hits = [h for h in hits if h.name not in WHOLE_MESSAGE_ONLY]
        missing = [] if matches else self._missing(text)
        if not matches and not missing and (not hits or hits[0].name not in (
                "greeting_thanks", "off_topic", "emergency", "talk_to_human", "lab_services")):
            matches = semantic_resolver.resolve(text, idx, self.kb)
        return Segment(text, matches, ambiguous, hits, missing)

    def _cue_words(self, hits: list[IntentHit]) -> frozenset[str]:
        cues = next((sp.cues for sp in self.specs if hits and sp.name == hits[0].name), ())
        return frozenset(w for cue in cues for w in normalize(cue, roman=True).split())

    def _missing(self, text: str) -> list[str]:
        """Tests the patient names that this report does not contain (e.g. "vitamin D?" on a CBC)."""
        found, _ = alias_resolver.resolve(text, _kb_index(self.kb))
        names = [m.target[5:] for m in found if m.target.startswith("test:")]
        return list(dict.fromkeys(names))

    def _question(self, seg: Segment, ctx: TurnContext, idx: TestIndex) -> Question:
        tests, group = self._targets(seg.matches, idx)
        intent = self._pick(seg.hits, bool(tests or seg.missing or ctx.focus.get("tests")))
        q = Question(intent, tests, group, raw=seg.text, missing=seg.missing,
                     unread=[] if seg.missing else unread(seg.text, seg.hits, seg.matches, self._cue_words(seg.hits)))
        if not intent and not tests and not normalize(seg.text):  # only emoji / symbols ("👍", "🙏")
            return Question("greeting_thanks", raw=seg.text)
        words = set(normalize(seg.text, roman=True).split())
        if ctx.lang == "en":  # English "is" is a verb ("what is my name"); Hindi "is" means "this"
            words.discard("is")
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
        """The small model reads the full message when the rules read only part of it (words left over), found no
        question type, or no test for a question that needs one. Without it, the rules' best guess stays."""
        if not self.use_llm:
            return questions
        names = [t["test"] for t in ctx.tests]
        for q in questions:
            nothing_found = q.intent == "open_question" and not q.tests and not q.missing
            partly_read = bool(q.unread) and q.intent not in SAFETY_INTENTS | {"open_question", "clarify"}
            if nothing_found or partly_read:
                earlier = ctx.recent_texts[1] if len(ctx.recent_texts) > 1 else ""
                intent, tests = await llm_resolver.route(q.raw, names, ctx.phone, previous=earlier,
                                                         topic=ctx.focus.get("tests", []))
                if intent:
                    self._apply_route(q, intent, tests)
                continue
            if q.intent in TEST_INTENTS - {"severity", "diet_lifestyle", "which_doctor", "trend"} \
                    and not q.tests and not q.missing and len(q.raw.split()) >= 2:
                found = await llm_resolver.resolve(q.raw, names, ctx.phone)
                q.tests = [m.target[5:] for m in found]
        return questions

    @staticmethod
    def _apply_route(q: Question, intent: str, tests: list[str]) -> None:
        named = [] if q.from_context else q.tests  # tests written in this message, found by the rules
        if intent == "unclear":
            if not named:
                q.intent, q.arg, q.tests = "clarify", "unclear", []
            return
        if tests and set(tests) != set(q.tests):
            q.group = ""
        q.intent, q.tests, q.from_context = intent, tests or named, False
        q.missing = [] if q.tests else q.missing
        if intent in FIXED_TEXT_INTENTS and q.unread:
            q.arg = "specific"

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
