"""The read-back planner (issue #172, PR 1 of 2): a model reads a question the offline path cannot answer into one semantic
query, a clarifying question with two or three candidate readings, or a refusal naming what the model lacks. It never writes
SQL or a figure. Code checks what it returns (`semantic.validate`, the shift and window rules below), the compiler and the
store compute every number, and the answer's address is the query, so a reload, a shared link or the back button replays it
offline with no model call.

The planner is reached only when the offline path refuses a question (`agent.route` raises): the offline router and the
semantic parser stay the fast path, and their answers never change. Then, in order:

1. A question equal to a confirmed verified example (`examples.json`, `reviewed_by: owner`) answers from that example's own
   plan, with no call.
2. A reading already made for the same question, page and model is answered from the cache: (normalized question, page
   context, model, examples hash).
3. With no model (no server key, the switch off, or the provider down) the offline refusal stands, with the parser's reason.
4. Otherwise the model gets the semantic model (measures, dimensions, synonyms, the values the records hold, and the defaults
   block with each rule's ruling), the nearest verified examples and the page, and replies with one JSON object. A reply the
   code refuses gets one retry carrying the reason; a second refusal is the visitor's refusal, naming the field the reply got
   wrong and the model's choices for it, never the reply's own words (`Unread.public`). A reading the code itself cannot check
   or give an address is the offline refusal, as a client error is.

Bounds: one question is one round with one budget. At most `MAX_CALLS` model calls per question, `MAX_REPLY_BYTES` per reply
and `MAX_PROMPT_BYTES` per prompt; every call of a question goes through one round of the provider adapter (`AdapterRound`: one
`AnthropicAnalyst`, so its call cap and its seconds hold for the question, not per call), at temperature 0, with its byte and
budget limits. Any error from the client is the offline refusal, and the log names its type, never its text. The server key
only: the client is built by the server from its environment, and public mode never takes a visitor key.

The owner's no-window default (2026-11-28, issue #172 comment 7241333050, the model's `no_window_planner` rule): a question
that names no window reads as the previous Monday-to-Friday week, all shifts, with each shift broken out beside the total. A
window the question names, or a page on Week, Month or the 4-4-5 period, wins; a shift the question names wins ("this shift"
and "my shift" take the page's). The Read as line states the default (`default=window` in the address). The offline path does
not apply it yet: on the golden page it would change 72 golden first lines, which is the owner's call (comment 7260143142).
"""
from collections import OrderedDict
from copy import deepcopy
from datetime import date
import hashlib
import json
import logging
import re
import threading

from . import agent, semantic

LOG = logging.getLogger(__name__)

MAX_CALLS = 2                 # one reading and one retry with the validator's reason
MAX_REPLY_BYTES = 6000        # a reply is one small JSON object: a query, a clarifying question with its readings, or a refusal
MAX_PROMPT_BYTES = 60000      # the semantic model, the nearest examples and the page, under the adapter's request limit
MAX_TEXT = 300                # the characters of a refusal or a clarifying question shown to a visitor
EXAMPLES_SHOWN = 3            # the nearest verified examples the model reads
VALUES_SHOWN = 40             # the values of a categorical dimension the model reads, as the records hold them
CACHE_KEPT = 256
QUERY_FIELDS = ('measure', 'group_by', 'filters', 'window', 'shift', 'compare', 'order', 'limit', 'share')
REPLY_KINDS = ('query', 'clarify', 'refuse')
# SQL in a reply: a statement keyword and its object, or a statement separator. The model writes plans, never SQL.
SQL = re.compile(r'\b(?:select|insert|update|delete|drop|create|alter|attach|copy|pragma|with)\b[^"]*\b(?:from|into|table|database|as)\b|;',
                 re.I)
DEFAULT_RULE = 'no_window_planner'
# The month names that are common words ("which reasons may matter most", "march"): they count as a month only in a date context.
# Every other month's name counts wherever it is said ("September's", "this September", "September top reasons").
COMMON_WORD_MONTHS = ('may', 'march')
PLAIN_MONTHS = '(' + '|'.join(m for m in agent.MONTH_NAMES if m not in COMMON_WORD_MONTHS) + ')'
SHORT_MONTHS = r'(?:jan|feb|mar|apr|jun|jul|aug|sept?|oct|nov|dec)\.?'
# A day of the month with its month ("8 September", "the 8th of May", "September 8", "Sept 8"): a window said, which the check
# leaves unplaced (the coordinator's round 1 on PR #192, item 1), never the whole month. Before "may" or "march" a number needs its
# ordinal or "of" ("the 3rd of May"), so "which 3 may matter most" names no day; an ordinal before "shift" is the shift ("may the 2nd
# shift", "September 2nd shift"), never a day.
MONTH_DAY = (rf"\b\d{{1,2}}(?:st|nd|rd|th)?\s+(?:of\s+)?{PLAIN_MONTHS}\b|\b\d{{1,2}}(?:(?:st|nd|rd|th)\s+(?:of\s+)?|\s+of\s+)(?:may|march)\b"
             rf"|\b{agent.MONTH_WORDS}\s+(?:the\s+)?\d{{1,2}}(?:st|nd|rd|th)?\b(?!\s+shifts?\b)"
             rf"|\b{SHORT_MONTHS}\s+\d{{1,2}}(?:st|nd|rd|th)?\b(?!\s+shifts?\b)|\b\d{{1,2}}(?:st|nd|rd|th)?\s+(?:of\s+)?{SHORT_MONTHS}(?!\w)")
# A month said (item 1): a month's name in a date context, a preposition of time before it ("in May", "for May", "during the month of
# May", "last May", "mid May"), a year after it ("May 2026") or its possessive ("May's"), or any other month's name wherever it is said
MONTH_SAID = (rf"\b(?:in|for|during|over|across|through|throughout|from|until|till|of|last|previous|prior|early|mid|late)[\s-]+"
              rf"(?:all\s+of\s+)?(?:the\s+month\s+of\s+)?{agent.MONTH_WORDS}\b|\b{agent.MONTH_WORDS}(?:\s+(?:19|20)\d\d\b|['’]s\b)"
              rf"|\b{PLAIN_MONTHS}\b")
# A part of a month ("mid September", "late August", "the end of August", "the first half of September"): a window said, left unplaced
PART_OF_MONTH = (rf"\b(?:end|start|beginning|middle|mid|early|late|(?:first|second)\s+half)(?:\s+of)?[\s-]+(?:the\s+month\s+of\s+)?"
                 rf"{agent.MONTH_WORDS}\b")
