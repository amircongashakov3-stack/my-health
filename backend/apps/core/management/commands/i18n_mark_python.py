"""One-off codemod (Stage 14): mark user-facing Python strings for translation.

    python manage.py i18n_mark_python [--dry-run] [paths…]

Wraps string literals (and f-strings, converted to ``gettext('… {x}').format(x=…)``)
in these contexts only:

* ``messages.<level>(request, TEXT)``;
* ``ValidationError(TEXT | {field: TEXT})`` and ``raise <X>Error|Denied|Forbidden|
  Conflict|RateLimited|Unavailable|Failed|Required|Limited(TEXT)``;
* keyword arguments ``label=``, ``help_text=``, ``empty_label=``, ``title=``,
  ``body=``, ``preview_title=``, ``preview_body=``;
* ``self.fields[…].label|help_text|empty_label = TEXT``;
* labels of ``models.TextChoices`` members (``NAME = 'value', 'Label'``).

Module/class level → ``gettext_lazy``; inside functions → ``gettext``.
Explicit names are imported (the code base uses ``_`` as a throwaway).
Machine values (choice values, codes, keys) are never touched.
"""

import ast
import re
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand

LETTERS = re.compile(r'[A-Za-z]{2,}')
EXC = re.compile(r'(Error|Denied|Forbidden|Conflict|RateLimited|Unavailable|Failed|Required|Limited)$')
KWARGS = {'label', 'help_text', 'empty_label', 'title', 'body', 'preview_title', 'preview_body'}
FIELD_ATTRS = {'label', 'help_text', 'empty_label'}


def _placeholder(node, used):
    if isinstance(node, ast.Name):
        base = node.id
    elif isinstance(node, ast.Attribute):
        base = node.attr
    elif isinstance(node, ast.Call) and isinstance(node.func, (ast.Name, ast.Attribute)):
        base = (node.func.id if isinstance(node.func, ast.Name) else node.func.attr)
    else:
        base = 'value'
    base = re.sub(r'\W', '_', base).strip('_') or 'value'
    import keyword
    if keyword.iskeyword(base) or base in ('format', 'self'):
        base += '_value'
    name, i = base, 2
    while name in used:
        name, i = f'{base}{i}', i + 1
    used.add(name)
    return name


class Collector(ast.NodeVisitor):
    def __init__(self, src):
        self.src = src
        self.targets = []       # (node, lazy)
        self.depth = 0          # function nesting
        self.class_stack = []

    # ---- scopes
    def visit_FunctionDef(self, node):
        self.depth += 1
        self.generic_visit(node)
        self.depth -= 1

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_Lambda(self, node):
        self.depth += 1
        self.generic_visit(node)
        self.depth -= 1

    def visit_ClassDef(self, node):
        bases = {ast.unparse(b) for b in node.bases}
        self.class_stack.append(any(b.endswith(('TextChoices', 'IntegerChoices')) for b in bases))
        self.generic_visit(node)
        self.class_stack.pop()

    @property
    def lazy(self):
        return self.depth == 0

    def add(self, node):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and LETTERS.search(node.value):
            self.targets.append((node, self.lazy))
        elif isinstance(node, ast.JoinedStr):
            text = ''.join(v.value for v in node.values if isinstance(v, ast.Constant))
            if LETTERS.search(text):
                self.targets.append((node, self.lazy))
        elif isinstance(node, ast.Dict):
            for v in node.values:
                self.add(v)
        elif isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            self.add(node.left)
            self.add(node.right)
        elif isinstance(node, ast.IfExp):
            self.add(node.body)
            self.add(node.orelse)

    # ---- contexts
    def visit_Assign(self, node):
        if self.class_stack and self.class_stack[-1] and isinstance(node.value, ast.Tuple) \
                and len(node.value.elts) == 2:
            self.add(node.value.elts[1])
        for t in node.targets:
            if isinstance(t, ast.Attribute) and t.attr in FIELD_ATTRS and 'fields[' in ast.unparse(t):
                self.add(node.value)
        self.generic_visit(node)

    def visit_Call(self, node):
        func = ast.unparse(node.func)
        if re.fullmatch(r'messages\.(success|error|info|warning|debug)', func) and len(node.args) >= 2:
            self.add(node.args[1])
        if func.split('.')[-1] == 'ValidationError' and node.args:
            self.add(node.args[0])
        for kw in node.keywords:
            if kw.arg in KWARGS:
                self.add(kw.value)
        self.generic_visit(node)

    def visit_Raise(self, node):
        exc = node.exc
        if isinstance(exc, ast.Call) and EXC.search(ast.unparse(exc.func).split('.')[-1]) and exc.args:
            self.add(exc.args[0])
        self.generic_visit(node)


