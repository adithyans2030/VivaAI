"""Bloom's taxonomy levels and discipline (school) conventions for viva questions.

The examiner asks each question at one Bloom's level (1 Remember ... 6 Create). The level climbs
after a strong answer and drops after a weak one, so a viva finds the highest level a student can
work at. Each school asks questions at a given level in its own way: an IRAC fact pattern in Law, a
clinical vignette in Psychology, a worked figure in Commerce. The guides below are written for a
spoken viva, not a written exam: nothing that needs a sketch, a calculator or code typed out.
"""

from typing import Any, Dict, List, Optional, Sequence, Tuple

from pydantic import BaseModel

MIN_LEVEL = 1
MAX_LEVEL = 6
# The first graded question starts here: L1 recall is kept for students who are struggling.
START_LEVEL = 2
# Score of the last answer (0-10) that moves the ladder up, or down.
CLIMB_AT = 7.0
DROP_BELOW = 4.5


class BloomLevel(BaseModel):
    level: int
    name: str
    verbs: str
    # What a question at this level asks of the candidate, for the examiner.
    demand: str
    # What a good answer at this level does, for the grader.
    good_answer: str
    # Question formats that suit the level; question_type is drawn from these.
    question_types: Dict[str, int]
    max_words: int
    max_sentences: int


BLOOM_LEVELS: Dict[int, BloomLevel] = {
    1: BloomLevel(
        level=1,
        name="Remember",
        verbs="recall, name, state, identify",
        demand="Recall one specific fact, term, rule, provision or formula from the material.",
        good_answer="States the fact, term or rule accurately. Explanation is not required.",
        question_types={"conceptual": 1},
        max_words=40,
        max_sentences=2,
    ),
    2: BloomLevel(
        level=2,
        name="Understand",
        verbs="explain, summarise, interpret, give an example",
        demand="Explain an idea in the candidate's own words: what it means and why it is so.",
        good_answer="Explains the idea correctly in its own words, with the reason behind it or an example.",
        question_types={"conceptual": 3, "why": 2},
        max_words=40,
        max_sentences=2,
    ),
    3: BloomLevel(
        level=3,
        name="Apply",
        verbs="apply, calculate, solve, use, demonstrate",
        demand="Use a concept, rule or method from the material on a small, concrete case.",
        good_answer="Picks the right concept or rule and carries it through the case to a correct result.",
        question_types={"application": 3, "what_if": 1},
        max_words=50,
        max_sentences=3,
    ),
    4: BloomLevel(
        level=4,
        name="Analyze",
        verbs="analyse, compare, distinguish, examine, trace",
        demand="Break a situation into parts: causes, assumptions, relationships or differences.",
        good_answer="Separates the parts, shows how they relate, and explains why the situation turns out as it does.",
        question_types={"compare_contrast": 2, "why": 2, "what_if": 2},
        max_words=70,
        max_sentences=4,
    ),
    5: BloomLevel(
        level=5,
        name="Evaluate",
        verbs="judge, critique, justify, defend, assess",
        demand="Judge a claim, decision or approach against clear criteria and defend the verdict.",
        good_answer="Reaches a clear verdict, names the criteria used, and weighs evidence on both sides.",
        question_types={"evaluate": 1},
        max_words=70,
        max_sentences=4,
    ),
    6: BloomLevel(
        level=6,
        name="Create",
        verbs="design, propose, formulate, plan, construct",
        demand="Put ideas together into something new: a design, plan, argument or solution, outlined aloud.",
        good_answer="Proposes a coherent, workable outline and explains the key decisions behind it.",
        question_types={"create": 1},
        max_words=70,
        max_sentences=4,
    ),
}