# ---- Date-like words (the coordinator's round 2 on PR #192, item 4). Lists of phrasings kept leaking, so the check reads word
# classes, not phrasings: a phrase that names a window in English is built from a unit of time after a determiner ("the past
# fortnight", "last weekend", "over the weekend", "the shutdown week", "the day before yesterday"), a calendar name (a weekday, a
# month, a season), a date anchor ("yesterday", "ago", "year to date", "period-to-date", "month end", "Q3", "FY26") or a number in a
# date's shape ("9/8", "on 9-8", "on the 8th", "2026", "week 37"). Any one of them is a window said: the question names a window, so
# a null window goes back, and "the question names no window" is never said. One rule keeps words with a second sense to their date
# sense: a time word names a window only when it heads its phrase. A noun after it makes it a modifier, never a window: "the night
# crew", "the day shift", "the 2nd and 3rd shift", "stops of 5-10 minutes"; only the end, a stop, a possessive, a function word or
# another date word may follow "the" with a unit, an ordinal or a number range (`HEADS`). A unit after "by" or "per" is a split ("downtime by
# day"); a plural unit after a bare "the" is a set the question ranks ("the days with the most stops", "which of the production
# days"), as a superlative before a unit ranks it ("the worst day"); "quarter" before "of" is a share ("a quarter of the stops");
# "since" and "until" are no date by themselves ("since the knife change"), only the date after them is; a bare number is a count.
# `window_named` then places a window only when every date-like word lies inside the words it placed, and no word that takes a part
# of a window, an offset from it or its extent stands right before them (`PART_BEFORE`): "the day before yesterday" is not
# yesterday, "the end of last month" is not last month, "since June" is not June; each is left to the model.
CALENDAR_UNITS = r"(?:days?|nights?|mornings?|afternoons?|evenings?|weekends?|weeks?|fortnights?|months?|years?|yrs?|periods?)"
SINGULAR_UNITS = r"(?:day|night|morning|afternoon|evening|weekend|week|fortnight|month|year|yr|period)"
QUARTER = r"(?:quarters?|qtrs?)"   # a unit of time, or a share before "of" ("a quarter of the stops", but "the first quarter of 2026")
CLOCK_UNITS = r"(?:hours?|hrs?)"   # "hours" is also a measure's unit ("the hours lost"): a window only after last, past, previous or next
SEASONS = r"(?:summer|winter|spring|fall|autumn)"   # "fall" and "spring" are verbs and parts too: a season only after a determiner of time
WEEKDAY_NAMES = r"(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday)"
STRONG_DETERMINER = r"(?:this|that|these|those|last|past|previous|prior|next|coming|current|recent|few|several|couple(?:\s+of)?)"
TIME_DETERMINER = r"(?:last|past|previous|prior|next|coming|current|recent)"   # a word of time itself: "last shutdown week stops"
# "this" and "that" take a unit as a time expression ("this week stops"); "these", "those", "several" and "few" are also plain
# determiners ("those night crews", "several days late"), and "that" a pronoun ("the stops that took two days"), so with them a unit
# names a window only heading its phrase, after a closed modifier
PLAIN_DETERMINER = r"(?:these|those|several|few|couple(?:\s+of)?)"
CLOSED_MODIFIER = (r"(?:\d{1,3}|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|fifteen|twenty|thirty|few|several|couple(?:\s+of)?|"
                   r"dozen|production|calendar|working|work|business|accounting|fiscal|4-4-5|full|whole|entire|first|second|third|fourth|"
                   r"final|other|past|last|coming|shutdown|holiday|outage|maintenance|pm|christmas|thanksgiving)")
NUMBER_WORD = r"(?:\d{1,3}|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|fifteen|twenty|thirty|few|several|couple(?:\s+of)?|dozen)"
# a word between the determiner and the unit: a number, or any word but a function word, a superlative (a ranking: "the worst day") or
# a word of a split ("the stops per day")
UNIT_MODIFIER = (rf"(?:{NUMBER_WORD}|(?!(?:per|by|each|every|a|an|of|in|on|at|for|with|and|or|to|the|which|what|how|many|most|least|top|"
                 rf"bottom|worst|best|same|\w+est|this|that|these|those|last|past|previous|prior|next|{CALENDAR_UNITS}|{SEASONS}|"
                 rf"{WEEKDAY_NAMES}|{agent.MONTH_WORDS[1:-1]})\b)[a-z0-9][a-z0-9'’-]*)")
ORDINAL_WORDS = (r"(?:first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|eleventh|twelfth|thirteenth|fourteenth|fifteenth|"
                 r"sixteenth|seventeenth|eighteenth|nineteenth|twentieth|twenty[\s-]+(?:first|second|third|fourth|fifth|sixth|seventh|eighth|ninth)|"
                 r"thirtieth|thirty[\s-]+first)")
DAY_ORDINAL = rf"(?:(?:0?[1-9]|[12]\d|3[01])(?:st|nd|rd|th)|{ORDINAL_WORDS})"
WEEKDAYS = rf"\b{WEEKDAY_NAMES}s?\b|\b(?:mon|tues?|wed|thu|thur|thurs|fri)\b"   # "sat" and "sun" are words: their full names only
# what may follow a time word that heads its phrase: the end, a stop, a possessive, a function word or another date word, never a noun
HEADS = (rf"(?=\s*(?:$|[?.!,;:)])|['’]s?\b|\s+(?:of|to|through|thru|until|till|at|in|on|for|from|before|after|ago|so|vs|versus|compared|"
         rf"against|than|was|were|is|did|last|this|next|previous|prior|past|week|month|year|yesterday|today|tonight|{WEEKDAY_NAMES}|"
         rf"{agent.MONTH_WORDS[1:-1]})\b)")
