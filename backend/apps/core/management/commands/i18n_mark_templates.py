"""One-off codemod (Stage 14): mark visible template text for translation.

    python manage.py i18n_mark_templates [--dry-run] [paths…]

Scans each template with a small scanner that understands Django tags,
variables and comments, HTML tags/attributes, <script>/<style> and
{% verbatim %}/{% comment %}. Every phrase (text between HTML tags or block
tags, possibly with {{ variables }}) that contains letters becomes:

* {% translate "…" %}                     — plain text;
* {% blocktranslate with a=expr %}…{% endblocktranslate %}   — with variables;
* {% blocktranslate count counter=N … %}…{% plural %}…{% endblocktranslate %}
                                            — when a variable uses |pluralize.

aria-label / title / placeholder / alt values are marked too, and string
literals in tag arguments (include … with x='…', |default:"…") become _("…").
Medical units and data are never touched: only literal template text is
marked; values come from variables at run time. Idempotent: text already
inside translate/blocktranslate is left alone.
"""

import re
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand

LETTERS = re.compile(r'[A-Za-z]{2,}')
SKIP_PHRASES = {'mmHg', 'bpm', 'kg', 'cm', 'h', 'min', 'DEMO', 'MY HEALTH', 'OK', 'Rx', 'Lab', 'PDF', 'CSV', 'API',
                'JPG', 'PNG', 'WebP', 'SVG', 'AI', 'ID', 'e.g.'}
ATTRS = ('aria-label', 'title', 'placeholder', 'alt')
VOID_SCAN_TAGS = ('script', 'style', 'pre', 'textarea')


def _name(expr, used):
    base = expr.split('|')[0].strip().split('.')[-1]
    base = re.sub(r'\W', '_', base) or 'value'
    if base[0].isdigit():
        base = 'v_' + base
    if base in ('count', 'counter', 'plural', 'with', 'context', 'asvar', 'trimmed'):
        base += '_value'
    name, i = base, 2
    while name in used and used[name] != expr:
        name, i = f'{base}_{i}', i + 1
    used[name] = expr
    return name


def _quote(text):
    if '"' not in text:
        return f'"{text}"'
    if "'" not in text:
        return f"'{text}'"
    return None