def offsets(src):
    starts, pos = [0], 0
    for line in src.splitlines(keepends=True):
        pos += len(line)
        starts.append(pos)
    return starts


def replacement(src, node, lazy):
    fn = 'gettext_lazy' if lazy else 'gettext'
    segment = ast.get_source_segment(src, node)
    if isinstance(node, ast.Constant):
        if segment.startswith(('gettext', 'ngettext')):
            return None
        return f'{fn}({segment})'
    # f-string → gettext('… {name}').format(name=expr)
    used, pieces, kwargs = set(), [], []
    for v in node.values:
        if isinstance(v, ast.Constant):
            pieces.append(v.value.replace('{', '{{').replace('}', '}}'))
        else:
            expr = v.value
            name = _placeholder(expr, used)
            spec = ''
            if v.format_spec is not None:
                spec = ':' + ''.join(x.value if isinstance(x, ast.Constant) else '' for x in v.format_spec.values)
            conv = {-1: '', 115: '!s', 114: '!r', 97: '!a'}[v.conversion]
            pieces.append('{' + name + conv + spec + '}')
            kwargs.append(f'{name}={ast.get_source_segment(src, expr) or ast.unparse(expr)}')
    literal = repr(''.join(pieces))
    return f"gettext({literal}).format({', '.join(kwargs)})" if kwargs else f'{fn}({literal})'


def ensure_import(src, need_lazy, need_plain):
    names = [n for n, needed in (('gettext', need_plain), ('gettext_lazy', need_lazy)) if needed]
    if not names:
        return src
    existing = re.search(r'^from django\.utils\.translation import ([^\n]+)$', src, re.M)
    if existing:
        have = {x.strip() for x in existing.group(1).split(',')}
        missing = [n for n in names if n not in have]
        if not missing:
            return src
        line = 'from django.utils.translation import ' + ', '.join(sorted(have | set(missing)))
        return src[:existing.start()] + line + src[existing.end():]
    tree = ast.parse(src)
    insert_after = 0
    for node in tree.body:
        if isinstance(node, (ast.Import, ast.ImportFrom)) or (
                isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant) and node is tree.body[0]):
            insert_after = node.end_lineno
        else:
            break                       # only the leading import block
    lines = src.splitlines(keepends=True)
    lines.insert(insert_after, 'from django.utils.translation import ' + ', '.join(names) + '\n')
    return ''.join(lines)


def transform(src):
    tree = ast.parse(src)
    c = Collector(src)
    c.visit(tree)
    starts = offsets(src)
    edits, lazy_used, plain_used, seen = [], False, False, set()
    for node, lazy in c.targets:
        key = (node.lineno, node.col_offset)
        if key in seen:
            continue
        seen.add(key)
        new = replacement(src, node, lazy)
        if new is None:
            continue
        a = starts[node.lineno - 1] + len(src.splitlines(keepends=True)[node.lineno - 1][:node.col_offset].encode()
                                          .decode('utf-8', 'ignore'))
        a = starts[node.lineno - 1] + node.col_offset
        b = starts[node.end_lineno - 1] + node.end_col_offset
        edits.append((a, b, new))
        lazy_used |= 'gettext_lazy(' in new
        plain_used |= new.startswith('gettext(')
    if not edits:
        return src
    edits.sort(reverse=True)
    out = src
    for a, b, new in edits:
        out = out[:a] + new + out[b:]
    return ensure_import(out, lazy_used, plain_used)


