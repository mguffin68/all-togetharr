"""A small Go ``text/template`` subset renderer for Cardigann definitions.

Only the constructs the definition corpus actually uses are implemented: value
actions, string literals, ``if``/``else if``/``else``/``end``, ``range`` over
lists and dicts, and the functions ``and``, ``or``, ``not``, ``eq``, ``ne``,
``join`` and ``re_replace``.  Anything else raises :class:`TemplateError`
rather than rendering garbage.
"""

from __future__ import annotations

from typing import Any

import regex

__all__ = ["TemplateError", "render"]


class TemplateError(ValueError):
    """Raised when a template uses an unsupported construct or is malformed."""


_FUNCTIONS = frozenset({"and", "or", "not", "eq", "ne", "join", "re_replace"})
_GO_BOOLS = {"True": True, "False": False}
_UNSUPPORTED = frozenset({"with", "template", "define", "block", "break", "continue"})

_DECL_RE = regex.compile(r"^\$[A-Za-z_]\w*\s*:?=")


# --------------------------------------------------------------------------
# Go semantics
# --------------------------------------------------------------------------


def _truthy(value: Any) -> bool:
    """Go truthiness: only the zero values are false."""
    if value is None:
        return False
    if value is True or value is False:
        return value
    if isinstance(value, (int, float)):
        return value != 0
    if isinstance(value, (str, bytes, list, tuple, dict, set, frozenset)):
        return len(value) > 0
    return True


def _render_value(value: Any) -> str:
    if value is None:
        return ""
    if value is True:
        return "True"
    if value is False:
        return "False"
    if isinstance(value, float):
        if value == int(value):
            return str(int(value))
        return repr(value)
    return str(value)


def _lookup(expr: str, dot: Any) -> Any:
    """Resolve a ``.Path`` expression by walking dicts from the current dot."""
    path = expr[1:]
    if not path:
        return dot
    current = dot
    for part in path.split("."):
        if not isinstance(current, dict) or part not in current:
            return ""
        current = current[part]
    return current


def _parse_string(token: str) -> str:
    if len(token) < 2 or token[-1] != token[0]:
        raise TemplateError(f"unterminated string literal {token!r}")
    body = token[1:-1]
    out: list[str] = []
    i = 0
    while i < len(body):
        ch = body[i]
        if ch == "\\" and i + 1 < len(body):
            nxt = body[i + 1]
            if nxt in ('"', "\\"):
                out.append(nxt)
                i += 2
                continue
            out.append(ch)
            i += 1
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _tokenize_action(body: str) -> list[str]:
    """Split an action body into tokens, keeping quoted strings whole."""
    tokens: list[str] = []
    i = 0
    while i < len(body):
        ch = body[i]
        if ch.isspace():
            i += 1
            continue
        if ch in "\"'`":
            quote = ch
            j = i + 1
            while j < len(body):
                if body[j] == "\\" and j + 1 < len(body):
                    j += 2
                    continue
                if body[j] == quote:
                    break
                j += 1
            if j >= len(body):
                raise TemplateError(f"unterminated string literal in template {{{{ {body} }}}}")
            tokens.append(body[i : j + 1])
            i = j + 1
            continue
        if ch in "()|":
            tokens.append(ch)
            i += 1
            continue
        j = i
        while j < len(body) and not body[j].isspace() and body[j] not in "()|":
            j += 1
        tokens.append(body[i:j])
        i = j
    return tokens


# --------------------------------------------------------------------------
# Expression evaluation
# --------------------------------------------------------------------------