TO_DATE_WORDS = r"(?:week|month|period|quarter|year)[\s-]+to[\s-]+date|[wmpqy]td"
# each pattern's group `w` is the date-like word a placement must hold; the whole match is the words a send-back quotes
DATE_LIKE = (
    # a unit of time after a word of time ("last weekend", "the past couple weeks", "last shutdown week"), never in a split
    rf"(?<!\bby\s)(?<!\bper\s)\b{TIME_DETERMINER}\s+(?:{UNIT_MODIFIER}[\s-]+){{0,2}}(?P<w>{CALENDAR_UNITS}|{SEASONS})\b(?!\s+shifts?\b)",
    # ... after "this" or "that" ("this week", "this whole week", "that summer")
    rf"(?<!\bby\s)(?<!\bper\s)\b(?:this|that)\s+(?:{CLOSED_MODIFIER}[\s-]+){{0,1}}(?P<w>{SINGULAR_UNITS}|{SEASONS})\b(?!\s+shifts?\b)",
    # ... after a plain determiner, heading its phrase ("these two weeks", "several days ago"; never "those night crews")
    rf"(?<!\bby\s)(?<!\bper\s)\b{PLAIN_DETERMINER}\s+(?:{CLOSED_MODIFIER}[\s-]+){{0,1}}(?P<w>{CALENDAR_UNITS})\b{HEADS}",
    # ... after a bare "the": one unit heading its phrase ("over the weekend", "the shutdown week", "the day before yesterday"); a
    # plural there is a set ranked ("the days with the most stops"); after "of" it is the part a noun takes ("the time of the day",
    # "the rest of the day"), a window only as a part of a window says it ("the end of the month", below)
    rf"(?<!\bby\s)(?<!\bper\s)(?<!\bof\s)\bthe\s+(?:{UNIT_MODIFIER}[\s-]+){{0,1}}"
    rf"(?P<w>{SINGULAR_UNITS})\b{HEADS}",
    rf"\bin\s+the\s+(?P<w>{SEASONS})\b{HEADS}|\bthe\s+(?P<w2>summer|winter|autumn)\b{HEADS}",   # "fall" and "spring" only "in the"
    rf"(?<!\bby\s)(?<!\bper\s)\b{STRONG_DETERMINER}\s+(?:{CLOSED_MODIFIER}[\s-]+){{0,2}}(?P<w>{QUARTER})\b"
    rf"(?!\s+of\b(?!\s+(?:the\s+)?(?:year|(?:19|20)\d\d)\b))(?!\s+shifts?\b)",
    # a bare "the" with one quarter heading its phrase ("the first quarter of 2026"; never "the quarter with the most downtime")
    rf"(?<!\bby\s)(?<!\bper\s)\bthe\s+(?:{CLOSED_MODIFIER}[\s-]+){{0,1}}(?P<w>quarter|qtr)\b"
    rf"(?!\s+of\b(?!\s+(?:the\s+)?(?:year|(?:19|20)\d\d)\b)){HEADS}",
    # a part of a window: "the first half of the year", "H1", "this month's first week", "last week's first two days"
    rf"\b(?P<w>(?:first|second|1st|2nd|latter|last|back|front)\s+half|h[12])\b",
    rf"['’]s\s+(?P<w>(?:first|second|third|fourth|last|final|opening|closing)\s+(?:{NUMBER_WORD}\s+)?(?:{CALENDAR_UNITS}|shifts?))\b",
    # a day or a time of year by its name, and the window before the last ("the week before last", "the shift before last")
    r"\b(?P<w>holidays?|christmas|xmas|thanksgiving|easter|new\s+year['’]?s?|before\s+last)\b",
    rf"\b(?:last|past|previous|prior|next)\s+(?:{NUMBER_WORD}\s+)?(?P<w>{CLOCK_UNITS})\b",
    rf"\b{NUMBER_WORD}\s+(?:{CALENDAR_UNITS}|{CLOCK_UNITS})\s+(?P<w>ago|back|earlier)\b",
    r"\b(?P<w>yesterday|today|tonight|tomorrow|overnight|ago|recently|lately)\b",
    rf"\b(?P<w>{TO_DATE_WORDS})\b",
    # "month end", "the end of the month" ("the end of the day" is an idiom as often as a time, so it is none)
    r"\b(?P<w>(?:month|quarter|year|period)[\s-]end|end\s+of\s+(?:the\s+)?(?:week|month|quarter|year|period))\b",
    r"\b(?P<w>q[1-4]|p(?:1[0-3]|[1-9])|fy\s*'?\d{2,4}|ww\s*\d{1,2}|(?:week|wk|period|month|quarter|qtr)\s*#?\s*\d{1,2}"
    r"|(?:week|wk|period|quarter)\s+(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen))\b",
    rf"\b(?:last|previous|prior|past|next|yesterday['’]?s?)\s+(?:{NUMBER_WORD}\s+)?(?P<w>shifts?)\b",   # the shifts before the page's
    rf"(?P<w>{WEEKDAYS})",
    r"\b(?P<w>(?:jan|feb|apr|jun|jul|aug|sept?|oct|nov|dec)\.?)(?!\w)",   # a short month ("mar" and "may" are words)
    rf"(?P<w>{PART_OF_MONTH})",
    rf"(?P<w>{MONTH_DAY})",
    MONTH_SAID,   # a month's name in a date context: the name itself (its first group that matched) is the word, below
    r"\b(?P<w>(?:19|20)\d\d|\d{4}-\d{2}-\d{2})\b",
    # an m/d date, never a fraction ("2/3 of the minutes", "1/2 inch", "1/2 hour")
    r"\b(?P<w>(?:0?[1-9]|1[0-2])/(?:0?[1-9]|[12]\d|3[01])(?:/(?:\d{4}|\d{2}))?)\b"
    r"(?!\s*(?:of\b|%|ths?\b|rds?\b|nds?\b|(?:inch|inches|hours?|hrs?|minutes?|mins?|ft|feet|lbs?|msf|percent)\b|\"))",
    # a month-day with a hyphen, heading its phrase: "on 9-8", never a range of a quantity ("stops of 5-10 minutes")
    rf"(?:\b(?:on|since|from|until|till|before|after|through|thru|for|of)\s+)(?P<w>(?:0?[1-9]|1[0-2])-(?:0?[1-9]|[12]\d|3[01])"
    rf"(?:-(?:\d{{4}}|\d{{2}}))?)\b{HEADS}",
    # an ordinal day heading its phrase: "the 8th", "the eighth", "the 8th and 9th", never ordinals before a noun ("the 2nd shift",
    # "the 2nd and 3rd shift", "the first reason")
    rf"\bthe\s+(?P<w>{DAY_ORDINAL})(?:\s*(?:,|and|or|&)\s*(?:the\s+)?{DAY_ORDINAL})*+"
    rf"(?:(?!\s+of\b){HEADS}|(?=\s+of\s+(?:the\s+|this\s+|last\s+|next\s+|previous\s+)?(?:month|week|year|period|quarter|{agent.MONTH_WORDS[1:-1]})\b))",
    rf"\b(?P<w>{DAY_ORDINAL})\s+of\s+(?:the\s+|this\s+|last\s+|next\s+|previous\s+)?(?:month|period|quarter)\b",   # "first of the month"
)
# a word that takes a part of a window, an offset from it or its extent, right before the placed words: the window is not the
# placed one ("the end of last month", "early last week", "the first 3 days of last week", "the day before yesterday", "since June")
PART_BEFORE = (rf"(?:\b(?:since|from|until|till|through|thru|before|after|between|starting|beginning|ending|as\s+of|up\s+to|prior\s+to)\s+"
               rf"|\b(?:end|start|beginning|middle|mid|half|rest|part|remainder|bulk|early|late)(?:\s+of)?[\s-]+"
               rf"|\b(?:first|last|final|second|opening|closing)\s+(?:{NUMBER_WORD}\s+)?(?:{CALENDAR_UNITS}|{CLOCK_UNITS}|shifts?)\s+of\s+"
               rf"|\b(?:week|wk|day)\s+(?:one|two|three|four|five|\d{{1,2}})\s+of\s+)"
               rf"(?:(?:the|this|last|previous|prior|past|current|in|on|of|during)\s+)*$")


def date_spans(lower):
    """[(start, end, words)] of every date-like word in `lower` (DATE_LIKE): `start`/`end` hold the word a placement must hold, `words`
    the phrase around it as the question said it. Empty when the question says nothing date-like."""
    spans = []
    for pattern in DATE_LIKE:
        for m in re.finditer(pattern, lower):
            group = next((g for g in ('w', 'w2') if g in m.re.groupindex and m.group(g)), None)
            if group:
                start, end = m.span(group)
            else:   # a month in a date context: the month's name is the word
                start, end = next(((m.start(i), m.end(i)) for i in range(1, m.re.groups + 1) if m.group(i)), m.span())
            spans.append((start, end, m[0].strip()))
    return sorted(set(spans))

