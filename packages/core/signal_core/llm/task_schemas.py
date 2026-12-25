"""Task output schemas (§6.4, §6.7, §15.5). Extended milestone by milestone."""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from signal_core.llm.schemas import Out, register

# ---------------- P1 enrich_items (§6.4) ----------------
# The post type (what kind of post, not what it's about): the brief keeps a mix of these (ADR-034).
EnrichContentType = Literal[
    "launch",  # a new product, model or feature announced
    "release",  # a version / changelog of an existing tool
    "research",  # paper, study, new method
    "deep_dive",  # explains how something works
    "tutorial",  # step-by-step how-to
    "case_study",  # how a team built or ran something; postmortems
    "benchmark",  # measurements, comparisons, X vs Y
    "tool",  # a repo, library or tool worth trying
    "tips",  # workflows, setups, tricks
    "opinion",  # analysis, perspective, predictions
    "industry",  # business moves, strategy, M&A, layoffs
    "funding",  # a raise or valuation
    "incident",  # security incident, vulnerability, exploit, outage
    "policy",  # regulation, governance
    "career",  # skills, hiring market, leadership, growth
    "hype",  # engagement bait: restates others' news, superlatives, no substance
    "other",
]


class KeyFact(Out):
    fact: str
    quote_span: str = Field(description="exact, verbatim substring of the item text that supports the fact")


class Entities(Out):
    companies: list[str] = []
    people: list[str] = []
    products: list[str] = []
    models: list[str] = []
    repos: list[str] = []
    papers: list[str] = []


class ItemEnrichmentOut(Out):
    item_id: str
    summary_1line: str = Field(description="≤ 25 words, factual, no hype words")
    summary_short: str = Field(description="2–3 sentences")
    key_facts: list[KeyFact] = []
    entities: Entities = Entities()
    topics: list[str] = []
    ring: Literal["core", "adjacent", "wide"] = "core"
    content_type: EnrichContentType = "other"
    tech_relevance: float = Field(0.0, ge=0, le=1)
    claims_needing_verification: list[str] = []
    is_primary_source: bool = False
    language: str = "en"


class EnrichBatch(Out):
    items: list[ItemEnrichmentOut]


# ---------------- P2 story_insight (§6.7) ----------------
ActionType = Literal["post", "build", "learn", "watch", "try", "ignore"]


class StoryAction(Out):
    type: ActionType
    label: str = Field(description="specific: platform+angle, skill name, idea one-liner, watch query…")
    platform: str | None = None
    angle: str | None = None
    skill: str | None = None
    detail: str | None = None


class StoryInsightOut(Out):
    what_happened: str = Field(description="3–5 neutral sentences; every factual sentence cites [item_id]")
    why_it_matters_to_you: str
    what_changes: str
    hype_verdict: Literal["substance", "mixed", "mostly_hype", "too_early"]
    hype_reasons: list[str] = []
    durability: Literal["fundamental", "trend", "churn"]
    durability_reason: str = ""
    moat_note: str = ""
    open_questions: list[str] = []
    actions: list[StoryAction] = []
    confidence: float = Field(0.5, ge=0, le=1)
    confidence_reason: str = ""
    reading_time: int = Field(3, ge=0, le=240)
    uncertainty_labels: list[str] = []


# ---------------- P3 relevance_judge (+ impact/durability/potentials, ADR-015) ----------------
class StoryJudgeOut(Out):
    relevance: float = Field(ge=0, le=1)
    reason: str
    matched_goals: list[str] = []
    matched_topics: list[str] = []
    impact: float = Field(0.5, ge=0, le=1, description="who is affected × magnitude × reversibility")
    durability: Literal["fundamental", "trend", "churn"] = "trend"
    content_potential: float = Field(0.5, ge=0, le=1)
    build_potential: float = Field(0.3, ge=0, le=1)
    learn_potential: float = Field(0.3, ge=0, le=1)


class StoryJudgeItem(StoryJudgeOut):
    story_id: str


class StoryJudgeBatch(Out):
    """relevance_judge v2: several stories per call (one call per story was 80 calls a refresh)."""

    stories: list[StoryJudgeItem]


class StoryTitleOut(Out):
    title: str = Field(description="neutral, specific, no clickbait, ≤ 16 words")


class TieBreakOut(Out):
    same_event: bool
    reason: str = ""


class BriefToplineOut(Out):
    topline: str = Field(description="one sentence, ≤ 30 words: the day in one line")


class WatchCheckOut(Out):
    triggered: bool
    explanation: str = ""


