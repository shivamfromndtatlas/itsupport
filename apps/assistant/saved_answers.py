"""
Questions super admins add on the Chat Answers page (models.SavedAnswer).

Words that carry no meaning are ignored and plurals are folded, so "How do I
reset my password?" and "reset password" are the same question. A saved question
with the same meaningful words is used before the built-in answers; one that is
only similar is used after them, so saved answers never take over live-data
questions by accident.
"""
import re

from .answers import Answer, _normalise, built_in_answer

AUDIENCE_ROLES = {
    'all': ('it_specialist', 'hr', 'super_admin'),
    'it': ('it_specialist', 'super_admin'),
    'hr': ('hr', 'super_admin'),
    'admin': ('super_admin',),
}
SIMILAR = 0.6  # share of words in common needed to answer
SUGGEST = 0.2  # and to be offered as "did you mean"

# "many", "who", "when", "where", "not" and the like are kept: they change the question.
IGNORED = frozenset(
    'a an the is are was were be am do does did can could should would will shall may i me my we us our you your it its '
    'this that these those of for to in on at by with from and or if so how what which please tell show give let know '
    'need want like get have has there about any some hi hello hey'.split()
)


def key_of(question):
    """The meaningful words of a question, as a set."""
    words = [word.strip("'.-/") for word in re.sub(r"'s\b", '', _normalise(question)).split()]
    words = [word for word in words if word]
    kept = [word for word in words if word not in IGNORED] or words
    return frozenset(
        word[:-1] if len(word) > 3 and word.endswith('s') and not word.endswith('ss') else word for word in kept
    )


def wordings(item):
    return [item.question, *item.alternatives]


def visible_to(role):
    from .models import SavedAnswer

    audiences = [audience for audience, roles in AUDIENCE_ROLES.items() if role in roles]
    return SavedAnswer.objects.filter(is_active=True, audience__in=audiences)


def _scores(question, role):
    """[(score, SavedAnswer)] best first, by the closest wording of each."""
    asked = key_of(question)
    scored = []
    for item in visible_to(role):
        best = 0
        for wording in wordings(item):
            key = key_of(wording)
            common = len(asked & key)
            if key == asked:
                best = 1
            elif common:
                # One shared word is never enough to answer, only to suggest.
                best = max(best, min(common / len(asked | key), 1 if common > 1 else SIMILAR - 0.01))
        if best:
            scored.append((best, item))
    scored.sort(key=lambda pair: (-pair[0], pair[1].question))
    return scored


def render(item, role):
    """The configured answer. Live data is read as `role`, so role limits still apply."""
    result = Answer(item.answer_text, intent='saved')
    if item.answer_type == item.LOOKUP:
        live = built_in_answer(item.lookup_question, role)
        if live is None:
            result.text = "That answer's live data is not available. Ask a super admin to check it on the Chat Answers page."
        else:
            result.text = '\n'.join(filter(None, [item.answer_text, live.text]))
            result.items = list(live.items)
    if item.link_path:
        result.items.append({'label': item.link_label or 'Open page', 'detail': '', 'link': item.link_path})
    return result


def same_question(question, role):
    scored = _scores(question, role)
    return render(scored[0][1], role) if scored and scored[0][0] == 1 else None


def similar_question(question, role):
    scored = _scores(question, role)
    return render(scored[0][1], role) if scored and scored[0][0] >= SIMILAR else None


def did_you_mean(question, role):
    return [item.question for score, item in _scores(question, role) if score >= SUGGEST][:3]


def suggestions(role):
    return list(visible_to(role).filter(is_suggested=True).values_list('question', flat=True))