INSTRUCTIONS = '''You read one question about a corrugator's records into the semantic model's own terms. Reply with one JSON object and nothing else, exactly one of:
{"query": QUERY}: the question read as one semantic query;
{"clarify": {"question": TEXT, "readings": [QUERY, QUERY]}}: only when the question is truly ambiguous (two or three readings, each a QUERY);
{"refuse": TEXT}: the question asks for something the model does not hold; say what.
QUERY is an object with these fields: measure (a measure's name), group_by (a list of at most two dimension names, [] for none), filters ({dimension name: one value the records hold}), window (null when the question names no window, else a relative window's name, or {"period": "day"|"week"|"month"|"fiscal", "anchor": "YYYY-MM-DD"}), shift (null unless the question names a shift: 1, 2 or 3), order ("value" for largest first, "value_asc" for smallest first, "dimension" for the dimension's own order), limit (the rows listed, 1 to 200; 5 when a ranking names no number), compare (null, or "previous" for the window before beside it), share (null, or one value of the one group_by dimension).
Follow the defaults block: each rule there is the plant's ruling. A question that names no window gets window null; the code applies the owner's default. A question that names no shift reads all shifts: shift null.
Never write SQL. Never write a figure: TEXT holds no digits, and the code computes every number from the query.'''


CHOICES_SHOWN = 12            # the model's valid names a visitor's refusal lists for the field the reply got wrong


class Unread(ValueError):
    """A reply the code refuses. Its reason goes back to the model on the retry and may quote the reply; `public` is what the visitor
    reads after the last retry, written only from the code's words, the model's names and the records' values, never the reply's
    words (the coordinator's round 2 on PR #192, item 3: a figure the model wrote never reaches the visitor). Raised with one
    argument, the reason is the code's own words, and it is the public text too."""

    def __init__(self, reason, public=None):
        super().__init__(reason)
        self.public = reason if public is None else public


class NoAddress(Exception):
    """A checked reading the URL grammar cannot carry or replay: a fault of the code, never the model's, so the offline refusal
    stands (the coordinator's round 2 on PR #192, item 1). Its one argument is the grammar's exception type, never its text."""


def _naming(field, what, choices=()):
    """The visitor's words for a field of the reply the model got wrong: the field, what it must be, and the model's own valid
    choices for it (never the reply's words)."""
    shown = [str(c) for c in list(dict.fromkeys(choices))[:CHOICES_SHOWN]]
    return f"its {field} is not {what}" + (f"; the model's choices include: {', '.join(shown)}" if shown else '')


def normalize(question):
    """The question's words, lower case, without punctuation: the cache key and the example match."""
    return ' '.join(re.findall(r"[a-z0-9%$]+(?:['’][a-z]+)?", str(question).lower()))


def _words(text):
    return set(normalize(text).split()) - agent.FUNCTION_WORDS


def page_of(context):
    """The page a reading is made on, the cache's key: its day, shift, scope, Window control and the visitor's rates (a reading's
    address carries the rates, so one visitor's never reach another's answer)."""
    return (context.production_day, context.shift, getattr(context, 'scope', 'shift'), getattr(context, 'period', 'day'),
            tuple(sorted((getattr(context, 'rates', None) or {}).items())))


def confirmed(examples):
    """[(normalized words, example, the relative window they ask in)] for every wording the owner confirmed: an example's own
    words when the example is `reviewed_by: owner`, and each rewording reviewed by the owner."""
    out = []
    for example in examples:
        if example.get('refusal') or 'measure' not in (example.get('plan') or {}) or 'rank_by' in example['plan']:
            continue   # a single semantic query carries it: rows ranked by another measure (rank_by) or joined plans do not
        if example.get('reviewed_by') == 'owner':
            out.append((normalize(example['question']), example, example['plan'].get('window')))
        for wording in example.get('rewordings', []):
            if wording.get('reviewed_by') == 'owner':
                out.append((normalize(wording['text']), example, wording.get('window') or example['plan'].get('window')))
    return out


def examples_hash(examples):
    """A digest of what the planner reads from the examples: each one's words, plan and reviews. A confirmed reading changes it,
    so a cached reading never outlives the examples it was made beside."""
    body = [(e.get('id'), e.get('question'), e.get('plan'), e.get('reviewed_by'),
             [(w.get('text'), w.get('window'), w.get('reviewed_by')) for w in e.get('rewordings', [])]) for e in examples]
    return hashlib.sha256(json.dumps(body, sort_keys=True, default=str).encode()).hexdigest()[:16]


def nearest(question, examples, k=EXAMPLES_SHOWN):
    """The `k` verified examples whose wordings share the most words with the question (Jaccard over content words)."""
    asked = _words(question)
    scored = []
    for example in examples:
        if example.get('refusal') or 'measure' not in (example.get('plan') or {}):
            continue
        texts = [example['question'], *(w['text'] for w in example.get('rewordings', []))]
        best = max(len(asked & _words(t)) / (len(asked | _words(t)) or 1) for t in texts)
        scored.append((-best, example['id'], example))
    return [e for _, _, e in sorted(scored, key=lambda s: s[:2])[:k]]


def offered_windows(mdl):
    """The model's relative windows the planner offers: only those an address can carry (`urls.ADDRESSED_PERIODS`), so a reading in
    any of them replays from its URL (the coordinator's round 2 on PR #192, item 1: "ptd" was offered with no address)."""
    from .urls import ADDRESSED_PERIODS
    return [w for w in mdl.spec['defaults']['relative_windows'] if w['period'] in ADDRESSED_PERIODS]


def model_brief(mdl, store):
    """What the model reads of the semantic model: each measure and dimension with its synonyms, the values the records hold
    for each categorical dimension, the relative windows, and the defaults block's rules with who ruled each and when."""
    measures = [{'name': n, 'label': m['label'], 'unit': m['unit'], 'agg': m['agg'], 'description': m['description'][:160],
                 'synonyms': list(m.get('synonyms', []))[:8]} for n, m in mdl.measures.items()]
    dimensions = []
    for name, d in mdl.dimensions.items():
        entry = {'name': name, 'label': d['label'], 'type': d['type'], 'synonyms': list(d.get('synonyms', []))[:8]}
        values = semantic.store_values(name, store, mdl) if d['type'] != 'time' else None
        if values:
            entry['values'] = [semantic._plain(v) for v in values[:VALUES_SHOWN]]
        dimensions.append(entry)
    windows = [{'name': w['name'], 'label': w['label']} for w in offered_windows(mdl)]
    # the examples' no-window rule (the year to date, his SLT windows) is not the planner's: the owner's 28 Nov ruling is (no_window_planner)
    rules = [{'id': r['id'], 'rule': r['rule'], 'ruled_by': r['ruled_by'], 'ruled_on': r['ruled_on'], **({'scope': r['scope']} if r.get('scope') else {})}
             for r in mdl.spec['defaults']['rules'] if r['id'] != 'no_window']
    return {'measures': measures, 'dimensions': dimensions, 'relative_windows': windows, 'rules': rules}