class _Evaluator:
    """Recursive-descent evaluator for the token list of one action."""

    def __init__(self, tokens: list[str], dot: Any, body: str) -> None:
        self.tokens = tokens
        self.dot = dot
        self.body = body
        self.pos = 0

    # -- token stream ----------------------------------------------------

    def _peek(self) -> str | None:
        return self.tokens[self.pos] if self.pos < len(self.tokens) else None

    def _next(self) -> str:
        token = self._peek()
        if token is None:
            raise TemplateError(f"unexpected end of action in template {{{{{self.body}}}}}")
        self.pos += 1
        return token

    # -- grammar ---------------------------------------------------------

    def evaluate(self) -> Any:
        terms = self._parse_list()
        if not terms:
            raise TemplateError(f"empty action in template {{{{{self.body}}}}}")
        if len(terms) == 1:
            return self._apply(terms[0])
        head = terms[0]
        if head[0] == "atom" and head[1] in _FUNCTIONS:
            return self._apply(("call", terms))
        raise TemplateError(
            f"unsupported construct {self._describe(head)!r} in template {{{{{self.body}}}}}"
        )

    def _parse_list(self) -> list[Any]:
        items: list[Any] = []
        while True:
            token = self._peek()
            if token is None or token in (")", "|"):
                break
            items.append(self._parse_term())
        return items

    def _parse_term(self) -> Any:
        token = self._next()
        if token == "(":
            items = self._parse_list()
            if self._peek() != ")":
                raise TemplateError(f"unbalanced parentheses in template {{{{{self.body}}}}}")
            self.pos += 1
            if not items:
                raise TemplateError(
                    f"empty parenthesised expression in template {{{{{self.body}}}}}"
                )
            if len(items) == 1:
                return items[0]
            if items[0][0] == "atom" and items[0][1] in _FUNCTIONS:
                return ("call", items)
            raise TemplateError(
                f"unsupported construct {self._describe(items[0])!r} in "
                f"template {{{{{self.body}}}}}"
            )
        if token.startswith("$"):
            raise TemplateError(f"unsupported construct {token!r} in template {{{{{self.body}}}}}")
        if token in _UNSUPPORTED:
            raise TemplateError(f"unsupported construct {token!r} in template {{{{{self.body}}}}}")
        return ("atom", token)

    @staticmethod
    def _describe(term: Any) -> str:
        if term[0] == "atom":
            return str(term[1])
        return "(...)" if term[0] == "group" else term[1][0][1]

    # -- evaluation ------------------------------------------------------

    def _apply(self, term: Any) -> Any:
        kind, payload = term
        if kind == "atom":
            return self._apply_atom(payload)
        return self._apply_call(payload)

    def _apply_call(self, terms: list[Any]) -> Any:
        head = terms[0]
        if head[0] != "atom" or head[1] not in _FUNCTIONS:
            raise TemplateError(
                f"unsupported construct {self._describe(head)!r} in template {{{{{self.body}}}}}"
            )
        name = head[1]
        args = [self._apply(term) for term in terms[1:]]
        return _call(name, args, self.body)

    def _apply_atom(self, token: str) -> Any:
        if token.startswith("."):
            value = _lookup(token, self.dot)
            if value == "" and _path_is_missing(token, self.dot):
                if token == ".True":
                    return "True"
                if token == ".False":
                    return "False"
            return value
        if token[:1] in ('"', "'", "`"):
            return _parse_string(token)
        if token == "true":
            return True
        if token == "false":
            return False
        if token in _GO_BOOLS:
            return _GO_BOOLS[token]
        try:
            return int(token)
        except ValueError:
            pass
        try:
            return float(token)
        except ValueError:
            pass
        if token in _FUNCTIONS:
            raise TemplateError(
                f"unsupported construct function {token!r} without arguments "
                f"in template {{{{{self.body}}}}}"
            )
        raise TemplateError(f"unsupported construct {token!r} in template {{{{{self.body}}}}}")


def _path_is_missing(expr: str, dot: Any) -> bool:
    """Whether the last segment of ``expr`` is absent from the dot."""
    path = expr[1:]
    if not path:
        return False
    parts = path.split(".")
    current = dot
    for part in parts:
        if not isinstance(current, dict) or part not in current:
            return True
        current = current[part]
    return False