class Command(BaseCommand):
    help = 'Mark user-facing Python strings for translation (Stage 14 codemod).'

    def add_arguments(self, parser):
        parser.add_argument('paths', nargs='*')
        parser.add_argument('--dry-run', action='store_true')
        parser.add_argument('--all-literals', action='store_true',
                            help='Wrap every user-facing-looking literal (only for the given interface files).')

    def handle(self, *args, **options):
        base = Path(settings.BASE_DIR)
        if options['all_literals']:
            for path in [Path(p) for p in options['paths']]:
                src = path.read_text(encoding='utf-8')
                new = transform_all(src)
                if new != src:
                    compile(new, str(path), 'exec')
                    if not options['dry_run']:
                        path.write_text(new, encoding='utf-8')
                    self.stdout.write(f'marked {path}')
            return
        paths = [Path(p) for p in options['paths']] or sorted(
            p for p in base.glob('apps/**/*.py')
            if 'migrations' not in p.parts and 'management' not in p.parts and not p.name.startswith('tests'))
        changed = 0
        for path in paths:
            src = path.read_text(encoding='utf-8')
            if not src.isascii():
                # ast column offsets are UTF-8 byte offsets; convert via bytes for non-ASCII files
                new = transform_bytes(src)
            else:
                new = transform(src)
            if new != src:
                compile(new, str(path), 'exec')
                changed += 1
                if not options['dry_run']:
                    path.write_text(new, encoding='utf-8')
                self.stdout.write(f'marked {path.relative_to(base)}')
        self.stdout.write(f'{changed} file(s) changed.')


def transform_bytes(src):
    """Same as transform, but with byte-accurate offsets for files containing non-ASCII text."""
    data = src.encode('utf-8')
    tree = ast.parse(src)
    c = Collector(src)
    c.visit(tree)
    line_starts = [0]
    for line in data.splitlines(keepends=True):
        line_starts.append(line_starts[-1] + len(line))
    edits, lazy_used, plain_used, seen = [], False, False, set()
    for node, lazy in c.targets:
        key = (node.lineno, node.col_offset)
        if key in seen:
            continue
        seen.add(key)
        new = replacement(src, node, lazy)
        if new is None:
            continue
        a = line_starts[node.lineno - 1] + node.col_offset
        b = line_starts[node.end_lineno - 1] + node.end_col_offset
        edits.append((a, b, new.encode('utf-8')))
        lazy_used |= 'gettext_lazy(' in new
        plain_used |= new.startswith('gettext(')
    if not edits:
        return src
    edits.sort(reverse=True)
    for a, b, new in edits:
        data = data[:a] + new + data[b:]
    return ensure_import(data.decode('utf-8'), lazy_used, plain_used)


# ---------------------------------------------------------------- "all literals" mode (explicit files only)

SKIP_NAMES = {'SYSTEM_PROMPT', 'LANGUAGE_CHOICES', 'TIMEZONE_CHOICES', 'LANGUAGES', 'INTENTS', 'SPECIALTY_HINTS',
              '_URGENT', '_SELF_HARM', '_INJECTION', '_TREATMENT_CHANGE', '_NEGATED', '_GUARANTEE', '_PROBABILITY',
              'FONT_CANDIDATES', 'REQUIRED_GLYPHS', 'PROMPT_CANARY', 'FLAGS', 'LINKS', 'SDK_LOGGERS', 'PLANNED',
              'DANGEROUS', 'EXPORTS', 'LIMITS', 'BOOL_KEYS', 'LIST_KEYS', 'SECTION_KEYS', 'DEFAULT_SECTIONS'}
SKIP_FUNCS = {'compile', 'search', 'match', 'fullmatch', 'sub', 'split', 'findall', 'finditer', 'strftime', 'strptime',
              'startswith', 'endswith', 'join', 'replace', 'get', 'filter', 'exclude', 'reverse', 'getattr', 'setattr',
              'hasattr', 'values', 'values_list', 'only', 'order_by', 'annotate', 'select_related', 'prefetch_related',
              'getLogger', 'warning', 'info', 'debug', 'exception', 'error', 'critical', 'log_action', 'redirect', 'render', 'getlist',
              'set_cookie', 'HttpResponse', 'JsonResponse', 'HttpResponseBadRequest', 'Paragraph' if False else '_x',
              'TTFont', 'HexColor', 'registerFont', 'ParagraphStyle', 'String', 'makeMarker', 'TableStyle', 'Q', 'F',
              'Count', 'Min', 'Max', 'Avg', 'Sum', 'TruncWeek', 'TruncMonth', 'parse_date', 'fromisoformat', 'open',
              'encode', 'decode', 'isoformat', 'lower', 'upper', 'strip', 'format' if False else '_y'}