def prompt(question, context, store, mdl, examples, retry=None):
    """(system, user) for one reading: the instructions and the semantic model, then the question, the page and the nearest
    examples, and on the retry the reason the first reply was refused."""
    system = INSTRUCTIONS + '\nThe semantic model:\n' + json.dumps(model_brief(mdl, store), separators=(',', ':'))
    page = {'production_day': context.production_day, 'selected_shift': context.shift,
            'scope': 'the selected shift' if getattr(context, 'scope', 'shift') == 'shift' else 'all three shifts',
            'window_control': {'day': 'Day', 'week': 'Week', 'month': 'Month', 'fiscal': '4-4-5 period'}[getattr(context, 'period', 'day')]}
    shown = []
    for e in nearest(question, examples):
        plan = dict(e['plan'])
        if not window_words(e['question'], mdl):
            plan['window'] = None   # the owner's words name no window: a reader writes null, and the code applies the default
        shown.append({'question': e['question'], 'definition': e.get('definition'), 'query': plan, 'beside': e.get('beside', [])})
    user = {'question': question, 'page': page, 'examples': shown}
    if retry:
        user['your_previous_reply_was_refused_because'] = retry
    if len((system + json.dumps(user)).encode()) > MAX_PROMPT_BYTES:
        raise Unread('the semantic model and the examples are more than one reading may send')
    return system, user


FENCE = re.compile(r'```(?:json)?[ \t]*\n(.*)\n[ \t]*```', re.S)   # one code fence around the whole reply, as a model may write it


def _reply(text):
    """The reply's one JSON object: the whole reply, with only whitespace or one code fence around it (the coordinator's round 1,
    item 5: text outside the object, "SELECT … FROM stops; {…}", is never read past)."""
    if not isinstance(text, str) or len(text.encode()) > MAX_REPLY_BYTES:
        raise Unread(f'a reply is one JSON object of at most {MAX_REPLY_BYTES} bytes')
    body = text.strip()
    fenced = FENCE.fullmatch(body)
    try:
        value = json.loads(fenced[1] if fenced else body)
    except ValueError:
        raise Unread('reply with one JSON object and nothing around it but whitespace or a code fence: no text before or after it') from None
    if not isinstance(value, dict) or len(value) != 1 or next(iter(value)) not in REPLY_KINDS:
        raise Unread('reply with one JSON object holding exactly one of query, clarify or refuse')
    if SQL.search(json.dumps(value)):
        raise Unread('the reply writes SQL: write a semantic query, and the code compiles it')
    return next(iter(value.items()))


def _text(value, what):
    """A refusal or a clarifying question, shown word for word: no figure, as a digit or as a number word (the docs' own rule,
    docsite.TYPED_NUMBER: "twelve", "half", "thousands"; "one" as an article and "first" as an order pass)."""
    from .docsite import TYPED_NUMBER
    if not isinstance(value, str) or not value.strip() or len(value) > MAX_TEXT:
        raise Unread(f'{what} is one sentence of at most {MAX_TEXT} characters')
    if TYPED_NUMBER.search(value):
        raise Unread(f'{what} holds a number: write no figure, the code computes every number')
    return value.strip()


def window_named(question, day, mdl):
    """The (first, last) dates of the window a question's words name, read on the page's day, or None when the words name none
    or one this check does not place: "last week" and its kin (the window before the page's), "this week" (the page's own), a
    month by name (the latest one on or before the day), the year to date. A placement holds only when every date-like word of the
    question (`date_spans`) lies inside the words placed and no word of extent stands before them (round 2, item 4): any other
    date-like word means the question names more than the placed words say, and the model's window stands."""
    from datetime import date as day_of
    from . import semantic_parse
    from .record_store import parse_window, previous_window
    lower = agent.correct_typos(agent.read_shorthand(str(question).lower()))
    placed = None   # (start, end of the words placed, (first, last))
    ytd = re.search(semantic_parse.ytd_pattern(mdl), lower)
    # the one window before the page's ("last week", "yesterday"), unless a comparison makes it a base ("vs last week"); any other
    # window said beside it is a date word outside it, below, so a month's name is no reason to leave it (agent.relative_window's is:
    # "which reasons may matter last week" names last week)
    found = [] if re.search(agent.RELATIVE_BASE, lower) else \
        [(m, grain) for grain, pattern in agent.RELATIVE_WINDOWS for m in re.finditer(pattern, lower)]
    relative = found[0] if len(found) == 1 else None
    this = re.search(r"\b(?:this|current)\s+(?:production\s+)?(day|week|month|(?:accounting\s+|fiscal\s+|4-4-5\s+)?period)\b", lower)
    month = re.search(MONTH_SAID, lower)   # a month word in a date context only ("in May", never "may matter")
    if ytd:
        placed = (*ytd.span(), (day_of(int(day[:4]), 1, 1), day_of.fromisoformat(day)))
    elif relative:
        _, _, start, end = parse_window({'period': relative[1], 'anchor': day})
        placed = (*relative[0].span(), previous_window(relative[1], start, end))
    elif this:
        grain = 'fiscal' if 'period' in this[1] else this[1]
        placed = (*this.span(), tuple(parse_window({'period': grain, 'anchor': day})[2:]))
    elif month:
        group = next(i for i in range(1, month.re.groups + 1) if month.group(i))
        number = agent.MONTH_NAMES[month.group(group)]
        year = int(day[:4]) - (1 if number > int(day[5:7]) else 0)
        placed = (*month.span(group), tuple(parse_window({'period': 'month', 'anchor': f'{year:04d}-{number:02d}-01'})[2:]))
    if placed is None:
        return None
    start, end, dates = placed
    if any(s < start or e > end for s, e, _ in date_spans(lower)) or re.search(PART_BEFORE, lower[:start]):
        return None   # more date words than the placed ones ("the day before yesterday", "in May last year"), or "since June"
    return dates


def window_words(question, mdl):
    """The window words a question says (a relative window, the selected window in words, a month or a 4-4-5 period by name, the
    year or a period to date), or None when it names none."""
    from . import semantic_parse
    lower = agent.correct_typos(agent.read_shorthand(str(question).lower()))
    relative = agent.relative_window(lower)
    if relative:
        return relative[0]
    # a window the router's words say counts where the word-class rule (`date_spans`) finds a date word in it: "may" the verb is no
    # month, "the day with the most stops" a ranking of days, "the day crew" a crew (round 2, item 4)
    spans = date_spans(lower)
    said = [s for s in agent.windows_said(lower) if any(start < s[1] and s[0] < end for start, end, _ in spans)]
    if said:
        return said[0][2]
    to_date = re.search(semantic_parse.ytd_pattern(mdl), lower) or re.search(rf"\b(?:{TO_DATE_WORDS})\b", lower)
    if to_date:
        return to_date[0].strip()
    # any other date-like word (round 2, item 4): a window the model may write and this file does not place
    return spans[0][2] if spans else None


