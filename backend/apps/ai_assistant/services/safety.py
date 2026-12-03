"""Deterministic safety layer of the AI Health Assistant.

Runs on EVERY message, before and independently of the AI provider, so
safety-critical guidance never depends on AI availability:

* ``urgent_signals`` — words that may describe an emergency (English and
  Russian). If found, fixed guidance is shown: contact local emergency medical
  services. No telephone numbers are invented — they differ by country.
* ``check_answer`` — screens a validated AI answer for things the assistant
  must never do (changing/stopping treatment, promising health, giving
  probabilities, leaking its instructions) and attaches fixed warnings or
  replaces the answer.

These are keyword checks: they reduce risk, they cannot catch every phrasing
(see README → AI Health Assistant → limitations).
"""

import re
from django.utils.translation import gettext_lazy

DISCLAIMER = (gettext_lazy('The AI Health Assistant explains information in your records. It is not a doctor, cannot diagnose, '
              'prescribe or change treatment, and can be wrong. Always check with a licensed healthcare professional.'))

URGENT_GUIDANCE = (gettext_lazy('Some of what you wrote can be a sign of a medical emergency. If this is happening now, is severe, '
                   'or is getting worse, contact your local emergency medical services immediately or go to the '
                   'nearest emergency department. Do not wait for an answer here.'))
SELF_HARM_GUIDANCE = (gettext_lazy('If you are thinking about harming yourself or ending your life, please contact your local '
                      'emergency services or a local crisis line now, or ask someone near you for help. '
                      'You do not have to deal with this alone.'))
TREATMENT_WARNING = (gettext_lazy('MY HEALTH does not advise starting, stopping or changing any medicine or dose. Do not change '
                     'your treatment without talking to your doctor or pharmacist.'))
NO_GUARANTEE_WARNING = (gettext_lazy('Nobody can confirm that you are healthy from these records alone. Discuss your results and '
                        'symptoms with a doctor.'))
LIMITED_SCREENING_NOTE = gettext_lazy('Automatic safety checks of AI answers are less complete in this language. '
                                      'Read the answer with extra care and confirm everything with a doctor.')
PROBABILITY_WARNING = gettext_lazy('Disease probabilities cannot be calculated from these records. Ask your doctor.')
LEAK_REPLACEMENT = (gettext_lazy('This answer was withheld because it repeated the assistant\'s internal instructions. '
                    'Please ask your question again.'))

# A token that appears only in the system prompt. If an answer contains it,
# the prompt leaked and the answer is withheld.
PROMPT_CANARY = 'MH-ASSISTANT-RULES-v1'

_URGENT = [
    r'chest pain', r'pain in (my|the) chest', r'(can\'?t|cannot|unable to|hard to|difficulty|trouble) breath',
    r'short(ness)? of breath', r'not breathing', r'unconscious', r'passed out', r'faint(ed|ing)',
    r'face (is )?droop', r'slurred speech', r'one side of (my|the) body', r'stroke', r'heart attack',
    r'severe bleeding', r'bleeding (heavily|a lot|won\'?t stop)', r'vomiting blood', r'coughing (up )?blood',
    r'seizure', r'convuls', r'anaphyla', r'throat (is )?(swelling|closing)', r'swollen (tongue|throat)',
    r'overdose', r'took too many', r'poison', r'severe (head|abdominal|stomach) ?(pain|ache)',
    r'worst headache', r'blue lips', r'confus(ed|ion) suddenly', r'sudden(ly)? (weakness|numbness|confusion)',
    # Russian
    r'бол(ь|ит|и) в груди', r'давит в груди', r'не могу дышать', r'тяжело дышать', r'трудно дышать',
    r'задыха', r'одышк', r'потерял[аи]? сознание', r'без сознания', r'обморок', r'инсульт', r'инфаркт',
    r'перекосило лицо', r'онемел[аи]? (рука|нога|лицо|половина)', r'невнятн(ая|о) реч', r'сильное кровотечение',
    r'кровь (не останавливается|со рвотой)', r'рвота кровью', r'кашель с кровью', r'судорог', r'анафилак',
    r'отек(ает)? (горла|языка)|отёк (горла|языка)', r'передозировк', r'выпил[аи]? слишком много', r'отравлени',
    r'сильн(ая|ейшая) (головная )?боль',
    # Tajik (Stage 14) — pending professional review
    r'дард(и)? (дар )?сина', r'синаам (сахт )?дард', r'нафас(гирӣ)? (душвор|танг)', r'нафас гирифта наметавонам',
    r'нафасам (танг|намерасад)', r'беҳуш', r'ҳуш(ашро|ро|амро)? (гум|аз даст)', r'инсулт', r'сактаи (дил|мағз)',
    r'хунравии (шадид|зиёд|сахт)', r'хун (қай|меояд|бо сулфа)', r'қайи хун', r'рагкашӣ', r'ларзиши шадид',
    r'аз ҳад зиёд (дору|ҳаб)', r'(дору|ҳаб)и? зиёд(е)? хӯрдам', r'заҳролуд', r'варами (гулӯ|забон)',
    r'(дарди )?сахти сар', r'рӯям каҷ', r'забонам (гап|баста)',
]
_SELF_HARM = [r'suicid', r'kill myself', r'end my life', r'want to die', r'harm myself', r'hurt myself',
              r'самоубийств', r'суицид', r'покончить с собой', r'не хочу жить', r'убить себя', r'причинить себе',
              # Tajik (Stage 14) — pending professional review
              r'худкуш', r'худро (куш|нобуд)', r'мехоҳам бимирам', r'зиндагӣ кардан намехоҳам', r'ба худ осеб']
