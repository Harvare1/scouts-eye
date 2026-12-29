"""Measure and paginate scouting report chapters before stamping page totals."""
from dataclasses import dataclass, replace
from itertools import zip_longest
import re

from reportlab.pdfbase.pdfmetrics import stringWidth


EN_TITLES = (
    "Match & Player Profile", "Match Context & Line-ups", "Formation & Position",
    "Technical Qualities", "Tactical Qualities", "Physical & Mental Attributes",
    "Summary & Recommendation",
)
EN_GROUPS = ("Player and teams", "Match information", "Assignment and source")
EN_FIELDS = {
    "player_name": "Player", "team": "Team", "opponent": "Opponent",
    "match_date": "Match date", "competition": "League / competition", "result": "Result",
    "venue": "Venue", "scout_name": "Scout", "position": "Position",
    "minutes": "Minutes observed", "source": "Video link / observation method",
    "game_context": "Match context and observations",
    "starting_eleven": "Line-ups, substitutions and match events",
    "shape": "Formation and player position", "in_possession": "Role in possession",
    "out_possession": "Role out of possession",
    "technical": "First touch, passing, receiving and finishing",
    "events": "Supporting match events and timestamps",
    "tactical": "Positioning, awareness, decisions and timing",
    "strengths": "Key strengths", "physical": "Acceleration, pace, stamina and duels",
    "mental": "Work rate, concentration and decision-making",
    "weaknesses": "Areas for development", "rating": "Overall rating (1–5)",
    "potential": "Potential and projected role", "club_fit": "Fit for the recruiting team",
    "recommendation": "Recommendation and next steps",
    "confidence": "Confidence and limitations of the assessment",
}

EN_OPPOSITION_TITLES = (
    "Match Information", "Match Context & Line-ups", "Starting XI & Substitutions",
    "Formation & Recent Form", "Formations by Phase of Play",
    "Player Analysis – Starting XI", "Player Analysis – Bench & Alternatives",
    "Attacking Set Pieces", "Defending Set Pieces", "Defensive Organisation",
    "Attacking Organisation", "Transitions", "Strengths & Vulnerabilities",
    "Match Plan & Checklist", "Conclusions",
)
EN_OPPOSITION_GROUPS = ("Teams and match details", "Scout and video source")
EN_OPPOSITION_FIELDS = {
    **{key: EN_FIELDS[key] for key in ("scout_name", "competition", "match_date", "result", "venue", "source")},
    "team": "Team analysed", "opponent": "Opposing team",
    "game_context": "Match overview with timestamps",
    "observations": "Key events with timestamps",
    "starting_eleven": "Starting XI, substitutions and roles",
    "before_substitution": "Before the first significant substitution",
    "after_substitution": "After the first significant substitution",
    "starting_shape": "Starting formation", "shape": "Base shape and formation changes",
    "recent_form": "Last three results", "build_up_shape": "Build-up shape",
    "established_shape": "Shape in established possession",
    "key_players": "Key players, shirt numbers, roles and tendencies",
    "bench": "Substitutes and alternative line-ups",
    "set_attacking": "Attacking corners and free kicks", "corners": "Corner routines and runs",
    "set_defending": "Marking, zones and second balls", "free_kicks": "Free kicks and throw-ins",
    "defend_shape": "Pressing height, lines and spacing",
    "out_possession": "Principles out of possession", "high_press": "Pressing triggers",
    "low_block": "Low and mid-blocks", "attack_shape": "Build-up, progression and overloads",
    "in_possession": "Patterns and preferred areas", "transitions_attack": "Attacking transitions",
    "transitions_defense": "Defensive transitions", "strengths": "Key strengths",
    "weaknesses": "Vulnerabilities to exploit", "recommendation": "Recommendations and priorities",
    "summary": "Three key findings", "limitations": "Limitations and further observations needed",
}

MARGIN = 36
BOARD_WIDTH = 326
GUTTER = 16
TITLE_HEIGHT = 53
STACK_HEIGHT = 244
BLOCK_OVERHEAD = 46  # heading, top and bottom padding, gap


@dataclass
class Block:
    title: str
    rows: list
    style: str = "text"
    team_row: int | None = None
    text_size: float | None = None


@dataclass
class Chapter:
    title: str
    blocks: list
    size: float
    leading: float
    board: tuple | None
    width: float
    stacked: bool = False

    @property
    def height(self):
        return TITLE_HEIGHT + (STACK_HEIGHT if self.stacked else 0) + sum(BLOCK_OVERHEAD + len(b.rows)*self.leading for b in self.blocks)


def wrap(value, font, size, width):
    """Keep authored line breaks and split even a single token wider than the column."""
    for paragraph in str(value or "").splitlines():
        line = ""
        for word in paragraph.split():
            trial = (line + " " + word).strip()
            if stringWidth(trial, font, size) <= width:
                line = trial
                continue
            if line:
                yield line
            line = ""
            used = 0
            for char in word:
                advance = stringWidth(char, font, size)
                if used + advance > width:
                    yield line
                    line = ""
                    used = 0
                line += char
                used += advance
        if line:
            yield line


def _roster(lines):
    """Attach pasted minute, goalkeeper and goal statistics to the preceding name."""
    rows = []
    for line in lines:
        if rows and re.match(r"^(?:GK$|MV$|\d+\s*(?:min\b|goals?\b|mål\b)|(?:off|on|ut|in)\s+\d)", line, re.I):
            rows[-1] += "  " + line
        else:
            rows.append(line)
    return "\n".join(rows)