def _call(name: str, args: list[Any], body: str) -> Any:
    if name in ("and", "or"):
        if not args:
            raise TemplateError(f"{name} needs arguments in template {{{{ {body} }}}}")
        wanted = name == "and"
        for arg in args[:-1]:
            if _truthy(arg) != wanted:
                return arg
        return args[-1]
    if name == "not":
        _arity(name, args, 1, body)
        return not _truthy(args[0])
    if name in ("eq", "ne"):
        _arity(name, args, 2, body)
        equal = _render_value(args[0]) == _render_value(args[1])
        return equal if name == "eq" else not equal
    if name == "join":
        _arity(name, args, 2, body)
        items, separator = args
        if isinstance(items, (list, tuple)):
            values = list(items)
        elif isinstance(items, dict):
            values = list(items.keys())
        elif items is None:
            values = []
        else:
            values = [items]
        sep = _render_value(separator)
        return sep.join(_render_value(value) for value in values)
    if name == "re_replace":
        _arity(name, args, 3, body)
        pattern = _render_value(args[0])
        replacement = _render_value(args[1])
        value = _render_value(args[2])
        try:
            return regex.sub(pattern, _dotnet_replacement(replacement), value)
        except regex.error as exc:
            raise TemplateError(
                f"invalid regular expression {pattern!r} in template {{{{ {body} }}}}: {exc}"
            ) from exc
    raise TemplateError(f"unsupported construct {name!r} in template {{{{ {body} }}}}")


def _arity(name: str, args: list[Any], expected: int, body: str) -> None:
    if len(args) != expected:
        raise TemplateError(
            f"function {name!r} takes {expected} argument(s) in template {{{{ {body} }}}}"
        )


def _dotnet_replacement(replacement: str) -> str:
    """Translate a .NET replacement string to ``regex`` replacement syntax.

    ``$1`` and ``$0`` reference numbered groups, ``${name}`` a named group and
    ``$$`` is a literal dollar sign.  Everything else, backslashes included, is
    passed through literally.  This is the single .NET-to-Python replacement
    helper: other modules implementing ``re_replace`` should reuse it.
    """
    out: list[str] = []
    index = 0
    length = len(replacement)
    while index < length:
        char = replacement[index]
        if char == "\\":
            out.append("\\\\")
            index += 1
            continue
        if char == "$":
            if replacement.startswith("$$", index):
                out.append("$")
                index += 2
                continue
            if replacement.startswith("${", index):
                end = replacement.find("}", index + 2)
                if end > index + 2:
                    out.append(f"\\g<{replacement[index + 2 : end]}>")
                    index = end + 1
                    continue
            end = index + 1
            while end < length and replacement[end].isdigit():
                end += 1
            if end > index + 1:
                out.append(f"\\g<{replacement[index + 1 : end]}>")
                index = end
                continue
            out.append("$")
            index += 1
            continue
        out.append(char)
        index += 1
    return "".join(out)


# --------------------------------------------------------------------------
# Parsing
# --------------------------------------------------------------------------


class _Text:
    __slots__ = ("text",)

    def __init__(self, text: str) -> None:
        self.text = text


class _Value:
    __slots__ = ("tokens",)

    def __init__(self, tokens: list[str]) -> None:
        self.tokens = tokens


class _If:
    __slots__ = ("branches", "otherwise")

    def __init__(self) -> None:
        self.branches: list[tuple[list[str], list[Any]]] = []
        self.otherwise: list[Any] | None = None


class _Range:
    __slots__ = ("tokens", "body", "otherwise")

    def __init__(self, tokens: list[str]) -> None:
        self.tokens = tokens
        self.body: list[Any] = []
        self.otherwise: list[Any] | None = None