# How each level is framed. One is chosen at random per question: the level says what is tested,
# the framing says how it is asked.
ANGLES_BY_LEVEL: Dict[int, List[str]] = {
    1: [
        "Ask for one specific fact, term or rule from the material, in the candidate's own words.",
        "Describe a concept from the material briefly and ask the candidate to name it.",
        "Ask the candidate to state one specific principle, provision, formula or step from the material.",
    ],
    2: [
        "Ask the candidate to explain the idea to a first-year student, without jargon.",
        "Start from a common misconception and ask the candidate to correct it.",
        "Ask for the reasoning behind one specific detail in the material, not a definition.",
        "Ask the candidate to justify why this idea exists at all: what problem does it solve?",
        "Ask how this idea connects to another concept from the same course material.",
    ],
    3: [
        "Frame it around a short, concrete real-world scenario the candidate has to reason about.",
        "Ask the candidate to walk through a small worked example step by step.",
        "Ask the candidate to predict an outcome in a stated case and justify the prediction.",
    ],
    4: [
        "Ask what would go wrong, or change, if one key assumption or condition did not hold.",
        "Ask the candidate to compare two closely related ideas from the material.",
        "Pose a brief troubleshooting or diagnostic situation and ask how the candidate would work it out.",
        "Ask about a trade-off: what is gained, what is lost, and when each choice is right.",
    ],
    5: [
        "Present a short claim, decision or position and ask the candidate to judge it and defend the verdict.",
        "Ask the candidate to choose between two approaches for a stated situation and justify the choice.",
        "Ask for the strongest criticism of an idea from the material, and whether it holds up.",
    ],
    6: [
        "Ask the candidate to outline how they would design or structure something new that uses the idea.",
        "Ask the candidate to propose a solution to a short, realistic problem and explain the key decisions.",
        "Ask the candidate to combine two ideas from the material into a new plan, model or approach.",
    ],
}


class Discipline(BaseModel):
    key: str
    label: str
    # How assessments in this school usually look, adapted for a spoken viva.
    style: str
    # How a question at a level looks in this school (levels without an entry use the generic demand).
    patterns: Dict[int, str]
    # What the examiner must not do for this school.
    avoid: str


DEFAULT_DISCIPLINE = "general"

DISCIPLINES: Dict[str, Discipline] = {
    "general": Discipline(
        key="general",
        label="General",
        style="Follow the conventions of the subject itself, judging from the course material.",
        patterns={},
        avoid="Jargon from fields the course material does not cover.",
    ),
    "sciences_engineering": Discipline(
        key="sciences_engineering",
        label="Sciences & Engineering",
        style=(
            "Small worked numerical cases, tracing an algorithm or a piece of logic, derivation steps, "
            "system design and lab troubleshooting."
        ),
        patterns={
            3: "Run an algorithm, calculation, reaction or short piece of logic on a tiny input the candidate can work through aloud.",
            4: "Trace why a system, circuit, reaction or algorithm behaves as it does, or compare two methods on a stated case.",
            5: "Critique a design or model trade-off under a stated constraint such as latency, cost, accuracy or safety.",
            6: "Outline a design for a system, experiment or architecture that meets stated requirements.",
        },
        avoid=(
            "Business or legal framing unless the course covers it. Never ask the candidate to write code "
            "character by character or to work with numbers that need a calculator: ask them to describe the logic aloud."
        ),
    ),
    "commerce_management": Discipline(
        key="commerce_management",
        label="Commerce & Management",
        style=(
            "Short Indian business scenarios, accounting and tax treatment, simple financial figures, "
            "and management frameworks."
        ),
        patterns={
            3: "Compute a simple figure (a tax liability, ratio or return) or apply a framework such as Porter's Five Forces to a stated firm.",
            4: "Analyse a short business situation: its causes, its drivers, or its effect on the statements or stakeholders.",
            5: "Judge a business decision such as an acquisition, pricing change or financing choice, against stated criteria.",
            6: "Outline a strategy, plan or policy for a firm in a stated situation, such as a go-to-market plan.",
        },
        avoid="Coding questions, legal doctrine beyond what the course covers, and figures that need a calculator.",
    ),
    "law": Discipline(
        key="law",
        label="Law",
        style=(
            "Short hypothetical fact patterns answered in IRAC form (issue, rule, application, conclusion), "
            "using the statutes, constitutional articles and precedents in the material."
        ),
        patterns={
            3: "Give a two- or three-sentence fact pattern and ask which provision or rule from the material applies, and how.",
            4: "Ask the candidate to spot the legal issues in a short fact pattern, or to distinguish two precedents or provisions.",
            5: "Ask the candidate to critique a judgment or legal position from the material and say whether it was rightly decided.",
            6: "Ask the candidate to outline, aloud, the structure and key terms of a clause, provision or argument for a stated situation.",
        },
        avoid=(
            "Business jargon and numerical exercises unless the course is on taxation or corporate law. Cite only "
            "provisions named in the material, and never ask the candidate to recite section numbers from memory."
        ),
    ),
    "social_sciences_humanities": Discipline(
        key="social_sciences_humanities",
        label="Social Sciences & Humanities",
        style=(
            "Theoretical critique, short case vignettes (clinical, social or policy), textual interpretation "
            "and economic reasoning."
        ),
        patterns={
            3: "Apply a theory, criteria set (such as DSM-5 criteria) or simple formula (such as elasticity) to a short vignette or passage.",
            4: "Analyse a vignette, policy or passage: its assumptions, causes, or competing readings.",
            5: "Evaluate a policy outcome, theory or interpretation against evidence.",
            6: "Outline a research design, intervention or argument for a stated question.",
        },
        avoid=(
            "Business or coding jargon. Where the field admits several readings, do not expect one correct "
            "interpretation: a well-reasoned position is a good answer."
        ),
    ),
    "architecture_education": Discipline(
        key="architecture_education",
        label="Architecture & Education",
        style="Design briefs, site and user considerations, lesson plans and classroom scenarios.",
        patterns={
            3: "Adapt a method or principle from the material to a stated classroom, learner group or site.",
            4: "Analyse why a design or a lesson works, or fails, for the people who use it.",
            5: "Evaluate a curriculum, design or teaching approach against stated criteria such as inclusion, sustainability or cost.",
            6: "Outline a design for a space, or a lesson plan for a stated group of learners.",
        },
        avoid="Anything that needs a drawing or sketch: the answer is spoken.",
    ),
}