def lineups(value, team, opponent):
    """Only split on identifiable team boundaries. Never guess from player counts."""
    lines = [s.strip() for s in value.splitlines() if s.strip()]
    def heading(s):
        return str(s or "").strip().rstrip(":").strip().casefold()
    names = {heading(team), heading(opponent)}
    for pair in (names, {"home", "away"}, {"hemmalag", "bortalag"}, {"lag a", "lag b"}):
        if len(pair) != 2 or "" in pair:
            continue
        hits = [(i, heading(line.split(":",1)[0])) for i, line in enumerate(lines)
                if heading(line.split(":",1)[0]) in pair]
        if len(hits) == 2 and hits[0][1] != hits[1][1]:
            first, second = hits[0][0], hits[1][0]
            prefix = "\n".join(lines[:first])
            return prefix, _roster(lines[first:second]), _roster(lines[second:])
    return None


def blocks(groups, data, labels, group_titles, width, font, size, blank):
    def value_of(key):
        value = data.get(key)
        return str(value) if value is not None else ""

    for index, (heading, *keys) in enumerate(groups):
        rows = []
        if len(keys) > 1:
            for key in keys:
                value = value_of(key)
                if value.strip() or blank:
                    lines = list(wrap(value, font, size, width-194)) or [""]
                    rows.extend([(labels[key], lines[0]), *(("", line) for line in lines[1:])])
            if rows:
                yield Block(group_titles[index] if group_titles else heading, rows, "profile")
            continue
        key = keys[0]
        title = labels[key] if group_titles else heading
        value = value_of(key)
        if not value.strip() and not blank:
            continue
        if key == "starting_eleven":
            teams = lineups(value, data.get("team", ""), data.get("opponent", ""))
            if teams:
                prefix, left, right = teams
                roster_size = min(size, 9) if width < 500 else size
                rows = [(line, "") for line in wrap(prefix, font, roster_size, width/2-24)]
                team_row = len(rows)
                columns = [wrap(team, font, roster_size, width/2-24) for team in (left, right)]
                rows.extend(zip_longest(*columns, fillvalue=""))
                yield Block(title, rows, "teams", team_row, roster_size)
                continue
        rows = [(line, "") for line in wrap(value, font, size, width-28)]
        yield Block(title, rows or [("", "")])


def paginate(chapter, height, continued):
    """Keep short sections together and balance the last two fragments of long ones."""
    current = []
    remaining = height - TITLE_HEIGHT
    fresh = int((remaining-BLOCK_OVERHEAD)//chapter.leading)
    if chapter.stacked:
        remaining -= STACK_HEIGHT
    for block in chapter.blocks:
        offset = 0
        while offset < len(block.rows):
            count = len(block.rows)-offset
            fit = int((remaining-BLOCK_OVERHEAD)//chapter.leading)
            if current and (fit < min(3, count) or (fit < count <= fresh and fit < fresh/2)):
                yield replace(chapter, blocks=current)
                current = []
                remaining = height - TITLE_HEIGHT
                fit = fresh
            take = min(count, fit)
            if 0 < count-take < fresh//3:
                take = (count+1)//2
            title = block.title + continued if offset else block.title
            team_row = block.team_row-offset if block.team_row is not None else None
            current.append(replace(block, title=title, rows=block.rows[offset:offset+take], team_row=team_row))
            offset += take
            remaining -= BLOCK_OVERHEAD + take*chapter.leading
            if offset < len(block.rows):
                yield replace(chapter, blocks=current)
                current = []
                remaining = height - TITLE_HEIGHT
    if current or chapter.board and not chapter.blocks:
        yield replace(chapter, blocks=current)


def plan(kind, spec, data, fields, board_for, font, width, height, english, blank=False):
    pages = []
    if kind == "opposition":
        titles, group_titles, labels = EN_OPPOSITION_TITLES, EN_OPPOSITION_GROUPS, EN_OPPOSITION_FIELDS
    else:
        titles, group_titles, labels = EN_TITLES, EN_GROUPS, EN_FIELDS
    if not english:
        group_titles, labels = None, dict(fields)
    suffix = " (continued)" if english else " (forts.)"
    for number, (title, groups) in enumerate(spec["pages"]):
        markers, arrows = board_for(data, f"chapter_{number+1:02d}", title)
        board = (markers, arrows) if markers or arrows else None
        column = width-BOARD_WIDTH-GUTTER if board else width
        title = titles[number] if english else title
        for size, leading in ((12,18), (11,16), (10,14), (9,12.5)):
            content = list(blocks(groups, data, labels, group_titles, column, font, size, blank))
            chapter = Chapter(title, content, size, leading, board, column)
            if chapter.height <= height or (size == 10 and not board):
                break
        if board and chapter.height > height:
            # Give long continuations the full page width, drawing the board only once.
            content = list(blocks(groups, data, labels, group_titles, width, font, 10, blank))
            chapter = Chapter(title, content, 10, 14, board, width, stacked=True)
        for part, fragment in enumerate(paginate(chapter, height, suffix)):
            if part:
                fragment = replace(fragment, title=title+suffix, board=None, stacked=False)
            # Keep compact chapters and continuation tails together when they fit.
            if pages and not blank and not part and not fragment.board:
                previous = pages[-1]
                used = sum(c.height for c in previous)
                if not previous[0].board and used+fragment.height <= height:
                    previous.append(fragment)
                    continue
            pages.append([fragment])
    return pages