def _scan_actions(source: str) -> list[tuple[int, int, str, bool, bool]]:
    """Find the ``{{`` … ``}}`` actions, quote-aware.

    Returns ``(start, end, body, trim_before, trim_after)`` tuples.  A ``}}``
    inside a double- or single-quoted string (``\"`` as an escape), inside a
    backtick raw string, or inside a ``/* */`` comment does not end the action.
    """
    found: list[tuple[int, int, str, bool, bool]] = []
    index = 0
    length = len(source)
    while index < length:
        start = source.find("{{", index)
        if start < 0:
            return found
        body_start = start + 2
        trim_before = False
        if body_start < length and source[body_start] == "-":
            trim_before = True
            body_start += 1
        if source.startswith("/*", body_start):
            comment_end = source.find("*/", body_start + 2)
            if comment_end < 0 or not source.startswith("}}", comment_end + 2):
                raise TemplateError(
                    f"unterminated comment starting at index {start} in template {source!r}"
                )
            end = comment_end + 4
            found.append((start, end, source[body_start : end - 2], trim_before, False))
            index = end
            continue
        position = body_start
        last_normal = body_start - 1
        quote = ""
        while position < length:
            char = source[position]
            if quote:
                if quote == "`":
                    if char == "`":
                        quote = ""
                    position += 1
                    continue
                if char == "\\":
                    position += 2
                    continue
                if char == quote:
                    quote = ""
                position += 1
                continue
            if char in "\"'`":
                quote = char
                position += 1
                continue
            if char == "}" and source.startswith("}}", position):
                body = source[body_start:position]
                trim_after = position - 1 == last_normal and source[position - 1] == "-"
                if trim_after:
                    body = body[:-1]
                found.append((start, position + 2, body, trim_before, trim_after))
                index = position + 2
                break
            last_normal = position
            position += 1
        else:
            raise TemplateError(
                f"unterminated action starting at index {start} in template {source!r}"
            )
    return found


def _pieces(source: str) -> list[tuple[str, str, bool, bool, int]]:
    """Split into text/action pieces, honouring ``{{-`` and ``-}}`` trims."""
    pieces: list[tuple[str, str, bool, bool, int]] = []
    last = 0
    for start, end, body, trim_before, trim_after in _scan_actions(source):
        pieces.append(("text", source[last:start], False, False, last))
        pieces.append(("action", body, trim_before, trim_after, start))
        last = end
    pieces.append(("text", source[last:], False, False, last))

    trim_next = False
    for index, (kind, text, _trim_before, trim_after, pos) in enumerate(pieces):
        if kind != "text":
            trim_next = trim_after
            continue
        if trim_next:
            text = text.lstrip()
        if index + 1 < len(pieces) and pieces[index + 1][2]:
            text = text.rstrip()
        pieces[index] = ("text", text, False, False, pos)
        trim_next = False
    return pieces


