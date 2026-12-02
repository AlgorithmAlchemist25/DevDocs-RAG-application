"""
Preference presets shown in the UI dropdown.

Each preset carries two kinds of information:

1. `style_instructions`: free text that is injected into the prompts
   (the "voice" of the notes).
2. Structural knobs (`code_policy`, `diagram_policy`, `max_callouts`, section
   length, and how many takeaways / terms / questions to produce). These are
   turned into explicit rules in the prompts, so the preference changes the
   *shape* of the document and not only its tone.

To add a new option, append one PreferenceOption to PREFERENCES. The API and
the frontend dropdown pick it up automatically.
"""

from dataclasses import dataclass

DEFAULT_PREFERENCE = "balanced"


@dataclass(frozen=True)
class PreferenceOption:
    id: str
    label: str
    description: str                 # shown under the dropdown
    style_instructions: str          # injected into the prompts
    section_length: str              # prose budget per section
    code_policy: str                 # "avoid" | "auto" | "prefer"
    diagram_policy: str              # "avoid" | "auto" | "prefer"
    max_callouts: int                # highlighted boxes per section
    n_takeaways: int                 # key takeaways at the end
    n_terms: int                     # rows in the revision sheet
    n_questions: int                 # practice / interview questions


PREFERENCES: tuple[PreferenceOption, ...] = (
    PreferenceOption(
        id="balanced",
        label="Balanced notes",
        description="A well-rounded mix of theory, examples, code and diagrams.",
        style_instructions=(
            "Explain each idea clearly, then reinforce it with an example, code or a "
            "diagram whenever the lecture provides one. Keep a steady balance between "
            "concepts and practice."
        ),
        section_length="roughly 200-300 words of prose per section (code and diagrams are extra)",
        code_policy="auto",
        diagram_policy="auto",
        max_callouts=2,
        n_takeaways=6,
        n_terms=8,
        n_questions=6,
    ),
    PreferenceOption(
        id="theory_heavy",
        label="Theory heavy",
        description="Deep conceptual explanations: definitions, reasoning and the 'why'.",
        style_instructions=(
            "Prioritise understanding. Give precise definitions, explain WHY things work "
            "the way they do, connect concepts to each other, and state assumptions and "
            "trade-offs. Use code only as a short illustration."
        ),
        section_length="roughly 300-450 words of prose per section",
        code_policy="auto",
        diagram_policy="auto",
        max_callouts=3,
        n_takeaways=6,
        n_terms=10,
        n_questions=6,
    ),
    PreferenceOption(
        id="code_heavy",
        label="Code heavy",
        description="Implementation first: code listings with short explanations around them.",
        style_instructions=(
            "Treat the notes as a coding walkthrough. Lead with code, explain what each "
            "important line or step does, and keep theory to what is needed to understand "
            "the code. Show typical usage."
        ),
        section_length="roughly 120-200 words of prose per section, plus code",
        code_policy="prefer",
        diagram_policy="auto",
        max_callouts=2,
        n_takeaways=5,
        n_terms=8,
        n_questions=4,
    ),
    PreferenceOption(
        id="practical_examples",
        label="Practical examples",
        description="Real-world use cases and worked, step-by-step examples.",
        style_instructions=(
            "Anchor every concept in a concrete example or use case from the lecture. "
            "Walk through examples step by step, say where the idea is used in practice, "
            "and point out how a student would apply it."
        ),
        section_length="roughly 200-300 words of prose per section",
        code_policy="auto",
        diagram_policy="auto",
        max_callouts=3,
        n_takeaways=6,
        n_terms=8,
        n_questions=5,
    ),
    PreferenceOption(
        id="revision_only",
        label="Quick revision",
        description="Condensed notes for last-minute revision: key points only.",
        style_instructions=(
            "Write compact revision notes. Keep only the essentials: definitions, key "
            "points, steps and rules of thumb. Prefer bullets and small tables over long "
            "paragraphs. Skip background stories and repeated explanations."
        ),
        section_length="at most 90-140 words of prose per section; prefer bullets",
        code_policy="auto",
        diagram_policy="auto",
        max_callouts=1,
        n_takeaways=8,
        n_terms=12,
        n_questions=4,
    ),
    PreferenceOption(
        id="exam_prep",
        label="Exam & interview prep",
        description="Likely questions, definitions, comparisons and common mistakes.",
        style_instructions=(
            "Write for exam and interview preparation. Highlight definitions that are "
            "usually asked, comparisons (use tables), common mistakes and misconceptions, "
            "and what an examiner or interviewer would expect in an answer."
        ),
        section_length="roughly 150-250 words of prose per section",
        code_policy="auto",
        diagram_policy="auto",
        max_callouts=3,
        n_takeaways=8,
        n_terms=12,
        n_questions=10,
    ),
    PreferenceOption(
        id="beginner_friendly",
        label="Beginner friendly",
        description="Plain language, analogies and jargon explained from scratch.",
        style_instructions=(
            "Assume the student is new to the topic. Use plain language, define every "
            "technical term the first time it appears, use simple analogies, and build up "
            "step by step from basics to the lecture's main idea."
        ),
        section_length="roughly 250-350 words of prose per section",
        code_policy="auto",
        diagram_policy="prefer",
        max_callouts=3,
        n_takeaways=6,
        n_terms=10,
        n_questions=5,
    ),
    PreferenceOption(
        id="cheat_sheet",
        label="Cheat sheet",
        description="Ultra-dense one-glance reference: tables, short snippets, no fluff.",
        style_instructions=(
            "Write a quick-reference cheat sheet. Use tables, short bullet points and "
            "tiny code snippets. No introductions, no storytelling, no long paragraphs: "
            "every line should be something a student can look up in seconds."
        ),
        section_length="at most 60-100 words of prose per section; rely on bullets and tables",
        code_policy="auto",
        diagram_policy="avoid",
        max_callouts=0,
        n_takeaways=5,
        n_terms=15,
        n_questions=0,
    ),
)

_BY_ID = {option.id: option for option in PREFERENCES}


def get_option(preference_id: str | None) -> PreferenceOption:
    """Look up a preset by id. Raises ValueError (listing valid ids) if unknown."""
    key = (preference_id or DEFAULT_PREFERENCE).strip().lower()
    try:
        return _BY_ID[key]
    except KeyError:
        raise ValueError(
            f"Unknown preference '{preference_id}'. "
            f"Choose one of: {', '.join(_BY_ID)}."
        ) from None


def list_options() -> list[dict]:
    """What the frontend needs to build the dropdown."""
    return [
        {"id": o.id, "label": o.label, "description": o.description}
        for o in PREFERENCES
    ]