MACHINE = re.compile(r'^[a-z0-9_\-./:#%?=&]+$|^[a-z]+(--?[a-z]+)*( [a-z]+(--?[a-z]+)*)*$|^%[a-zA-Z]|https?://|\{\{|\{%')


class AllLiterals(Collector):
    """Every user-facing-looking string constant, with the exclusions above."""

    def __init__(self, src):
        super().__init__(src)
        self.skip_ids = set()

    def generic_skip(self, node):
        for n in ast.walk(node):
            self.skip_ids.add(id(n))

    def visit_Module(self, node):
        for parent in ast.walk(node):
            body = getattr(parent, 'body', None)
            if isinstance(parent, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and body \
                    and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
                self.skip_ids.add(id(body[0].value))
            if isinstance(parent, ast.Assign) and any(isinstance(t, ast.Name) and t.id in SKIP_NAMES
                                                      for t in parent.targets):
                self.generic_skip(parent.value)
            if isinstance(parent, ast.Call):
                name = ast.unparse(parent.func).split('.')[-1]
                if name in SKIP_FUNCS or name in ('gettext', 'gettext_lazy', 'ngettext', 'gettext_noop'):
                    self.generic_skip(parent)
            if isinstance(parent, ast.Compare):
                self.generic_skip(parent)
            if isinstance(parent, ast.Dict):
                for k in parent.keys:
                    if k is not None:
                        self.generic_skip(k)
            if isinstance(parent, ast.Subscript):
                self.generic_skip(parent.slice)
            if isinstance(parent, ast.keyword) and parent.arg in ('update_fields', 'fields', 'name', 'basename',
                                                                  'url_path', 'related_name', 'fontName', 'tz', 'key',
                                                                  'kind', 'source_module', 'source_type', 'link',
                                                                  'dedupe_key', 'category', 'status', 'step',
                                                                  'content_type', 'format', 'dataset', 'action'):
                self.generic_skip(parent.value)
            if isinstance(parent, ast.ClassDef) and any(ast.unparse(b).endswith('Meta') for b in [parent]) \
                    and parent.name == 'Meta':
                for stmt in parent.body:
                    if isinstance(stmt, ast.Assign) and any(isinstance(t, ast.Name) and t.id in
                                                            ('fields', 'exclude', 'ordering', 'read_only_fields')
                                                            for t in stmt.targets):
                        self.generic_skip(stmt.value)
        self.generic_visit(node)

    def visit_Constant(self, node):
        v = node.value
        if not isinstance(v, str) or id(node) in self.skip_ids or not LETTERS.search(v) or MACHINE.search(v.strip()):
            return
        if ' ' not in v.strip() and not re.match(r'^[A-Z][a-z]', v):
            return
        self.targets.append((node, self.lazy))

    def visit_JoinedStr(self, node):
        if id(node) in self.skip_ids:
            return
        text = ''.join(v.value for v in node.values if isinstance(v, ast.Constant))
        if LETTERS.search(text) and re.search(r'[A-Za-z]{2,}\s', text + ' '):
            self.targets.append((node, self.lazy))
        # do not descend: inner constants are part of the f-string


def transform_all(src):
    data = src.encode('utf-8')
    tree = ast.parse(src)
    c = AllLiterals(src)
    c.visit(tree)
    line_starts = [0]
    for line in data.splitlines(keepends=True):
        line_starts.append(line_starts[-1] + len(line))
    edits, lazy_used, plain_used, spans = [], False, False, []
    for node, lazy in sorted(c.targets, key=lambda t: (t[0].lineno, t[0].col_offset)):
        a = line_starts[node.lineno - 1] + node.col_offset
        b = line_starts[node.end_lineno - 1] + node.end_col_offset
        if any(x <= a < y for x, y in spans):
            continue
        new = replacement(src, node, lazy)
        if new is None:
            continue
        spans.append((a, b))
        edits.append((a, b, new.encode('utf-8')))
        lazy_used |= 'gettext_lazy(' in new
        plain_used |= new.startswith('gettext(')
    if not edits:
        return src
    edits.sort(reverse=True)
    for a, b, new in edits:
        data = data[:a] + new + data[b:]
    return ensure_import(data.decode('utf-8'), lazy_used, plain_used)