def _parse(source: str) -> list[Any]:
    nodes: list[Any] = []
    stack: list[tuple[str, Any, str]] = []
    current = nodes
    for kind, text, _before, _after, _pos in _pieces(source):
        if kind == "text":
            if text:
                current.append(_Text(text))
            continue
        body = text.strip()
        if body.startswith("/*"):
            continue
        tokens = _tokenize_action(body)
        head = tokens[0] if tokens else ""
        if head in _UNSUPPORTED:
            raise TemplateError(f"unsupported construct {head!r} in template {{{{ {body} }}}}")
        if head == "if":
            args = tokens[1:]
            _reject_pipeline(args, body)
            if not args:
                raise TemplateError(f"if needs a condition in template {{{{ {body} }}}}")
            node = _If()
            node.branches.append((args, []))
            current.append(node)
            stack.append(("if", node, "branch"))
            current = node.branches[-1][1]
        elif head == "range":
            args = tokens[1:]
            _reject_pipeline(args, body)
            if not args:
                raise TemplateError(f"range needs an argument in template {{{{ {body} }}}}")
            node = _Range(args)
            current.append(node)
            stack.append(("range", node, "body"))
            current = node.body
        elif head == "else":
            if not stack:
                raise TemplateError(f"unexpected else in template {{{{ {body} }}}}")
            kind_name, node, phase = stack[-1]
            rest = tokens[1:]
            if phase == "otherwise":
                raise TemplateError(f"duplicate else in template {{{{ {body} }}}}")
            if kind_name == "range":
                if rest:
                    raise TemplateError(
                        f"unsupported construct {body!r} in template {{{{ {body} }}}}"
                    )
                node.otherwise = []
                current = node.otherwise
                stack[-1] = (kind_name, node, "otherwise")
            elif rest[:1] == ["if"]:
                args = rest[1:]
                _reject_pipeline(args, body)
                if not args:
                    raise TemplateError(f"else if needs a condition in template {{{{ {body} }}}}")
                node.branches.append((args, []))
                current = node.branches[-1][1]
            elif rest:
                raise TemplateError(f"unsupported construct {body!r} in template {{{{ {body} }}}}")
            else:
                node.otherwise = []
                current = node.otherwise
                stack[-1] = (kind_name, node, "otherwise")
        elif head == "end":
            if len(tokens) != 1:
                raise TemplateError(f"unsupported construct {body!r} in template {{{{ {body} }}}}")
            if not stack:
                raise TemplateError(f"unexpected end in template {{{{ {body} }}}}")
            stack.pop()
            if not stack:
                current = nodes
                continue
            _name, parent, phase = stack[-1]
            if isinstance(parent, _Range):
                current = parent.otherwise if phase == "otherwise" else parent.body
            else:
                current = parent.otherwise if phase == "otherwise" else parent.branches[-1][1]
        else:
            if _DECL_RE.match(body):
                raise TemplateError(
                    f"unsupported construct variable declaration in template {{{{ {body} }}}}"
                )
            if "|" in tokens:
                raise TemplateError(f"unsupported construct pipeline in template {{{{ {body} }}}}")
            if not tokens:
                raise TemplateError(f"empty action in template {{{{ {body} }}}}")
            current.append(_Value(tokens))
    if stack:
        raise TemplateError(f"unbalanced {stack[-1][0]} in template {source!r}")
    return nodes


def _reject_pipeline(args: list[str], body: str) -> None:
    if "|" in args:
        raise TemplateError(f"unsupported construct pipeline in template {{{{ {body} }}}}")


# --------------------------------------------------------------------------
# Rendering
# --------------------------------------------------------------------------


def _render_nodes(nodes: list[Any], dot: Any, out: list[str]) -> None:
    for node in nodes:
        if isinstance(node, _Text):
            out.append(node.text)
        elif isinstance(node, _Value):
            out.append(_render_value(_evaluate(node.tokens, dot)))
        elif isinstance(node, _If):
            for args, branch in node.branches:
                if _truthy(_evaluate(args, dot)):
                    _render_nodes(branch, dot, out)
                    break
            else:
                if node.otherwise is not None:
                    _render_nodes(node.otherwise, dot, out)
        elif isinstance(node, _Range):
            value = _evaluate(node.tokens, dot)
            items = _range_items(value)
            if items:
                for item in items:
                    _render_nodes(node.body, item, out)
            elif node.otherwise is not None:
                _render_nodes(node.otherwise, dot, out)


def _range_items(value: Any) -> list[Any]:
    if isinstance(value, dict):
        return list(value.keys())
    if isinstance(value, (list, tuple)):
        return list(value)
    if isinstance(value, (set, frozenset)):
        return list(value)
    if value is None or value is False or value == 0 or value == "":
        return []
    return [value]


def _evaluate(tokens: list[str], dot: Any) -> Any:
    return _Evaluator(tokens, dot, " ".join(tokens)).evaluate()


def render(template: str, variables: dict[str, Any] | None = None) -> str:
    """Render a Go ``text/template`` subset template with the given variables."""
    if not isinstance(template, str):
        raise TemplateError(f"template must be a string, got {type(template).__name__}")
    dot: Any = dict(variables) if variables is not None else {}
    nodes = _parse(template)
    out: list[str] = []
    _render_nodes(nodes, dot, out)
    return "".join(out)