class ReadBack:
    """The read-back planner over one store. `client(system, user)` is the provider adapter's one bounded call, returning the
    reply's text (None: no model, the offline refusal stands); `model_name` is part of the cache key."""

    def __init__(self, store, client=None, model_name=None, mdl=None, examples=None):
        from . import examples as verified
        self.store, self.client, self.model_name = store, client, model_name
        self.mdl = mdl or semantic.model()
        self.examples = examples if examples is not None else verified.load(mdl=self.mdl)
        self.hash = examples_hash(self.examples)
        self.cache, self.lock = OrderedDict(), threading.Lock()

    # ---- the one entry point
    def read(self, question, context):
        """The reading of `question` asked on the page `context`: a dict whose `kind` is offline (the offline path answers:
        `request`, `context`), example (a confirmed example answers), query (the planner's reading: `request`, `context`, `url`,
        `defaults`), clarify (`question`, `readings`: each a `url` and its `read_as`, no figure) or refused (`reason`). `calls`
        counts the model calls this reading made; `cached` says it came from the cache."""
        try:
            request, scoped = agent.route(question, context, self.store.production_days, self.store)
            return {'kind': 'offline', 'request': request, 'context': scoped, 'calls': 0, 'cached': False}
        except ValueError as exc:
            refusal = str(exc)
        example = self.example_for(question, context)
        if example is not None:
            return example
        key = (normalize(question), page_of(context), self.model_name, self.hash)
        with self.lock:
            if key in self.cache:
                self.cache.move_to_end(key)
                return {**deepcopy(self.cache[key]), 'cached': True, 'calls': 0}
        if self.client is None:
            return {'kind': 'refused', 'reason': refusal, 'calls': 0, 'cached': False}
        reading = self._ask(question, context, refusal)
        if reading['kind'] != 'refused' or reading.get('read'):   # a provider failure is not cached: the next asking tries again
            with self.lock:
                self.cache[key] = deepcopy({k: v for k, v in reading.items() if k not in ('calls', 'cached')})
                while len(self.cache) > CACHE_KEPT:
                    self.cache.popitem(last=False)
        return reading

    def _ask(self, question, context, refusal):
        """One question's reading: one round of the client for every call it makes (`client.round()` where the client has one,
        the provider adapter's: one budget of calls, seconds and bytes for the question, the coordinator's round 1, item 6)."""
        from .openai_provider import ProviderError
        retry, public, calls, call = None, None, 0, None
        try:
            for _ in range(MAX_CALLS):
                try:
                    system, user = prompt(question, context, self.store, self.mdl, self.examples, retry)
                except Unread as exc:
                    return {'kind': 'refused', 'reason': f'{refusal} (the planner could not read it: {exc})', 'calls': calls, 'cached': False}
                calls += 1
                try:
                    if call is None:
                        opened = getattr(self.client, 'round', None)
                        call = opened() if callable(opened) else self.client
                    text = call(system, user)
                except ProviderError as exc:
                    # the model is down or over its bounds: the offline answer stands, which here is the parser's refusal
                    return {'kind': 'refused', 'reason': refusal, 'calls': calls, 'cached': False,
                            'planner_error': getattr(exc, 'public_message', None) or str(exc)}
                except Exception as exc:   # noqa: BLE001 - any other failure of the client, the round or its ledgers (item 2)
                    # the offline refusal stands, as for a provider error; the log keeps the error's type and never its text, which
                    # may hold a path, a key's prefix or the provider's words
                    LOG.warning('read-back planner: the model call failed with %s; the offline refusal stands', type(exc).__name__)
                    return {'kind': 'refused', 'reason': refusal, 'calls': calls, 'cached': False, 'planner_error': type(exc).__name__}
                try:
                    reading = self.check(text, question, context)
                except Unread as exc:
                    retry, public = str(exc), exc.public   # the model reads the reason; the visitor reads only the public words
                    continue
                except Exception as exc:   # noqa: BLE001 - a reading the code could not check or give an address (round 2, item 1)
                    # a fault of the code, never the model's: the offline refusal stands, as for a client error; the log keeps the type
                    # only, never the text, which may hold the reply's words
                    name = exc.args[0] if isinstance(exc, NoAddress) else type(exc).__name__
                    LOG.warning('read-back planner: checking a reading failed with %s; the offline refusal stands', name)
                    return {'kind': 'refused', 'reason': refusal, 'calls': calls, 'cached': False, 'planner_error': name}
                return {**reading, 'calls': calls, 'cached': False}
            return {'kind': 'refused', 'reason': f'The planner could not read the question into the semantic model: {public}', 'calls': calls,
                    'cached': False, 'read': True}
        finally:
            close = getattr(call, 'close', None) if call is not self.client else None
            if callable(close):
                close()

    # ---- checking a reply
    def check(self, text, question, context):
        """The reading a reply holds, checked: Unread names what is wrong."""
        kind, body = _reply(text)
        if kind == 'refuse':
            return {'kind': 'refused', 'reason': _text(body, 'a refusal') + ' (read by the planner; no figure was computed)', 'read': True}
        if kind == 'query':
            return {'kind': 'query', **self.query_of(body, question, context)}
        if not isinstance(body, dict) or set(body) != {'question', 'readings'} or not isinstance(body['readings'], list) \
                or not 2 <= len(body['readings']) <= 3:
            raise Unread('clarify is {"question": TEXT, "readings": [two or three queries]}')
        asked = _text(body['question'], 'a clarifying question')
        readings = []
        for one in body['readings']:
            read = self.query_of(one, question, context)
            readings.append({'url': read['url'], 'read_as': read['read_as']})
        if len({r['url'] for r in readings}) != len(readings):
            raise Unread('the readings of a clarifying question are different queries')
        return {'kind': 'clarify', 'question': asked, 'readings': readings}

    def query_of(self, query, question, context, confirmed=False):
        """One query of a reply, checked and placed: the semantic request, the context its address is in, the address itself
        (which must resolve back to the same query), the Read as words of the defaults it applied and a short reading. The
        question's own words decide the window and the shift (the owner's rulings): a window said is written, none said is null;
        one shift named is that shift, "this shift" or "my shift" the page's, none named all shifts. `confirmed`: the plan is a
        confirmed example's, whose window the owner set (the examples keep his SLT windows, comment 7241333050)."""
        from .urls import canonical_url, resolve_url
        if not isinstance(query, dict) or not set(query) <= set(QUERY_FIELDS) or 'measure' not in query:
            raise Unread(f'a query is an object with a measure and only these fields: {", ".join(QUERY_FIELDS)}')
        # each field's type before anything reads it (Codex on PR #192: a group_by of 1 raised past the retry)
        kinds = {'measure': (str,), 'group_by': (list,), 'filters': (dict,), 'window': (type(None), str, dict), 'shift': (type(None), int),
                 'compare': (type(None), str), 'order': (type(None), str), 'limit': (int,), 'share': (type(None), str, int, float)}
        wrong = [k for k, v in query.items() if not isinstance(v, kinds[k]) or isinstance(v, bool)
                 or (k == 'group_by' and not all(isinstance(d, str) for d in v))]
        if wrong:
            raise Unread(f'the query\'s {", ".join(wrong)} {"is" if len(wrong) == 1 else "are"} not of the field\'s type: measure a name, '
                         'group_by a list of names, filters an object, window null, a name or an object, shift null or 1 to 3, limit a number')
        query = dict(query)
        day, defaults = context.production_day, []
        shift = query.get('shift')
        lower = agent.read_shorthand(str(question).lower())
        own = re.search(r"\b(?:this|my|our)\s+shift\b", lower) is not None
        named = agent.named_shifts(lower)
        if shift is not None and shift not in named and not (own and shift == context.shift):
            raise Unread('the question names no shift, so it reads all shifts: shift is null' if not own else
                         f'"this shift" is the selected shift, shift {"one two three".split()[context.shift - 1]}')
        if shift is None and (len(named) == 1 or (own and not named)):
            which = named[0] if named else context.shift
            raise Unread(f'the question names shift {"one two three".split()[which - 1]}: shift is {which}')
        said = window_words(question, self.mdl)
        if not confirmed and query.get('window') is None and said:
            raise Unread(f'the question names a window, "{said}": write it as the window')
        if not confirmed and query.get('window') is not None and not said:
            raise Unread('the question names no window: window is null, and the code applies the plant\'s default')
        window = query.get('window')
        if window is None:
            if getattr(context, 'period', 'day') != 'day':
                window = {'period': context.period, 'anchor': day}   # the page's window wins over the default
            else:
                window = self.default_window(day)
                defaults.append('window')
        elif isinstance(window, str):
            names = [w['name'] for w in self.offered_windows()]
            if window not in names:
                # only the windows an address can carry are offered (round 2, item 1: "ptd" had none)
                raise Unread(f'window {window!r} is not one of the relative windows offered: {", ".join(names)}',
                             _naming('window', "one of the model's relative windows", names))
            try:
                window, _ = semantic.relative_window(window, day, self.mdl)
            except (ValueError, KeyError) as exc:
                raise Unread(f'window {window!r} is not a relative window of the model: {exc}',
                             _naming('window', "one of the model's relative windows", names)) from None
        try:   # a window the records hold, before anything reads its dates (its words are the model's: the visitor never reads them)
            semantic.window_of(self.store, window, self.mdl)
        except (ValueError, KeyError, TypeError) as exc:
            raise Unread(f'the window {window!r} is not one the model reads: {exc}',
                         'its window is not one the records hold: a relative window\'s name, or {"period": "day", "week", "month" or '
                         '"fiscal", "anchor": a date the records hold}') from None
        if not confirmed and said:
            named_dates = window_named(question, day, self.mdl)
            if named_dates is not None and isinstance(window, dict):
                from .record_store import parse_window
                try:
                    written = (date(int(day[:4]), 1, 1), date.fromisoformat(day)) if window.get('period') == semantic.YTD and window.get('anchor') == day \
                        else tuple(parse_window(window)[2:])
                except (ValueError, KeyError, TypeError) as exc:
                    raise Unread(f'the window {window!r} is not one the model reads: {exc}',
                                 'its window is not one the model reads') from None
                if tuple(written) != tuple(named_dates):
                    raise Unread(f'the question names "{said}", {named_dates[0].isoformat()} to {named_dates[1].isoformat()}: '
                                 'write that window')
        measure = self.names_checked(query)
        # each shift beside the total, as the default asks; not where the shifts would not add up to the total or cannot be read
        # (#164's rule, semantic.shift_breakout): dollars, whose shifts add up only in whole dollars the way the money ledger splits them,
        # a distinct count, whose shifts can share a record (round 1, item 4), and a measure recorded per roll, which carries no shift
        # (round 2, item 2); the Read as line says so for each
        each_shift = 'window' in defaults and shift is None and 'shift' not in (query.get('group_by') or []) \
            and query.get('compare') is None and semantic.shift_breakout(measure, self.mdl) is None
        arguments = {**query, 'window': window, 'shift': shift}
        if each_shift:
            arguments['each_shift'] = True
        try:
            valid = semantic.validate(arguments, self.store, self.mdl)
        except semantic.SemanticError as exc:
            # every name of the reply resolved above (names_checked), so the validator's words are the model's names, the records'
            # values and its own: the reply's words never reach the visitor through them
            raise Unread(str(exc)) from None
        scoped, valid = self.place(valid, context)
        lead = {}
        if valid.group_by and valid.order in ('value', 'value_asc'):
            lead['rank'] = 'most' if valid.order == 'value' else 'least'
        rank_by = (self.mdl.dimensions[valid.group_by[0]].get('rank_by') or {}) if len(valid.group_by) == 1 else {}
        if lead.get('rank') and rank_by.get('measure') == valid.measure and not self.names_measure(question):
            # the question names no measure and the reading ranks by the split's default one (the model's rank_by, issue #185): the Read
            # as line says "ranked by … (the plant's default)", as the offline path's does, and the address leaves m= out (round 1, item 3)
            lead['default'] = True
        if 'window' in defaults:
            lead['window_default'] = True
        request = {'intent': 'semantic', 'shifts': [valid.shift] if valid.shift else [], 'kind': None, 'group_by': 'reason',
                   'want_chart': bool(valid.group_by), 'ranking_metrics': [], 'asked': agent.asked_for(question),
                   'plan': [{'tool': semantic.TOOL, 'arguments': valid.to_arguments()}], 'planned_by': 'readback'}
        if lead:
            request['lead'] = lead
        try:
            url = canonical_url(request, scoped, machine_id=self.store.machine_id)
            back = resolve_url(url, self.store)
        except Exception as exc:   # noqa: BLE001 - any failure of the grammar (round 2, item 1: a KeyError for "ptd" escaped the planner)
            raise NoAddress(type(exc).__name__) from None
        if back['request']['plan'][0]['arguments'] != valid.to_arguments():
            raise Unread('the reading\'s address does not replay the same query')
        from .examples import describe
        from .shapes import SemanticAnswer
        words = describe(valid.to_arguments(), self.mdl) + ' · ' + semantic.window_of(self.store, valid.window, self.mdl)['label']
        if lead.get('default'):
            words += f' · ranked by {SemanticAnswer.ranked_by_default({"group_by": valid.group_by, "measure": valid.measure})} (the plant\'s default)'
        if 'window' in defaults:
            words += ' (the question names no window: the week before, the plant\'s default)'
        if valid.each_shift:
            words += ' · each shift beside the total'
        elif 'window' in defaults and SemanticAnswer.no_shift_breakout(
                {'measure': valid.measure, 'shift': valid.shift, 'group_by': valid.group_by, 'query': valid.to_arguments()}):
            words += ' · ' + SemanticAnswer.no_shift_breakout(
                {'measure': valid.measure, 'shift': valid.shift, 'group_by': valid.group_by, 'query': valid.to_arguments()})
        return {'request': request, 'context': scoped, 'url': url, 'defaults': defaults, 'read_as': words}

    def offered_windows(self):
        return offered_windows(self.mdl)

    def names_checked(self, query):
        """The reply's measure, resolved, after every name the reply wrote is checked against the model and the records: the measure,
        each group_by dimension, each filter's dimension and value, and the share's value. Unread's reason may quote the reply (the
        model reads it on the retry); its public words name the field and the model's valid choices, never the reply's words (round 2,
        item 3: "stacker lost 421.10 minutes" as a measure, "Stacker, 87 stops" as a filter value)."""
        def resolved(field, what, find, *args, choices=()):
            try:
                return find(*args)
            except semantic.SemanticError as exc:
                raise Unread(str(exc), _naming(field, what, exc.choices or choices)) from None
        mdl = self.mdl
        measure = resolved('measure', 'a measure of the semantic model', semantic.resolve_measure, query['measure'], mdl, choices=list(mdl.measures))
        by = [resolved('group_by', 'a list of the semantic model\'s dimensions', semantic.resolve_dimension, name, mdl, choices=list(mdl.dimensions))
              for name in query.get('group_by') or []]
        for name, value in (query.get('filters') or {}).items():
            dim = resolved('filters', 'a map of the semantic model\'s dimensions to values', semantic.resolve_dimension, name, mdl,
                           choices=list(mdl.dimensions))
            if dim == 'shift':
                # the shift goes in its own field, where the question's words check it: a filter would pass that check by
                raise Unread('a shift is written in the shift field, never as a filter: shift is 1, 2 or 3, or null for all shifts')
            if mdl.dimensions[dim]['type'] == 'time':
                raise Unread(f'{dim} is a time dimension: the window sets the time, never a filter')
            if not isinstance(value, (str, int, float)) or isinstance(value, bool):
                raise Unread(f'the filter on {dim} takes one value the records hold', _naming(f'filter on {dim}', 'one value the records hold'))
            resolved(f'filter on {dim}', 'a value the records hold', semantic.resolve_value, dim, value, self.store, mdl)
        share = query.get('share')
        if share is not None and len(by) == 1 and mdl.dimensions[by[0]]['type'] != 'time':
            resolved('share', f'a value of {by[0]} the records hold', semantic.resolve_value, by[0], share, self.store, mdl)
        return measure

    def names_measure(self, question):
        """Whether the question's words name a measure: a measure's name, label or synonym, or a unit (a unit said is that measure's
        in the unit, "which reasons cost the most"), read with the semantic parser's own vocabulary."""
        from . import semantic_parse
        items = semantic_parse._items(agent.correct_typos(agent.read_shorthand(str(question).lower())),
                                      semantic_parse.vocabulary(self.store, self.mdl))
        return any(it.kind == 'unit' or any(e[0] == 'measure' for e in (it.entries or [])) for it in items)

    def default_window(self, day):
        """The owner's no-window default on the page's day: the previous Monday-to-Friday week (the model's rule names it)."""
        rule = next((r for r in self.mdl.spec['defaults']['rules'] if r['id'] == DEFAULT_RULE), None)
        if rule is None:
            raise Unread(f'the model has no {DEFAULT_RULE} rule: the planner applies no default the owner did not rule')
        window, _ = semantic.relative_window(rule['applies']['window'], day, self.mdl)
        return window

    def place(self, valid, context):
        """(the context the reading's address is in, the query anchored there): a window the page's own window holds stays on the
        page; any other moves the page to a production day inside it, on that window's grain, as a question that says "last
        week" moves the controls (agent.question_scope). All shifts is the day scope; a named shift its own."""
        from .record_store import parse_window
        window = valid.window
        scope = 'day' if valid.shift is None else 'shift'
        shift = valid.shift or context.shift
        rates = dict(getattr(context, 'rates', None) or {})   # the visitor's rates go with the reading, as with any question
        period, day = getattr(context, 'period', 'day'), context.production_day
        if window['period'] in (semantic.YTD, *semantic.TO_DATE):
            if window['anchor'] != day:
                raise Unread('a window to date ends on the page\'s day: anchor it there')
            moved = agent.Context(day, shift, scope=scope, period=period, rates=rates)
            return moved, valid
        _, _, start, end = parse_window(window)
        if window['period'] == period and start <= date.fromisoformat(day) <= end:
            return agent.Context(day, shift, scope=scope, period=period, rates=rates), semantic.validate({**valid.to_arguments(), 'window': {**window, 'anchor': day}}, self.store, self.mdl)
        held = [d for d in self.store.production_days if start.isoformat() <= d <= end.isoformat()]
        if not held:
            raise Unread(f'the window {start.isoformat()} to {end.isoformat()} holds no production day of the records',
                         'its window holds no production day of the records')
        if window['period'] != period and start <= date.fromisoformat(day) <= end:
            anchor = day   # "this week" under Day: the page stays, the window is the one that holds its day
            moved = agent.Context(day, shift, scope=scope, period=period, rates=rates)
        else:
            anchor = window['anchor'] if window['anchor'] in held else held[-1]   # "last week" is anchored on its Monday, as the router does
            moved = agent.Context(anchor, shift, scope=scope, period=window['period'], rates=rates)
        return moved, semantic.validate({**valid.to_arguments(), 'window': {**window, 'anchor': anchor}}, self.store, self.mdl)

    def example_for(self, question, context):
        """A question equal to a confirmed example's wording answers from that example's plan, in the window the wording asks,
        with no call; None otherwise."""
        from .examples import queries
        words = normalize(question)
        for said, example, window in confirmed(self.examples):
            if said != words:
                continue
            try:
                (query,), _ = queries(example, context.production_day, window, self.mdl)
                read = self.query_of({k: v for k, v in query.items() if k in QUERY_FIELDS}, question, context, confirmed=True)
            except Exception as exc:   # noqa: BLE001 - Unread, a ValueError or the grammar's NoAddress
                LOG.debug('read-back planner: example %s does not hold on this page (%s)', example.get('id'), type(exc).__name__)
                return None   # the example's plan does not hold on this page: the planner reads the question instead
            return {'kind': 'example', 'example': example['id'], **read, 'calls': 0, 'cached': False}
        return None