# ---------------- STUDIO (§7.3–7.8) ----------------
AngleType = Literal[
    "explainer",
    "practitioner",
    "contrarian",
    "personal_story",
    "how_to",
    "prediction",
    "question",
    "india_lens",
    "build_in_public",
]
PlatformName = Literal["linkedin", "x", "x_thread", "instagram_carousel", "instagram_reel", "hashnode"]


class NeedInput(Out):
    question: str = Field(description="short question asking for a real personal detail")
    why: str = ""


class Angle(Out):
    angle_type: AngleType
    thesis: str = Field(description="one-line thesis")
    credibility: str = Field(description="why the author is credible to say it")
    needs_input: list[NeedInput] = []
    platforms: list[PlatformName] = []
    risk: Literal["low", "medium", "high"] = "low"


class AnglesOut(Out):
    angles: list[Angle] = Field(min_length=1, max_length=5)


class Claim(Out):
    sentence: str = Field(description="the sentence exactly as written in the post, word for word")
    source_ids: list[str] = Field(description="item ids or r:<raw material id>; empty only for opinion")


class DraftVersionOut(Out):
    label: str = "A"
    body: str = ""
    thread: list[str] = []
    first_comment: str = ""


class WriterOut(Out):
    versions: list[DraftVersionOut] = Field(min_length=1, max_length=3)
    claims: list[Claim] = []


class CriterionScore(Out):
    points: float
    why: str = ""


class GradeOut(Out):
    scores: dict[str, CriterionScore]
    total: float = Field(ge=0, le=10)
    ai_phrases: list[str] = []
    top_edits: list[str] = Field(default=[], max_length=3)
    verdict: str = ""


class ClaimVerdict(Out):
    sentence: str
    verdict: Literal["supported", "partially", "unsupported"]
    evidence_span: str = ""
    fix_suggestion: str = ""


class FactCheckOut(Out):
    results: list[ClaimVerdict]


class SafetyFlag(Out):
    type: Literal["confidential", "accusation", "political", "legal_financial_advice", "overclaim", "other"]
    text: str
    severity: Literal["low", "medium", "high"] = "medium"
    note: str = ""


class SafetyOut(Out):
    flags: list[SafetyFlag] = []


# ---------------- STUDIO visual & long-form (§7.6–7.7, M5) ----------------
class Slide(Out):
    title: str
    body: str = ""
    code: str | None = None
    mermaid: str | None = None
    steps: list[str] = []
    visual_hint: str = ""
    alt: str = ""


class CarouselOut(Out):
    template: Literal["carousel-minimal", "carousel-code", "carousel-diagram"] = "carousel-minimal"
    slides: list[Slide] = Field(min_length=3, max_length=20)
    caption: str = ""
    hashtags: list[str] = []
    claims: list[Claim] = []


class ReelBeat(Out):
    t_start: float = Field(ge=0)
    t_end: float = Field(gt=0)
    voiceover: str
    on_screen: str = ""
    shot: str = Field("", description="B-roll / screen-recording shot")


class ReelOut(Out):
    hook: ReelBeat
    beats: list[ReelBeat] = Field(min_length=2)
    caption: str = ""
    cover_text: str = ""
    hashtags: list[str] = []
    audio_mood: str = ""
    claims: list[Claim] = []


class ArticleRef(Out):
    title: str
    url: str


class ArticleOut(Out):
    seo_title: str
    subtitle: str = ""
    tldr: str
    body_md: str = Field(description="Markdown body with ## sections and fenced code blocks")
    tags: list[str] = Field(default=[], max_length=5)
    references: list[ArticleRef] = []
    cover_title: str = ""
    claims: list[Claim] = []


# ---------------- LAB (§8) ----------------
IdeaType = Literal[
    "practical", "experiment", "poc", "weekend_build", "product", "oss_contribution", "teardown", "vanco"
]


class Evidence(Out):
    ref: str = Field(description="story id or item id from the provided list")
    why: str


class IdeaScores(Out):
    impact: float = Field(ge=0, le=10)
    confidence: float = Field(ge=0, le=10)
    ease: float = Field(ge=0, le=10)
    personal_fit: float = Field(ge=0, le=10)
    learning_value: float = Field(ge=0, le=10)
    content_value: float = Field(ge=0, le=10)
    novelty: float = Field(ge=0, le=10)