# Rubric weights (correctness, completeness, clarity, depth) by level. Recall is marked mostly on
# accuracy; judging and creating mostly on the depth of reasoning.
GRADING_WEIGHTS: Dict[Optional[int], Tuple[float, float, float, float]] = {
    None: (0.40, 0.25, 0.15, 0.20),
    1: (0.55, 0.30, 0.10, 0.05),
    2: (0.45, 0.25, 0.15, 0.15),
    3: (0.40, 0.25, 0.15, 0.20),
    4: (0.35, 0.20, 0.15, 0.30),
    5: (0.30, 0.15, 0.15, 0.40),
    6: (0.25, 0.20, 0.15, 0.40),
}


def clamp_level(level: int, lowest: int = MIN_LEVEL, highest: int = MAX_LEVEL) -> int:
    """level kept within lowest..highest, which are themselves kept within 1..6."""
    lowest, highest = max(MIN_LEVEL, lowest), min(MAX_LEVEL, highest)
    if lowest > highest:
        lowest = highest
    return max(lowest, min(highest, int(level)))


def level_label(level: Optional[int]) -> str:
    """'L4 Analyze', or '' for a turn with no level (warm-up, or a viva from before levels existed)."""
    if level is None or level not in BLOOM_LEVELS:
        return ""
    return f"L{level} {BLOOM_LEVELS[level].name}"


def get_discipline(key: Optional[str]) -> Discipline:
    return DISCIPLINES.get(key or DEFAULT_DISCIPLINE, DISCIPLINES[DEFAULT_DISCIPLINE])


def next_level(
    history: Sequence[Tuple[Optional[int], Optional[float]]],
    lowest: int = MIN_LEVEL,
    highest: int = MAX_LEVEL,
) -> int:
    """The level of the next question, from the (level, score) of the questions asked so far.

    Only questions that have a level count (not the warm-up). With none yet, start at START_LEVEL.
    Otherwise move from the last question's level: up after a strong answer, down after a weak
    one, and stay after a middling answer or one that could not be graded. The result always lies
    in the subject's range lowest..highest, set by the teacher (1..6 when not set).
    """
    leveled = [(lvl, score) for lvl, score in history if lvl is not None]
    if not leveled:
        return clamp_level(START_LEVEL, lowest, highest)
    level, score = leveled[-1]
    if score is not None and score >= CLIMB_AT:
        level += 1
    elif score is not None and score < DROP_BELOW:
        level -= 1
    return clamp_level(level, lowest, highest)


def grading_weights(level: Optional[int]) -> Tuple[float, float, float, float]:
    return GRADING_WEIGHTS.get(level, GRADING_WEIGHTS[None])


def bloom_breakdown(turns: Sequence[Tuple[Optional[int], Optional[float]]]) -> List[Dict[str, Any]]:
    """Per-level count and average score of graded questions, lowest level first."""
    by_level: Dict[int, List[float]] = {}
    for level, score in turns:
        if level is None or score is None:
            continue
        by_level.setdefault(level, []).append(score)
    return [
        {
            "level": level,
            "label": level_label(level),
            "questions": len(scores),
            "average_score": round(sum(scores) / len(scores), 2),
        }
        for level, scores in sorted(by_level.items())
    ]
