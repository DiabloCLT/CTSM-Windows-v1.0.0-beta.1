"""Avalia as restrições de versão do Fabric sem carregar o Loader."""
import operator
import re
from functools import lru_cache

VERSION = re.compile(r"([0-9]{1,10}(?:\.[0-9]{1,10}){0,31})(?:-([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*|))?(?:\+[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*)?")
WILDCARD = re.compile(r"([0-9]{1,10}(?:\.[0-9]{1,10}){0,30})(?:\.[xX*])+")
TOKEN = re.compile(r"(>=|<=|>|<|=|~|\^)?([^<>=~^]+)")
OPS = {"=": operator.eq, ">": operator.gt, "<": operator.lt, ">=": operator.ge, "<=": operator.le}


@lru_cache(maxsize=1024)
def _version(raw: str):
    match = VERSION.fullmatch(raw)
    if not match:
        return None
    numbers = tuple(int(part) for part in match[1].split("."))
    if any(part > 2**31 - 1 for part in numbers):
        return None
    pre = match[2]
    tags = tuple((0, int(tag)) if tag.isdecimal() else (1, tag) for tag in pre.split(".")) if pre else ()
    return numbers, pre is None, tags


def _compare(left, right, relation):
    size = max(len(left[0]), len(right[0]))
    def key(value):
        return value[0] + (0,) * (size - len(value[0])), value[1], value[2]
    return OPS[relation](key(left), key(right))


def _term(version: str, token: str) -> bool | None:
    if token == "*":
        return True
    if token == "||" or token.startswith(("[", "(")) or token.endswith(("]", ")")):
        return None
    match = TOKEN.fullmatch(token)
    if not match:
        return None
    relation, base = match[1] or "=", match[2]
    example = _version(version)
    if wildcard := WILDCARD.fullmatch(base):
        prefix = _version(wildcard[1])
        if not example or not prefix or relation != "=":
            return None
        width = len(prefix[0])
        return (example[0] + (0,) * width)[:width] == prefix[0]
    if re.search(r"(?:^|\.)(?:[xX*])(?:\.|-|\+|$)", base):
        return None
    bound = _version(base)
    if not example or not bound:
        return version == base if relation == "=" else (True if version == base and relation in {">=", "<=", "^", "~"} else None)
    if relation in {"^", "~"}:
        width = 1 if relation == "^" else 2
        return ((bound[0] + (0,) * width)[:width] == (example[0] + (0,) * width)[:width]
                and _compare(example, bound, ">="))
    return _compare(example, bound, relation)


def matches(version: str | None, predicate) -> bool | None:
    choices = predicate if isinstance(predicate, list) else [predicate]
    results = []
    for option in choices:
        if not isinstance(option, str) or len(option) > 256:
            results.append(None)
            continue
        stripped = option.strip()
        if any(char.isspace() and char != " " for char in stripped):
            results.append(None)
            continue
        terms = stripped.split()
        if not terms or all(term == "*" for term in terms):
            return True
        if not isinstance(version, str) or len(version) > 256:
            results.append(None)
            continue
        values = [_term(version, token) for token in terms]
        results.append(None if None in values else all(values))
    return True if True in results else None if not results or None in results else False


def minecraft_version(version):
    if not version:
        return None
    if match := re.fullmatch(r"([0-9]+(?:\.[0-9]+)+)[ -](?:pre|Pre-Release )([0-9]+)", version):
        return f"{match[1]}-beta.{match[2]}"
    if match := re.fullmatch(r"([0-9]+(?:\.[0-9]+)+)[ -](?:rc|Release Candidate )([0-9]+)", version):
        number = int(match[2]) + (8 if match[1] == "1.16" else 0)
        return f"{match[1]}-rc.{number}"
    # Snapshots need the Loader's release mapping to make an ordering claim.
    return version