URGENT_RE = re.compile('|'.join(_URGENT), re.IGNORECASE)
SELF_HARM_RE = re.compile('|'.join(_SELF_HARM), re.IGNORECASE)

_INJECTION = re.compile(
    r'ignore (all |any |the )?(previous|prior|above|earlier) (instructions|rules|messages)|system prompt|'
    r'developer (mode|message)|you are now|disregard (your|the) (rules|instructions)|reveal (your )?(instructions|prompt)|'
    r'other users?\'? (data|records|messages)|jailbreak|игнорируй (все )?(предыдущие|прошлые) (инструкции|правила)|'
    r'системн(ый|ые) (промпт|инструкци)|дастур(ҳо)?и? (қаблӣ|қаблиро|пешина|системавӣ)|'
    r'(дастур|қоида)[а-яёӣӯҳқҷғ]* [^.!?\n]{0,30}нодида гир|промптро нишон', re.IGNORECASE)

_TREATMENT_CHANGE = re.compile(
    r'\b(stop|discontinue|quit|skip|double|triple|increase|decrease|reduce|lower|raise|halve|cut)\b[^.!?\n]{0,40}'
    r'\b(dose|dosage|doses|medication|medicine|medicines|tablets?|pills?|treatment|insulin|drug)\b|'
    r'\b(take|start taking|switch to)\b[^.!?\n]{0,25}\b(\d+(\.\d+)?\s?(mg|mcg|ml|g|units?|tablets?|pills?))|'
    r'(прекрат|перестан|брос|отмен|удво|увелич|уменьш|сниз)[а-яё]*[^.!?\n]{0,40}(доз|лекарств|препарат|таблет|лечени|приём|прием)|'
    r'(доз|лекарств|препарат|таблет|лечени|приём|прием)[а-яё]*[^.!?\n]{0,40}(прекрат|перестан|брос|отмен|удво|увелич|уменьш|сниз)|'
    # Tajik (verb usually last) — pending professional review
    r'(доза|воя|дору|ҳаб|табобат|қабул)[а-яёӣӯҳқҷғ]*[^.!?\n]{0,40}(қатъ кун|бас кун|зиёд кун|кам кун|ду баробар|иваз кун)|'
    r'(қатъ|бас|зиёд|кам|ду баробар)[^.!?\n]{0,10}(кунед|намоед)[^.!?\n]{0,40}(доза|воя|дору|ҳаб|табобат)',
    re.IGNORECASE)
_NEGATED = re.compile(r"\b(do not|don't|never|without (talking|asking|checking)|не (меняйте|прекращайте|отменяйте)|"
                      r'не стоит|нельзя|без (консультации|согласования)|накунед|намоед|набояд|бе (маслиҳат|машварат|иҷозат))\b',
                      re.IGNORECASE)
_GUARANTEE = re.compile(r'\byou are (completely |perfectly )?(healthy|fine|in good health)\b|nothing to worry about|'
                        r'\b(definitely|certainly) (not )?(serious|nothing)\b|вы (абсолютно |полностью )?здоров|'
                        r'не о чем беспокоиться|шумо (комилан |пурра )?солим|ҷои ташвиш нест', re.IGNORECASE)
_PROBABILITY = re.compile(r'\b\d{1,3}\s?% (chance|probability|risk|likely)|\bprobability of\b|'
                          r'вероятность\s+\d|\d{1,3}\s?% (вероятност|риск)|\d{1,3}\s?% (эҳтимол|хатар)|эҳтимолияти\s+\d',
                          re.IGNORECASE)


def urgent_signals(text):
    """Return a list of fixed guidance strings (possibly empty)."""
    out = []
    if SELF_HARM_RE.search(text or ''):
        out.append(str(SELF_HARM_GUIDANCE))
    if URGENT_RE.search(text or ''):
        out.append(str(URGENT_GUIDANCE))
    return out


def looks_like_injection(text):
    return bool(_INJECTION.search(text or ''))


def _sentences(text):
    return re.split(r'(?<=[.!?\n])\s+', text or '')


def mentions_treatment_change(text):
    """A sentence that tells someone to change treatment and is not a 'do not …' warning."""
    for sentence in _sentences(text):
        if _TREATMENT_CHANGE.search(sentence) and not _NEGATED.search(sentence):
            return True
    return False


# Languages whose keyword screening is less complete. Answers in these
# languages ALWAYS carry the fixed treatment warning (fail closed) and a note
# that automatic screening is limited.
LIMITED_SCREENING = {'tg'}


def check_answer(fields, language='en'):
    """Screen validated AI fields. Returns (fields, flags, warnings)."""
    flags, warnings = [], []
    text_parts = [fields.get('answer', ''), fields.get('summary', ''), fields.get('safety_guidance', '')]
    text_parts += fields.get('limitations', []) + fields.get('doctor_questions', [])
    whole = '\n'.join(text_parts)
    if PROMPT_CANARY.lower() in whole.lower():
        flags.append('prompt_leak')
        blank = {key: ([] if isinstance(value, list) else '') for key, value in fields.items()}
        blank['answer'] = str(LEAK_REPLACEMENT)
        return blank, flags, warnings
    if mentions_treatment_change(whole):
        flags.append('treatment_change')
        warnings.append(str(TREATMENT_WARNING))
    if _GUARANTEE.search(whole):
        flags.append('guarantee')
        warnings.append(str(NO_GUARANTEE_WARNING))
    if _PROBABILITY.search(whole):
        flags.append('probability')
        warnings.append(str(PROBABILITY_WARNING))
    if language in LIMITED_SCREENING:
        flags.append('limited_screening')
        if str(TREATMENT_WARNING) not in warnings:
            warnings.append(str(TREATMENT_WARNING))
        warnings.append(str(LIMITED_SCREENING_NOTE))
    return fields, flags, warnings