class AdapterRound:
    """One question's round of the provider adapter: every call the question makes goes through one `AnthropicAnalyst`, so its
    call cap (`ANALYST_MAX_CALLS`) and its seconds (`ANALYST_SECONDS`, counted from the start of the question's first call, after
    `first()`) hold for the question, never per call (the coordinator's round 1, item 6). Its byte limits hold for each request and
    each response, and it reserves the budget before each call.
    `first()` runs once, before the question's first call (the server counts the question against the day's rounds there);
    `around()` is a context manager around each call (the server holds a live slot for the call, never while the code checks)."""

    def __init__(self, key, budget, model=None, send=None, first=None, around=None):
        self._key, self._budget, self._model, self._send = key, budget, model, send
        self._first, self._around, self._analyst = first, around, None

    def __call__(self, system, user):
        from contextlib import nullcontext
        from . import anthropic_provider
        with (self._around() if self._around else nullcontext()):
            if self._analyst is None:
                if self._first:
                    self._first()
                self._analyst = anthropic_provider.AnthropicAnalyst(self._key, self._budget, send=self._send, model=self._model)
            return self._analyst.read_question(system, user)

    def close(self):
        if self._analyst is not None:
            self._analyst.close()
        self._key = None


class AnthropicClient:
    """The planner's client over the provider adapter (`AnthropicAnalyst.read_question`): the server's key, its budget ledger and its
    model; temperature 0. `round()` opens one question's `AdapterRound`; `ReadBack` opens one per question and closes it after."""

    def __init__(self, key, budget, model=None, send=None, first=None, around=None):
        self._args = (key, budget, model, send, first, around)

    def round(self):
        return AdapterRound(*self._args)


def anthropic_client(key, budget, model=None, send=None, first=None, around=None):
    """The planner's client over the provider adapter, one round per question (`AnthropicClient`). `send` is the adapter's transport
    (the network by default; a test double in tests)."""
    return AnthropicClient(key, budget, model=model, send=send, first=first, around=around)
