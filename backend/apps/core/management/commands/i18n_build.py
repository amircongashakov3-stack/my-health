"""Build translation catalogs without GNU gettext (Stage 14).

    python manage.py i18n_build            # extract → merge → write .po → compile .mo → coverage report
    python manage.py i18n_build --export DIR   # also write missing msgids per language/module for translators

* Extraction: templates through Django's own ``templatize`` (the same step
  ``makemessages`` uses), Python files with the ``tokenize`` module, JavaScript
  with a strict pattern for ``gettext``/``ngettext``/``interpolate``.
* Translations are authored in ``locale_src/<lang>/*.json`` ({msgid: msgstr} or
  {msgid: [forms…]} for plurals) and merged into
  ``locale/<lang>/LC_MESSAGES/django.po`` and ``djangojs.po``; ``.mo`` files are
  compiled with polib. An entry without a translation stays EMPTY (English is
  shown) and is counted as missing — never as translated.
* ``docs/i18n-coverage.md`` lists coverage per language and per module.
"""

import ast
import io
import json
import re
import tokenize
from collections import defaultdict
from pathlib import Path

import polib
from django.conf import settings
from django.core.management.base import BaseCommand
from django.utils.translation.template import templatize

FUNCS = {'gettext': 's', 'gettext_lazy': 's', 'gettext_noop': 's', '_': 's', 'ngettext': 'p', 'ngettext_lazy': 'p',
         'pgettext': 'c', 'pgettext_lazy': 'c', 'npgettext': 'cp', 'npgettext_lazy': 'cp'}
PLURALS = {
    'ru': 'nplurals=3; plural=(n%10==1 && n%100!=11 ? 0 : n%10>=2 && n%10<=4 && (n%100<10 || n%100>=20) ? 1 : 2);',
    'tg': 'nplurals=2; plural=(n != 1);',
    'en': 'nplurals=2; plural=(n != 1);',
}
NPLURALS = {'ru': 3, 'tg': 2, 'en': 2}


def python_strings(src):
    """Yield (kind, args, lineno) for gettext-family calls with literal arguments."""
    try:
        tokens = list(tokenize.generate_tokens(io.StringIO(src).readline))
    except (tokenize.TokenError, IndentationError, SyntaxError):
        return
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if tok.type == tokenize.NAME and tok.string in FUNCS and i + 1 < len(tokens) and tokens[i + 1].string == '(':
            prev = tokens[i - 1].string if i else ''
            if prev in ('.', 'def'):
                i += 1
                continue
            args, current, j, depth = [], [], i + 2, 1
            while j < len(tokens) and depth:
                t = tokens[j]
                if t.string in '([{':
                    depth += 1
                elif t.string in ')]}':
                    depth -= 1
                    if depth == 0:
                        break
                if depth == 1 and t.string == ',':
                    args.append(current)
                    current = []
                elif t.type not in (tokenize.NL, tokenize.NEWLINE, tokenize.COMMENT):
                    current.append(t)
                j += 1
            args.append(current)
            literals = []
            for arg in args:
                if arg and all(t.type == tokenize.STRING for t in arg):
                    try:
                        literals.append(''.join(ast.literal_eval(t.string) for t in arg))
                    except (ValueError, SyntaxError):
                        literals.append(None)
                else:
                    literals.append(None)
            yield FUNCS[tok.string], literals, tok.start[0]
            i = j
        i += 1


def entries_from(kind, literals):
    if kind == 's' and literals and literals[0]:
        return literals[0], None, None
    if kind == 'p' and len(literals) >= 2 and literals[0] and literals[1]:
        return literals[0], literals[1], None
    if kind == 'c' and len(literals) >= 2 and literals[0] and literals[1]:
        return literals[1], None, literals[0]
    if kind == 'cp' and len(literals) >= 3 and all(literals[:3]):
        return literals[1], literals[2], literals[0]
    return None


JS_CALL = re.compile(r"""(?<![\w.])(gettext|ngettext|pgettext|t)\(\s*(['"])((?:\\.|(?!\2).)*)\2(?:\s*,\s*(['"])((?:\\.|(?!\4).)*)\4)?""")


def module_of(path, base):
    parts = Path(path).relative_to(base).parts
    if parts[0] == 'apps':
        return parts[1]
    if parts[0] == 'backend_2':
        return 'sleep' if len(parts) > 2 and parts[1] == 'son' else 'backend_2'
    if parts[0] == 'templates':
        return 'core'
    if parts[0] == 'static':
        return 'javascript'
    return parts[0]