class Phrase:
    def __init__(self):
        self.parts = []          # ('text', str) | ('var', expr)

    def add_text(self, s):
        if self.parts and self.parts[-1][0] == 'text':
            self.parts[-1] = ('text', self.parts[-1][1] + s)
        else:
            self.parts.append(('text', s))

    def render(self, log):
        raw = ''.join(p[1] if p[0] == 'text' else '{{ ' + p[1] + ' }}' for p in self.parts)
        text_only = ''.join(p[1] for p in self.parts if p[0] == 'text')
        if not LETTERS.search(text_only):
            return raw
        lead = re.match(r'\s*', raw).group(0)
        trail = re.search(r'\s*$', raw).group(0)
        parts = list(self.parts)
        # strip outer whitespace from first/last text parts
        if parts and parts[0][0] == 'text':
            parts[0] = ('text', parts[0][1].lstrip())
        if parts and parts[-1][0] == 'text':
            parts[-1] = ('text', parts[-1][1].rstrip())
        parts = [p for p in parts if not (p[0] == 'text' and p[1] == '')]
        core = ''.join(p[1] if p[0] == 'text' else '{{ ' + p[1] + ' }}' for p in parts)
        norm = re.sub(r'\s+', ' ', core)
        if norm in SKIP_PHRASES or re.fullmatch(r'[\W\d_]*(DEMO|MY HEALTH|mmHg|bpm|kg|cm)[\W\d_]*', norm):
            return raw
        vars_ = [p[1].strip() for p in parts if p[0] == 'var']
        if not vars_:
            q = _quote(norm)
            if q is None:
                log.append(('quote', norm))
                return raw
            return f'{lead}{{% translate {q} %}}{trail}'
        plural = [v for v in vars_ if re.search(r'\|\s*pluralize', v)]
        counts = {re.split(r'\|\s*pluralize', v)[0].strip() for v in plural}
        if len(counts) > 1:
            log.append(('multi-plural', norm))
            return raw
        used, withs, single, plural_text = {}, [], [], []
        count_expr = next(iter(counts)) if counts else None
        for kind, value in parts:
            if kind == 'text':
                txt = re.sub(r'\s+', ' ', value)
                single.append(txt)
                plural_text.append(txt)
                continue
            expr = value.strip()
            if count_expr is not None and re.split(r'\|\s*pluralize', expr)[0].strip() == count_expr and \
                    re.search(r'\|\s*pluralize', expr):
                arg = re.search(r'pluralize\s*:\s*["\']([^"\']*)["\']', expr)
                suffixes = (arg.group(1).split(',') if arg else ['s'])
                if len(suffixes) == 1:
                    suffixes = ['', suffixes[0]]
                single.append(suffixes[0])
                plural_text.append(suffixes[1])
                continue
            if count_expr is not None and expr == count_expr:
                single.append('{{ counter }}')
                plural_text.append('{{ counter }}')
                continue
            name = _name(expr, used)
            if name != expr:
                withs.append(f'{name}={expr}')
            single.append('{{ ' + name + ' }}')
            plural_text.append('{{ ' + name + ' }}')
        with_clause = (' with ' + ' '.join(withs)) if withs else ''
        if count_expr is not None:
            return (f'{lead}{{% blocktranslate count counter={count_expr}{with_clause} trimmed %}}'
                    f'{"".join(single)}{{% plural %}}{"".join(plural_text)}{{% endblocktranslate %}}{trail}')
        return f'{lead}{{% blocktranslate{with_clause} trimmed %}}{"".join(single)}{{% endblocktranslate %}}{trail}'


def mark_tag_literals(tag):
    """Inside {% … %} / {{ … }}: include … with x='Text' → x=_('Text'); default:"Text" → default:_("Text")."""
    if re.match(r'\{%\s*(translate|trans|blocktranslate|blocktrans|endblocktranslate|plural|url|static|load|block|'
                r'extends|csrf_token|now|comment|verbatim)\b', tag):
        return tag
    def repl(m):
        key, q, val = m.group(1), m.group(2), m.group(3)
        if LETTERS.search(val) and not val.startswith(('/', 'http', '#')) and val not in SKIP_PHRASES \
                and not re.fullmatch(r'[a-z0-9_\-./:]+', val):
            return f'{key}_({q}{val}{q})'
        return m.group(0)
    return re.sub(r'((?:\bwith\s+|\s)\w+=|default:|default_if_none:)(["\'])([^"\']*)\2', repl, tag)


def find_close(src, pos, opener, closer):
    end = src.find(closer, pos + len(opener))
    return len(src) if end < 0 else end + len(closer)


def scan_html_tag(src, pos):
    """Return end index of an HTML tag starting at pos ('<'), skipping template tags and quotes."""
    i, quote = pos + 1, None
    while i < len(src):
        if src.startswith('{%', i):
            i = find_close(src, i, '{%', '%}')
            continue
        if src.startswith('{{', i):
            i = find_close(src, i, '{{', '}}')
            continue
        c = src[i]
        if quote:
            if c == quote:
                quote = None
        elif c in '"\'':
            quote = c
        elif c == '>':
            return i + 1
        i += 1
    return len(src)


def mark_attributes(tag, log):
    def repl(m):
        attr, q, val = m.group(1), m.group(2), m.group(3)
        if '{%' in val or '{{' in val or not LETTERS.search(val) or val in SKIP_PHRASES:
            return m.group(0)
        inner = '"' if q == "'" else "'"
        if inner in val:
            log.append(('attr-quote', val))
            return m.group(0)
        return f'{attr}={q}{{% translate {inner}{val}{inner} %}}{q}'
    return re.sub(r'\b(' + '|'.join(ATTRS) + r')=(["\'])([^"\']*)\2', repl, tag)


