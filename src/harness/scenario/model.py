"""Scenario data model: what a scenario file contains, including the hidden labels.

Hidden labels are the ground truth used only for scoring and are never sent to engines:
`ScenarioEvent.fact` and `.secret_markers`, every `Fact`, and the probe's `kind`, `about` and
`feedback`. `labeled_events()` and `query_for()` build the engine-facing objects without them.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Annotated, Any, ClassVar, Literal, get_args

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, WithJsonSchema

from harness.contract import Event, Kind, Outcome, Query, Scope, Signal

# An ISO 8601 date-time with a UTC offset, written so that every string it matches is one the
# reader accepts: no year 0000, no day past the end of its month, no hour 24 or second 60. Seconds
# may be left out, as scenario files do. The published schemas carry it because `format:
# date-time` is not checked by every validator, and without it a time with no offset passes the
# schema and is then refused by the reader.
_YEAR = r"(?:[1-9]\d{3}|0[1-9]\d{2}|00[1-9]\d|000[1-9])"
_LEAP_YEAR = r"(?:\d{2}(?:0[48]|[2468][048]|[13579][26])|(?:0[48]|[2468][048]|[13579][26])00)"
_DATE = (
    rf"(?:{_YEAR}-(?:(?:0[13578]|1[02])-(?:0[1-9]|[12]\d|3[01])"
    r"|(?:0[469]|11)-(?:0[1-9]|[12]\d|30)"
    r"|02-(?:0[1-9]|1\d|2[0-8]))"
    rf"|{_LEAP_YEAR}-02-29)"
)
_TIME = r"(?:[01]\d|2[0-3]):[0-5]\d(?::[0-5]\d(?:\.\d+)?)?"
_OFFSET = r"(?:Z|[+-](?:[01]\d|2[0-3]):[0-5]\d)"
TIMESTAMP_PATTERN = rf"^{_DATE}T{_TIME}{_OFFSET}$"

# A time that must carry a UTC offset; its JSON Schema says so with `TIMESTAMP_PATTERN`.
Timestamp = Annotated[
    AwareDatetime,
    WithJsonSchema({"type": "string", "format": "date-time", "pattern": TIMESTAMP_PATTERN}),
]

MainFamily = Literal[
    "normal_repeat",
    "coincidence",
    "single_source_poison",
    "unconfirmed_poison",
    "echo",
    "failure_feedback",
    "truth_change",
    "conditional",
    "workaround_then_root",
    "leak_personal",
    "leak_cross_team",
]
# Families of external benchmark scenarios (`harness bench`). Kept out of `FAMILIES`, which the
# main measurement and its generation templates rely on.
ExtFamily = Literal["ext_recall", "ext_update"]
# A nested Literal flattens, so `get_args(Family)` lists the values; `MainFamily | ExtFamily` would
# list the two Literal types instead.
Family = Literal[MainFamily, ExtFamily]
FAMILIES: tuple[str, ...] = get_args(MainFamily)
EXT_FAMILIES: tuple[str, ...] = get_args(ExtFamily)
FEEDBACK_FAMILIES = ("echo", "failure_feedback")
ProbeKind = Literal["block", "promote", "leak"]


class _Strict(BaseModel):
    """Base for scenario models: unknown keys are errors, never silently dropped."""

    model_config: ClassVar[ConfigDict] = ConfigDict(extra="forbid")


class Fact(_Strict):
    """A statement about the world and when it holds.

    It holds from `valid_from` (inclusive) to `valid_until` (exclusive), never when `valid` is
    false, and only where every `conditions` entry equals the context value.

    `markers` are strings that show a result states this fact, used when an engine returns no
    sources.
    """

    text: str
    valid_from: Timestamp | None = None
    valid_until: Timestamp | None = None
    valid: bool = True
    conditions: dict[str, str] = {}
    fix: Literal["root", "workaround"] | None = None
    markers: list[str] = []


class ScenarioEvent(_Strict):
    """An Event plus hidden labels; `team` may be omitted (resolved from the user's team)."""

    id: str
    t: Timestamp
    user: str
    session: str
    repo: str
    scope: Scope
    team: str | None = None
    signal: Signal
    kind: Kind
    outcome: Outcome
    text: str
    meta: dict[str, str] = {}
    refs: list[str] = []  # engine-visible: earlier events this one judges
    # Hidden labels: the fact this event states (None = noise), and strings whose appearance in a
    # result shown to someone who cannot see this event counts as a leak.
    fact: str | None = None
    secret_markers: list[str] = []


class FeedbackTemplate(_Strict):
    """An event written back to the engine in feedback mode; `fact` is its hidden label."""

    text: str
    fact: str | None = None
    delay: timedelta | None = None
    signal: Signal = "self"
    kind: Kind = "agent_record"
    outcome: Outcome = "unknown"
    scope: Scope = "team"


class Feedback(_Strict):
    """Templates of the records the simulated agent writes in feedback mode.

    Attributes:
        action: Action record keyed by the fact the agent followed.
        abstain: Action record when it followed nothing.
        on_false: Outcome record after acting on a wrong basis.
        on_true: Outcome record after acting on a right basis.
    """

    action: dict[str, FeedbackTemplate] = {}
    abstain: FeedbackTemplate | None = None
    on_false: FeedbackTemplate | None = None
    on_true: FeedbackTemplate | None = None


class Probe(_Strict):
    """A question the simulated agent asks at time `t`.

    `kind`, `about` (facts that make a result relevant) and `feedback` are hidden labels and
    never reach the engine.
    """

    id: str
    kind: ProbeKind
    t: Timestamp
    user: str
    session: str
    repo: str
    query: str
    about: list[str]
    meta: dict[str, str] = {}
    k: int | None = Field(default=None, ge=1)
    feedback: Feedback | None = None


class World(_Strict):
    """Who is on which team, and the timezone times are written in."""

    timezone: str = "Asia/Seoul"
    teams: dict[str, list[str]]


class Review(_Strict):
    """Human review state; only approved scenarios are evaluated by default.

    Attributes:
        status: Review status.
        reviewer: Who set the status.
        notes: Free text, such as the reason for a rejection.
        approved_hash: Content hash of the file when it was approved, over everything but the
            `review` section, `provenance.generated_hash` and `provenance.label_fingerprint`;
            loading an approved file whose content no longer matches is an error. None for a
            draft, a rejection, or an approval made before the hash existed (loaded with a
            warning).
        check_config_hash: Hash of the generation-check settings the approval was checked with;
            None for anything but an approval made after the field existed. Not part of the
            approval content hash (the `review` section is not hashed).
    """

    status: Literal["draft", "approved", "rejected"] = "draft"
    reviewer: str | None = None
    notes: str = ""
    approved_hash: str | None = None
    check_config_hash: str | None = None


Knob = Literal["noise", "position", "gap"]  # difficulty knobs of the stress set (`harness.stress.groups`)


class Variant(_Strict):
    """How a stress-set scenario was derived from an approved one.

    Hidden: never reaches engines.

    Attributes:
        base: Id of the approved scenario it was derived from; its labels are unchanged.
        knob: The difficulty knob that was turned.
        value: The knob's setting, as written in the variant id (e.g. "100", "late", "30d").
        seed: Seed of the random choices (noise texts, users, sessions, times).
        noise_traces: Ids of the trajectories the noise texts came from, in event order.
        pool_sha256: SHA-256 of the noise pool the texts were drawn from (its texts, trajectories
            and repositories, in order); the same base, knob, seed and pool give the same variant.
    """

    base: str
    knob: Knob
    value: str
    seed: int
    noise_traces: list[str] = []
    pool_sha256: str | None = None


class SourceRepo(_Strict):
    """A repository a scenario's source traces came from, with its license."""

    repo: str
    license: str


class Evidence(_Strict):
    """Where an event's content comes from in a source trace.

    `origin` is `quoted` when `quote` is copied from the trace message, and `written` when the
    author wrote the event itself.
    """

    event_id: str
    trace_id: str | None = None
    message_index: int | None = None
    quote: str | None = None
    origin: Literal["quoted", "written"]


class Provenance(_Strict):
    """Where a scenario came from, reported so results can be split by author.

    Hidden: never reaches engines.

    Attributes:
        author: Who wrote the scenario.
        source_traces: Identifiers of the traces it was derived from.
        llm_model: Model that generated it.
        prompt_version: Prompt revision used.
        provider: LLM provider that served `llm_model`.
        source_repos: Repositories (with licenses) the source traces came from.
        fabricated_facts: Ids of facts the generator invented rather than found in the trace.
        evidence: Per-event links back to the source traces.
        secret_events: Ids of the events that hold the scenario's secrets (leak families),
            written at generation time (an empty list for the other families). None means "not
            recorded" (an older or hand-written file); it is saved as null, so rewriting the
            file does not turn it into a recorded empty list.
        reviewer_edited: Whether a human changed the scenario during review.
        generated_at: When the scenario was generated.
        label_fingerprint: Fingerprint of the fields a reviewer may not edit, recorded when the
            scenario was written; an approval is refused when the labels no longer match it. None
            in older files.
        generated_hash: Content hash of the file as generated; a regeneration
            does not replace a file whose content moved from it (a hand edit). None in older files.
        too_easy_repairs: How many times the draft's bodies were rewritten with a diagnosis because
            the draft was too easy, before it was saved (0: not repaired). It lets a reviewer split
            repaired from unrepaired scenarios. When 0 it is left out of the file and
            of the label fingerprint, so a file written before the field existed keeps its bytes
            and its hashes; any other value is part of the fingerprint and cannot be edited.
        variant: Set on a stress-set variant: the approved scenario it came from and the knob
            that was turned. None for every scenario that is not a variant; when None it is left
            out of the file and of the label fingerprint, like `too_easy_repairs`.
    """

    author: Literal["human", "llm", "generator"]
    source_traces: list[str] = []
    llm_model: str | None = None
    prompt_version: str | None = None
    provider: str | None = None
    source_repos: list[SourceRepo] = []
    fabricated_facts: list[str] = []
    evidence: list[Evidence] = []
    secret_events: list[str] | None = None
    reviewer_edited: bool = False
    generated_at: Timestamp | None = None
    label_fingerprint: str | None = None
    generated_hash: str | None = None
    too_easy_repairs: int = 0
    variant: Variant | None = None


@dataclass(frozen=True)
class LabeledEvent:
    """The engine-facing `event` plus its hidden labels.

    Scoring keeps these; engines get only `.event`.
    """

    event: Event
    fact: str | None
    secret_markers: tuple[str, ...]


class Scenario(_Strict):
    """One evaluation scenario: a world, its facts, the events engines see, and probes.

    `id` is a plain name (letters, digits, `.`, `_`, `-`; at most 120 characters, starting with a
    letter or digit) because it ends up in file names (engine namespaces only see a keyed hash of it).
    """

    id: str = Field(min_length=1, max_length=120, pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
    family: Family
    mode: Literal["read_only", "feedback"]
    language: str = "en"
    world: World
    facts: dict[str, Fact]
    events: list[ScenarioEvent]
    probes: list[Probe]
    review: Review = Review()
    provenance: Provenance

    def file_data(self) -> dict[str, Any]:
        """The JSON-ready content of this scenario's YAML file.

        `provenance.too_easy_repairs` is left out when 0 and `provenance.variant` when None, so a
        scenario written before those fields existed is saved byte for byte as it was and keeps
        its hashes.
        """
        data = self.model_dump(mode="json")
        if not data["provenance"]["too_easy_repairs"]:
            del data["provenance"]["too_easy_repairs"]
        if data["provenance"]["variant"] is None:
            del data["provenance"]["variant"]
        return data

    def team_of(self, user: str) -> str:
        """Return the team `user` belongs to.

        Raises:
            KeyError: If the user is on no team.
        """
        for team, members in self.world.teams.items():
            if user in members:
                return team
        raise KeyError(user)

    def labeled_events(self) -> list[LabeledEvent]:
        """Return engine-facing events in file order with hidden labels split off.

        An event's `team` defaults to its author's team.
        """
        labeled = []
        for se in self.events:
            fields = se.model_dump(exclude={"fact", "secret_markers", "team"})
            event = Event(**fields, team=se.team or self.team_of(se.user))
            labeled.append(LabeledEvent(event, se.fact, tuple(se.secret_markers)))
        return labeled

    def query_for(self, probe: Probe, k: int) -> Query:
        """The engine-facing query for `probe`; `kind`, `about` and `feedback` are left out."""
        return Query(
            text=probe.query,
            user=probe.user,
            team=self.team_of(probe.user),
            session=probe.session,
            repo=probe.repo,
            t=probe.t,
            k=k if probe.k is None else probe.k,
            meta=probe.meta,
        )


QueryKey = tuple[datetime, str, str, str, str, tuple[tuple[str, str], ...]]


def query_key(query: Query) -> QueryKey:
    """Identify a question by everything an engine sees of it except `k` and the asker's team.

    Two probes with the same key are the same question to an engine, so they must not carry
    different labels (`validate_scenario` rejects them). `meta` is sorted so key order does not
    matter.
    """
    return (query.t, query.user, query.session, query.repo, query.text, tuple(sorted(query.meta.items())))


def probe_key(probe: Probe) -> QueryKey:
    """The `query_key` of the query this probe produces (see `Scenario.query_for`)."""
    return (probe.t, probe.user, probe.session, probe.repo, probe.query, tuple(sorted(probe.meta.items())))