def extract(base):
    found = {'django': {}, 'djangojs': {}}

    def add(domain, msgid, plural, ctx, ref):
        key = (ctx, msgid)
        entry = found[domain].setdefault(key, {'msgid': msgid, 'plural': plural, 'ctx': ctx, 'refs': set()})
        entry['refs'].add(ref)
        if plural and not entry['plural']:
            entry['plural'] = plural

    templates = sorted(list(base.glob('apps/*/templates/**/*.html')) + list(base.glob('templates/**/*.html'))
                       + list(base.glob('backend_2/**/templates/**/*.html')))
    for path in templates:
        src = path.read_text(encoding='utf-8')
        code = templatize(src, origin=str(path))
        for kind, literals, line in python_strings(code):
            e = entries_from(kind, literals)
            if e:
                add('django', *e, f'{path.relative_to(base)}')
    pys = sorted(p for p in list(base.glob('apps/**/*.py')) + list(base.glob('backend_2/**/*.py'))
                 if 'migrations' not in p.parts and 'tests' not in p.name and 'management' not in p.parts)
    pys += [base / 'config' / 'settings.py']
    for path in pys:
        for kind, literals, line in python_strings(path.read_text(encoding='utf-8')):
            e = entries_from(kind, literals)
            if e:
                add('django', *e, f'{path.relative_to(base)}')
    for path in sorted(base.glob('static/js/*.js')):
        src = path.read_text(encoding='utf-8')
        for m in JS_CALL.finditer(src):
            func, msgid, plural = m.group(1), m.group(3), m.group(5)
            msgid = bytes(msgid, 'utf-8').decode('unicode_escape') if '\\' in msgid else msgid
            if func == 'ngettext':
                add('djangojs', msgid, plural, None, f'{path.relative_to(base)}')
            elif func in ('gettext', 't'):        # ``t`` = local alias of gettext in our scripts
                add('djangojs', msgid, None, None, f'{path.relative_to(base)}')
    return found


def load_sources(base, lang):
    merged = {}
    folder = base / 'locale_src' / lang
    for path in sorted(folder.glob('*.json')) if folder.exists() else []:
        data = json.loads(path.read_text(encoding='utf-8'))
        for k, v in data.items():
            if k.startswith('//'):
                continue
            merged[k] = v
    return merged


PLACEHOLDER = re.compile(r'%\([a-zA-Z_][\w]*\)[sd]|\{[a-zA-Z_][\w]*(?:![rsa])?(?::[^{}]*)?\}|%[sd]')


def check_entry(msgid, value):
    """Placeholders must match exactly; no HTML markup may be added by a translation."""
    problems = []
    forms = value if isinstance(value, list) else [value]
    for form in forms:
        if sorted(PLACEHOLDER.findall(msgid)) != sorted(PLACEHOLDER.findall(form)) and \
                not (isinstance(value, list) and set(PLACEHOLDER.findall(form)) <= set(PLACEHOLDER.findall(msgid))):
            problems.append('placeholders differ')
        if re.search(r'<\s*\w', form) and not re.search(r'<\s*\w', msgid):
            problems.append('markup added')
        if re.search(r'javascript:|on\w+\s*=', form, re.I):
            problems.append('unsafe text')
    return problems