class IdeaCard(Out):
    type: IdeaType
    title: str
    one_liner: str
    evidence: list[Evidence] = Field(min_length=1)
    problem: str
    persona: str
    why_now: str
    solution: str
    mvp_scope: list[str] = []
    not_in_mvp: list[str] = []
    stack: list[str] = []
    effort: dict[str, str | float] = {}
    risks: list[str] = []
    moat: str = ""
    validation_plan: list[str] = []
    learning_skills: list[str] = []
    content_plan: list[str] = []
    scores: IdeaScores
    prior_art_refs: list[str] = []


class SparkOut(Out):
    ideas: list[IdeaCard] = Field(default=[], max_length=3)


# Deep brainstorm (lab/brainstorm.py): shifts → candidates → cull → web research → deep idea
class Shift(Out):
    name: str
    what_is_changing: str
    evidence: list[str] = Field(description="ids from the lists", min_length=1)
    second_order: str
    who_feels_it: str
    unmet_need: str
    counter_view: str


class ShiftsOut(Out):
    shifts: list[Shift] = Field(default=[], max_length=8)


class Problem(Out):
    who: str
    problem: str
    today: str
    url: str
    shift: str
    why_it_changes: str


class ProblemsOut(Out):
    problems: list[Problem] = Field(default=[], max_length=14)


class SeenProblem(Out):
    item_id: str
    who: str
    problem: str
    how_often: str = ""
    cost: str = ""
    today: str = ""
    quote_span: str


class SeenProblemsOut(Out):
    problems: list[SeenProblem] = []


class SameProblem(Out):
    n: str = Field(description="the new problem, like N4")
    same_as: str = Field(description="an earlier id, like B2 or N1")


class SameProblemsOut(Out):
    matches: list[SameProblem] = []


class Candidate(Out):
    title: str
    for_whom: str
    today: str
    obvious_version: str
    insight: str
    idea: str
    path: str
    horizon: Literal["now", "1-2 years", "2-3 years"]
    shifts: list[str] = Field(description="names of the shifts it rests on")
    evidence: list[str] = Field(description="signal ids")


class CandidatesOut(Out):
    candidates: list[Candidate] = Field(default=[], max_length=16)


class CullEntry(Out):
    n: int
    verdict: Literal["research", "pass"]
    reason: str
    killer_question: str = ""
    rank: int = 99


class CullOut(Out):
    entries: list[CullEntry]


class Finding(Out):
    claim: str
    url: str
    kind: Literal["competitor", "demand", "money", "risk", "timing"]
    cuts: Literal["for", "against"]


class ResearchOut(Out):
    findings: list[Finding]
    not_found: list[str] = []
    gap: str
    verdict: Literal["build", "test", "park", "kill"]
    reason: str
    revive_if: str = ""
    sharper_version: str = ""
    scores: IdeaScores


class Assumption(Out):
    text: str
    basis: Literal["evidence", "guess"]
    test: str


class DeepIdeaOut(Out):
    worth_it: bool
    worth_it_reason: str
    insight: str
    second_order: str
    business: str
    distribution: str
    path: list[str]
    assumptions: list[Assumption]
    kill_criteria: list[str]
    objection: str
    answer: str
    first_step: str
    card: IdeaCard


class BuildBriefOut(Out):
    brief_md: str
    claude_md: str
    experiment_md: str = ""


register(
    EnrichBatch,
    StoryInsightOut,
    StoryJudgeOut,
    StoryJudgeBatch,
    StoryTitleOut,
    TieBreakOut,
    BriefToplineOut,
    WatchCheckOut,
    AnglesOut,
    WriterOut,
    GradeOut,
    FactCheckOut,
    SafetyOut,
    CarouselOut,
    ReelOut,
    ArticleOut,
    SparkOut,
    ShiftsOut,
    SeenProblemsOut,
    SameProblemsOut,
    ProblemsOut,
    CandidatesOut,
    CullOut,
    ResearchOut,
    DeepIdeaOut,
    BuildBriefOut,
)


# ---------------- GYM (§9) ----------------
class LearnPlan(Out):
    explainer_topic: str
    resources: list[str] = Field(default=[], description="ids from the RESOURCES list only")
    practical: str = ""
    time_estimate: str = ""
    done_definition: str = ""


class LearnItem(Out):
    skill: str = Field(description="exact skill name from the list")
    why: str = Field(description="why this, why now; cites [story_id] markers")
    evidence: list[str] = Field(default=[], description="story ids from the list")
    ignore_instead: str = ""
    plan: LearnPlan


class LearnNextOut(Out):
    items: list[LearnItem] = Field(min_length=1, max_length=3)
    ignore: list[str] = []


class CardDraft(Out):
    type: Literal["qa", "cloze", "one_line", "scenario", "code"] = "qa"
    front: str
    back: str