def transform(src, log):
    out, phrase, i = [], Phrase(), 0

    def flush():
        nonlocal phrase
        if phrase.parts:
            out.append(phrase.render(log))
        phrase = Phrase()

    in_trans = 0
    while i < len(src):
        if src.startswith('{#', i):
            flush()
            j = find_close(src, i, '{#', '#}')
            out.append(src[i:j]); i = j; continue
        m = re.match(r'\{%\s*(comment|verbatim)\b', src[i:])
        if m:
            flush()
            end_tag = re.compile(r'\{%\s*end' + m.group(1) + r'\s*%\}')
            e = end_tag.search(src, i)
            j = e.end() if e else len(src)
            out.append(src[i:j]); i = j; continue
        if src.startswith('{%', i):
            flush()
            j = find_close(src, i, '{%', '%}')
            tag = src[i:j]
            if re.match(r'\{%\s*(blocktranslate|blocktrans)\b', tag):
                in_trans += 1
            if re.match(r'\{%\s*(endblocktranslate|endblocktrans)\b', tag):
                in_trans -= 1
            out.append(mark_tag_literals(tag) if not in_trans else tag); i = j; continue
        if src.startswith('{{', i):
            j = find_close(src, i, '{{', '}}')
            expr = src[i + 2:j - 2].strip()
            if in_trans:
                out.append(src[i:j])
            else:
                phrase.parts.append(('var', mark_tag_literals('{{ ' + expr + ' }}')[3:-3].strip()))
            i = j; continue
        if src.startswith('<!--', i):
            flush()
            j = find_close(src, i, '<!--', '-->')
            out.append(src[i:j]); i = j; continue
        m = re.match(r'<(' + '|'.join(VOID_SCAN_TAGS) + r')\b', src[i:], re.I)
        if m:
            flush()
            j = scan_html_tag(src, i)
            close = re.compile(r'</' + m.group(1) + r'\s*>', re.I).search(src, j)
            k = close.end() if close else len(src)
            out.append(mark_attributes(src[i:j], log) + src[j:k])      # contents copied unchanged
            i = k; continue
        if src[i] == '<' and i + 1 < len(src) and (src[i + 1].isalpha() or src[i + 1] in '/!'):
            flush()
            j = scan_html_tag(src, i)
            out.append(mark_attributes(src[i:j], log) if not in_trans else src[i:j]); i = j; continue
        if in_trans:
            out.append(src[i]); i += 1; continue
        phrase.add_text(src[i]); i += 1
    flush()
    return ''.join(out)


def add_load(src):
    if re.search(r'\{%\s*load\s+[^%]*\bi18n\b', src):
        return src
    m = re.match(r'(\s*\{%\s*extends\s[^%]*%\})', src)
    if m:
        return src[:m.end()] + '\n{% load i18n %}' + src[m.end():]
    return '{% load i18n %}' + src


class Command(BaseCommand):
    help = 'Mark visible template text for translation (Stage 14 codemod).'

    def add_arguments(self, parser):
        parser.add_argument('paths', nargs='*')
        parser.add_argument('--dry-run', action='store_true')

    def handle(self, *args, **options):
        base = Path(settings.BASE_DIR)
        paths = [Path(p) for p in options['paths']] or sorted(
            list(base.glob('apps/*/templates/**/*.html')) + list(base.glob('templates/**/*.html')))
        changed = 0
        for path in paths:
            src = path.read_text(encoding='utf-8')
            log = []
            new = transform(src, log)
            if new != src:
                new = add_load(new)
                changed += 1
                if not options['dry_run']:
                    path.write_text(new, encoding='utf-8')
            for kind, text in log:
                self.stdout.write(f'SKIPPED ({kind}) {path.relative_to(base)}: {text[:90]}')
        self.stdout.write(f'{changed} template(s) changed.')