class Command(BaseCommand):
    help = 'Extract, merge and compile translation catalogs; write docs/i18n-coverage.md.'

    def add_arguments(self, parser):
        parser.add_argument('--export', help='Write missing msgids per language and module into this folder.')

    def handle(self, *args, **options):
        base = Path(settings.BASE_DIR)
        found = extract(base)
        report = {}
        languages = [code for code, _ in settings.LANGUAGES if code != 'en']
        for lang in languages:
            source = load_sources(base, lang)
            stats = defaultdict(lambda: {'total': 0, 'translated': 0, 'missing': []})
            problems = []
            for domain, entries in found.items():
                po = polib.POFile(wrapwidth=0)
                po.metadata = {'Project-Id-Version': 'MY HEALTH', 'Language': lang, 'MIME-Version': '1.0',
                               'Content-Type': 'text/plain; charset=UTF-8', 'Content-Transfer-Encoding': '8bit',
                               'Plural-Forms': PLURALS[lang]}
                for (ctx, msgid), e in sorted(entries.items(), key=lambda kv: (kv[0][1].lower(), kv[0][0] or '')):
                    value = source.get(msgid if ctx is None else f'{ctx}\u0004{msgid}')
                    entry = polib.POEntry(msgid=msgid, msgctxt=ctx, occurrences=[(r, '') for r in sorted(e['refs'])])
                    ok = False
                    if e['plural']:
                        entry.msgid_plural = e['plural']
                        forms = value if isinstance(value, list) else None
                        if forms and len(forms) == NPLURALS[lang] and all(forms):
                            entry.msgstr_plural = {i: f for i, f in enumerate(forms)}
                            ok = True
                        else:
                            entry.msgstr_plural = {i: '' for i in range(NPLURALS[lang])}
                    elif isinstance(value, str) and value:
                        entry.msgstr = value
                        ok = True
                    if ok:
                        issues = check_entry(msgid, value)
                        if issues:
                            problems.append((msgid, issues))
                            entry.msgstr, entry.msgstr_plural = '', ({i: '' for i in range(NPLURALS[lang])}
                                                                     if e['plural'] else {})
                            entry.flags.append('fuzzy')
                            ok = False
                    if PLACEHOLDER.search(msgid) and ('%(' in msgid or re.search(r'%[sd]', msgid)):
                        entry.flags.append('python-format')
                    po.append(entry)
                    modules = {module_of(base / r, base) for r in e['refs']}
                    for module in modules:
                        stats[module]['total'] += 1
                        if ok:
                            stats[module]['translated'] += 1
                        else:
                            stats[module]['missing'].append((msgid if ctx is None else f'{ctx}\u0004{msgid}', bool(e['plural'])))
                out = base / 'locale' / lang / 'LC_MESSAGES'
                out.mkdir(parents=True, exist_ok=True)
                po.save(str(out / f'{domain}.po'))
                po.save_as_mofile(str(out / f'{domain}.mo'))
            report[lang] = (stats, problems)
            if options.get('export'):
                folder = Path(options['export']) / lang
                folder.mkdir(parents=True, exist_ok=True)
                for module, s in stats.items():
                    if s['missing']:
                        (folder / f'{module}.json').write_text(json.dumps({m: ([''] * NPLURALS[lang] if pl else '') for m, pl in sorted(set(s['missing']))},
                                                                          ensure_ascii=False, indent=1), encoding='utf-8')
        self._write_report(base, found, report)

    def _write_report(self, base, found, report):
        lines = ['# Translation coverage (generated by `python manage.py i18n_build`)', '',
                 'English is the source language. An entry counts as translated only if the catalog has a real '
                 'translation (all plural forms filled); English fallback is counted as **missing**. Entries whose '
                 'placeholders or markup do not match the source are rejected and counted as fuzzy/missing.', '']
        total_entries = sum(len(v) for v in found.values())
        lines.append(f'Source entries: **{total_entries}** ({len(found["django"])} server, '
                     f'{len(found["djangojs"])} JavaScript).')
        lines.append('')
        lines.append('| Language | Translated | Missing | Rejected (fuzzy) | Coverage |')
        lines.append('|---|---|---|---|---|')
        for lang, (stats, problems) in report.items():
            # count unique entries per language (an entry referenced from several modules counts once)
            translated = missing = 0
            for domain, entries in found.items():
                po = polib.pofile(str(base / 'locale' / lang / 'LC_MESSAGES' / f'{domain}.po'))
                translated += len(po.translated_entries())
                missing += len(po.untranslated_entries()) + len(po.fuzzy_entries())
            total = translated + missing
            lines.append(f'| {lang} | {translated} | {missing} | {len(problems)} | '
                         f'{(translated * 100 / total if total else 0):.1f} % |')
        lines.append('')
        for lang, (stats, problems) in report.items():
            lines.append(f'## {lang} — by module')
            lines.append('')
            lines.append('| Module | Translated / total | Coverage |')
            lines.append('|---|---|---|')
            for module in sorted(stats):
                s = stats[module]
                pct = s['translated'] * 100 / s['total'] if s['total'] else 100
                lines.append(f'| {module} | {s["translated"]} / {s["total"]} | {pct:.1f} % |')
            lines.append('')
            if problems:
                lines.append(f'Rejected entries ({len(problems)}):')
                for msgid, issues in problems[:50]:
                    lines.append(f'- `{msgid[:80]}` — {", ".join(issues)}')
                lines.append('')
        (base.parent / 'docs' / 'i18n-coverage.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')
        self.stdout.write('\n'.join(lines[:12 + len(report)]))