class ExplainerOut(Out):
    body_md: str
    connects_to: str = ""
    citations: list[str] = []
    cards: list[CardDraft] = Field(min_length=3, max_length=5)


# ---------------- MOAT RADAR (§6.11) ----------------
class MoatPoint(Out):
    claim: str
    evidence: list[str] = Field(default=[], description="story ids")
    reasoning: str = ""


class MoatForYou(Out):
    know: list[MoatPoint] = Field(default=[], max_length=3)
    learn: list[MoatPoint] = Field(default=[], max_length=3)
    stop: list[MoatPoint] = Field(default=[], max_length=1)


class PredictionOut(Out):
    text: str
    revisit_in_days: int = Field(90, ge=7, le=730)


class PredictionReview(Out):
    id: str
    outcome: Literal["right", "wrong", "unclear"]
    evidence: list[str] = []
    note: str = ""


class MoatRadarOut(Out):
    commoditising: list[MoatPoint] = []
    appreciating: list[MoatPoint] = []
    for_you: MoatForYou = MoatForYou()
    for_builders: list[MoatPoint] = []
    predictions: list[PredictionOut] = []
    prediction_reviews: list[PredictionReview] = []


class StoryCard(Out):
    story_id: str
    type: Literal["qa", "cloze", "one_line", "scenario"] = "qa"
    front: str
    back: str
    quote_span: str = Field(
        description="verbatim substring of the story's source text that supports the answer"
    )
    durability: Literal["fundamental", "evolving", "tool-specific"] = "evolving"


class StoryCardsOut(Out):
    """story_cards: at most one card per brief story, only for takeaways worth remembering (GOALS step 2)."""

    cards: list[StoryCard] = Field(default=[], max_length=7)


class PostingQuote(Out):
    posting_id: str
    quote: str = Field(description="verbatim words from that posting")


class SkillDemand(Out):
    skill: str = Field(description="exact name from the skill list, or a new skill's short name")
    share: float = Field(ge=0, le=1, description="fraction of the postings that ask for it")
    evidence: list[PostingQuote] = Field(default=[], max_length=3)


class CareerMapOut(Out):
    """career_map: what the postings for the next role ask for (GOALS step 5)."""

    tracked: list[SkillDemand] = Field(default=[], max_length=20)
    new_skills: list[SkillDemand] = Field(default=[], max_length=8)
    market_note: str = Field(description="3-5 sentences on what's in demand now, only from the postings")


class ItemLine(Out):
    item_id: str
    summary_1line: str = Field(description="<= 25 words, factual, only from the item's title and text")


class ItemLinesOut(Out):
    """offtopic_summaries: one line per item the relevance filter dropped, so the reader can judge it (ADR-036)."""

    items: list[ItemLine]


register(LearnNextOut, ExplainerOut, MoatRadarOut, StoryCardsOut, CareerMapOut, ItemLinesOut)


class ReviewSummaryOut(Out):
    summary: str = Field(description="4-6 calm sentences; cite [story_id] for facts")


register(ReviewSummaryOut)


class LearningsOut(Out):
    findings: list[str] = Field(description="what worked / didn't, each with sample size and caution")
    voice_rule_changes: dict[str, str | int | float | bool | list[str]] = {}
    add_banned_phrases: list[str] = []
    best_times: dict[str, list[str]] = {}
    angle_preferences: list[str] = []
    caveats: str = ""


register(LearningsOut)


class AskOut(Out):
    answer: str = Field(description="cite [chunk_id] after every factual sentence")
    insufficient: bool = Field(False, description="true when the chunks do not answer the question")


register(AskOut)


# ---------------- Benchmark labelling (ADR-026) ----------------
# Labels are model judgements used only to measure engines; they never reach product output.
class BenchItemLabel(Out):
    id: str
    relevance: int = Field(ge=0, le=3, description="0 irrelevant, 1 tangential, 2 relevant, 3 must-read")
    ring: Literal["core", "adjacent", "wide", "none"]
    reason: str = Field(description="at most 20 words, concrete")


class BenchLabelBatch(Out):
    labels: list[BenchItemLabel]


class BenchPairLabel(Out):
    id: str
    same_event: bool
    reason: str = Field("", description="at most 20 words")


class BenchPairBatch(Out):
    pairs: list[BenchPairLabel]


class BenchQuestion(Out):
    id: str
    question: str = Field(description="a natural question this item answers, at most 20 words")


class BenchQuestionBatch(Out):
    questions: list[BenchQuestion]


register(BenchLabelBatch, BenchPairBatch, BenchQuestionBatch)
