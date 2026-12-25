#!/usr/bin/env python3
"""Check that the routes a plugin adds to Jellyfin are open to exactly who it says.

One missing or weakened attribute opens a route to every user, or to anyone at all. The
plugin still builds, its pages still work, and unit tests that call a controller directly
pass, because it is Jellyfin that reads the attribute. So each plugin commits a list of its
routes and who can call each, and this fails when the code differs from the list: opening a
route is then always a line in a diff that someone reviews.

  anyone   no sign-in: [AllowAnonymous], or nothing that asks for one
  user     any signed-in user: [Authorize]
  admin    administrators only: [Authorize(Policy = Policies.RequiresElevation)]

Any other policy or role is listed by name.

The list is read from the C# source, by the rules ASP.NET Core applies to attributes on a
controller, its base classes and its actions. What the source leaves unsaid, such as a route
held in a constant, is an error rather than a guess.

Run from the plugin repository's root. --write updates the list after an intended change.
"""

import itertools
import os
import pathlib
import re
import sys

LIST = pathlib.Path(".github/routes.txt")
HEADER = """\
# Who can call each route this plugin adds to Jellyfin. Lint fails when the code differs from
# this list. After an intended change, update it with:
#   python3 ../jellyfin-plugins/plugin-ci/check-routes.py --write
#
# anyone: no sign-in. user: any signed-in user. admin: administrators only.
"""

SKIPPED_FOLDERS = {"bin", "obj", "test", "tests", "artifacts", "evidence"}
VERBS = {
    "HttpGet": "GET",
    "HttpPost": "POST",
    "HttpPut": "PUT",
    "HttpDelete": "DELETE",
    "HttpPatch": "PATCH",
    "HttpHead": "HEAD",
    "HttpOptions": "OPTIONS",
}
ENDPOINT_BUILDERS = {"MapGet", "MapPost", "MapPut", "MapDelete", "MapPatch", "MapMethods", "MapFallback"}
TYPES = {"class", "record", "struct", "interface", "enum"}
MODIFIERS = {
    "public", "private", "protected", "internal", "static", "async", "virtual", "override",
    "abstract", "sealed", "partial", "new", "extern", "unsafe", "readonly", "required",
}

TOKEN = re.compile(
    r"""
      (?P<skip> \s+ | //[^\n]* | /\*.*?\*/ | ^[ \t]*\#[^\n]* )
    | (?P<raw> \$*(?P<quotes>"{3,}).*?(?P=quotes) )
    | (?P<verbatim> (?:\$@|@\$|@)"(?:[^"]|"")*" )
    | (?P<string> \$?"(?:\\.|[^"\\\n])*" )
    | (?P<char> '(?:\\.|[^'\\\n])+' )
    | (?P<word> @?[^\W\d]\w* )
    | (?P<symbol> => | . )
    """,
    re.VERBOSE | re.DOTALL | re.MULTILINE,
)
OPENING = {"(": ")", "[": "]", "{": "}"}


class Unreadable(Exception):
    """The source says something this check cannot follow."""


class Type:
    """A class, with what was found on it in every file that declares a part of it."""

    def __init__(self, name):
        self.name = name
        self.attributes = []
        self.bases = []
        self.methods = []
        self.abstract = False


def tokenize(source):
    tokens = []
    for match in TOKEN.finditer(source):
        kind = match.lastgroup if match.lastgroup != "quotes" else "raw"
        text = match.group()
        if kind == "skip":
            continue
        if kind == "string" and text[0] == '"' and "\\" not in text:
            tokens.append(("string", text[1:-1]))
        elif kind == "word":
            tokens.append(("word", text))
        elif kind == "symbol":
            tokens.append(("symbol", text))
        else:
            # Never a route here so far. As a route it would be reported, not misread.
            tokens.append(("other", text))
    return tokens


def end_of(tokens, start):
    """The position after the bracket that closes the one at start."""
    depth = 0
    for position in range(start, len(tokens)):
        kind, text = tokens[position]
        if kind != "symbol":
            continue
        if text in OPENING:
            depth += 1
        elif text in OPENING.values():
            depth -= 1
            if depth == 0:
                return position + 1
    raise Unreadable("a bracket is never closed")


def split(tokens):
    """Splits at the commas that are not inside brackets."""
    parts, part, position = [], [], 0
    while position < len(tokens):
        if tokens[position] == ("symbol", ","):
            parts.append(part)
            part = []
            position += 1
            continue
        after = end_of(tokens, position) if tokens[position][0] == "symbol" and tokens[position][1] in OPENING else position + 1
        part += tokens[position:after]
        position = after
    parts.append(part)
    return [part for part in parts if part]


def name_of(tokens):
    """The last part of a type's name, without its type arguments."""
    generic = tokens.index(("symbol", "<")) if ("symbol", "<") in tokens else len(tokens)
    return next((text for kind, text in reversed(tokens[:generic]) if kind == "word"), "")


def read_attributes(tokens):
    """The attributes inside one pair of square brackets, as (name, arguments)."""
    if len(tokens) > 1 and tokens[1] == ("symbol", ":"):
        # [return: ...] and [assembly: ...] say nothing about who can call what.
        return []
    attributes = []
    for part in split(tokens):
        bracket = next((i for i, token in enumerate(part) if token == ("symbol", "(")), len(part))
        attributes.append((name_of(part[:bracket]).removesuffix("Attribute"), split(part[bracket + 1:-1])))
    return attributes


def read_members(tokens, types, owner=None):
    """Finds the classes, and the public methods in them, in a file or in a class's body."""
    position, attributes = 0, []
    while position < len(tokens):
        if tokens[position] == ("symbol", "["):
            after = end_of(tokens, position)
            attributes += read_attributes(tokens[position + 1:after - 1])
            position = after
            continue

        # One declaration, up to its body or its semicolon.
        start, body = position, None
        while position < len(tokens) and body is None:
            kind, text = tokens[position]
            if kind == "symbol" and text == "{":
                body = (position + 1, end_of(tokens, position) - 1)
                position = body[1] + 1
            elif kind == "symbol" and text in OPENING:
                position = end_of(tokens, position)
            else:
                position += 1
                if (kind, text) == ("symbol", ";"):
                    break
        head = tokens[start:body[0] - 1] if body else tokens[start:position]
        inside = tokens[body[0]:body[1]] if body else []
        words = [text for kind, text in head if kind == "word"]

        if words[:1] == ["namespace"]:
            read_members(inside, types)
        elif (keyword := next((word for word in words[:6] if word in TYPES), None)) and "(" not in [
            text for _, text in head[:head.index(("word", keyword))]
        ]:
            read_type(head, keyword, inside, attributes, types)
        elif owner is not None and "public" in words and "static" not in words:
            read_method(head, attributes, owner)
        attributes = []


def read_type(head, keyword, inside, attributes, types):
    at = head.index(("word", keyword)) + 1
    if keyword == "record" and head[at] in (("word", "class"), ("word", "struct")):
        at += 1
    name = head[at][1]
    found = types.setdefault(name, Type(name))
    found.attributes += attributes
    found.abstract |= ("word", "abstract") in head[:at]

    # Past type parameters and a primary constructor, to the base list.
    position = at + 1
    while position < len(head) and head[position] != ("symbol", ":"):
        position = end_of(head, position) if head[position][0] == "symbol" and head[position][1] in OPENING else position + 1
    found.bases += [name_of(base) for base in split(head[position + 1:])]
    read_members(inside, types, found)


def read_method(head, attributes, owner):
    # The first bracket after a name opens the parameters. One after a modifier is a tuple the
    # method returns.
    for (kind, name), following in zip(head, head[1:]):
        if following == ("symbol", "=") or name == owner.name:
            # A property's or field's value, or a constructor.
            return
        if following == ("symbol", "(") and kind == "word" and name not in MODIFIERS:
            owner.methods.append((name, attributes))
            return


def lineage(found, types):
    """A class and the base classes declared in this repository, nearest first."""
    chain = []
    while found is not None and found not in chain:
        chain.append(found)
        found = next((types[base] for base in found.bases if base in types), None)
    return chain


def is_controller(chain):
    return (
        chain[0].name.endswith("Controller")
        or any(base in ("ControllerBase", "Controller") for found in chain for base in found.bases)
        or any({"ApiController", "Controller"} & dict(found.attributes).keys() for found in chain)
    )


def text_of(argument):
    """An argument's value: a literal string, or the last part of a name such as Policies.X."""
    kind, text = argument[-1]
    if kind == "string" and len(argument) == 1:
        return text
    if kind == "word" and all(part[0] == "word" or part[1] == "." for part in argument):
        return text
    raise Unreadable(f"cannot read {''.join(text for _, text in argument)}")


def named(arguments):
    """Splits an attribute's arguments into positional and Name = value ones."""
    positional, by_name = [], {}
    for argument in arguments:
        if len(argument) > 2 and argument[1] in (("symbol", "="), ("symbol", ":")):
            by_name[argument[0][1]] = argument[2:]
        else:
            positional.append(argument)
    return positional, by_name


def template_of(argument):
    argument = argument or []
    if len(argument) != 1 or argument[0][0] != "string":
        raise Unreadable(f"its route, {''.join(text for _, text in argument)}, is not a plain string")
    return argument[0][1]


def access(attributes):
    """Who gets past these attributes, all of which apply."""
    if "AllowAnonymous" in dict(attributes):
        return "anyone"
    demands, signed_in = set(), False
    for name, arguments in attributes:
        if name != "Authorize":
            continue
        signed_in = True
        positional, by_name = named(arguments)
        policy = by_name.get("Policy") or by_name.get("policy") or (positional[0] if positional else None)
        if policy:
            demands.add(text_of(policy))
        if "Roles" in by_name:
            demands.add("role:" + text_of(by_name["Roles"]).replace(" ", ""))
    if "RequiresElevation" in demands:
        demands = demands - {"RequiresElevation"} | {"admin"}
    return "+".join(sorted(demands)) if demands else "user" if signed_in else "anyone"


def selectors(attributes):
    """The (methods, template) pairs these attributes give an action; the template may be None."""
    plain, own, routes = [], [], []
    for name, arguments in attributes:
        positional, by_name = named(arguments)
        if name in VERBS:
            verbs = [VERBS[name]]
            template = positional[0] if positional else by_name.get("template")
        elif name == "AcceptVerbs":
            verbs = [template_of(argument).upper() for argument in positional]
            template = by_name.get("Route")
        elif name == "Route":
            routes.append(template_of(positional[0] if positional else by_name.get("template")))
            continue
        else:
            continue
        if template is None:
            plain += verbs
        else:
            own.append((verbs, template_of(template)))
    # A [Route] answers the methods named without a template of their own, or else every one.
    shared = [(plain or ["ANY"], template) for template in routes]
    if not routes and (plain or not own):
        shared = [(plain or ["ANY"], None)]
    return own + shared


def join(prefix, template):
    template = template or ""
    if template.startswith(("/", "~/")):
        return "/" + template.lstrip("~/")
    return "/" + "/".join(part.strip("/") for part in (prefix, template) if part and part.strip("/"))


def routes_of(types):
    routes = {}
    for found in types.values():
        chain = lineage(found, types)
        if found.abstract or not is_controller(chain):
            continue
        on_class = [attribute for part in chain for attribute in part.attributes]
        # The nearest class with a route of its own replaces its base classes'.
        prefixed = next((part.attributes for part in chain if "Route" in dict(part.attributes)), None)
        for method, attributes in (action for part in chain for action in part.methods):
            if "NonAction" in dict(attributes):
                continue
            try:
                who = access(on_class + attributes)
                prefixes = [prefix for _, prefix in selectors(prefixed)] if prefixed else [None]
                pairs = selectors(attributes)
            except Unreadable as problem:
                raise Unreadable(f"{found.name}.{method}: {problem}") from None
            for (verbs, template), prefix in itertools.product(pairs, prefixes):
                if prefix is None and template is None:
                    # MVC takes any public class whose name ends in Controller for a controller.
                    # Jellyfin only serves actions that have an address.
                    continue
                path = join(prefix, template).replace("[controller]", found.name.removesuffix("Controller")).replace("[action]", method)
                for verb in verbs:
                    # Two actions can share an address and differ in who gets in.
                    routes.setdefault((path, verb), set()).add(who)
    return {key: ",".join(sorted(who)) for key, who in routes.items()}


def read_source(root):
    types = {}
    for path in sorted(root.rglob("*.cs")):
        folders = path.relative_to(root).parts[:-1]
        if any(folder in SKIPPED_FOLDERS or folder.startswith(".") or folder.endswith(".Tests") for folder in folders):
            continue
        tokens = tokenize(path.read_text(encoding="utf-8-sig"))
        for position, (kind, text) in enumerate(tokens[:-1]):
            if kind == "word" and text in ENDPOINT_BUILDERS and tokens[position + 1] == ("symbol", "("):
                raise Unreadable(f"{path} adds a route with {text}, which this check cannot follow; use a controller")
        try:
            read_members(tokens, types)
        except Unreadable as problem:
            raise Unreadable(f"{path}: {problem}") from None
    return routes_of(types)


def render(routes):
    width = max(len(who) for who in routes.values())
    lines = [f"{who:<{width}}  {verb:<7}  {path}" for (path, verb), who in sorted(routes.items())]
    return HEADER + "\n" + "\n".join(lines) + "\n"


def read_list():
    listed = {}
    for number, line in enumerate(LIST.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip() or line.startswith("#"):
            continue
        parts = line.split(None, 2)
        if len(parts) != 3:
            raise Unreadable(f"{LIST}:{number} is not a line of who, method and path")
        listed[(parts[2], parts[1])] = parts[0]
    return listed


def error(message):
    if os.environ.get("GITHUB_ACTIONS") == "true":
        print(f"::error file={LIST}::{message}")
    else:
        print(f"error: {message}", file=sys.stderr)


def main(arguments):
    if arguments not in ([], ["--write"]):
        print(f"usage: {sys.argv[0]} [--write]", file=sys.stderr)
        return 2
    try:
        routes = read_source(pathlib.Path("."))
        if arguments:
            if routes:
                LIST.parent.mkdir(exist_ok=True)
                LIST.write_text(render(routes), encoding="utf-8")
            print(f"{len(routes)} routes written to {LIST}." if routes else "This plugin adds no routes.")
            return 0
        listed = read_list() if LIST.is_file() else {}
    except Unreadable as problem:
        error(str(problem))
        return 1

    problems = []
    for path, verb in sorted(routes.keys() | listed.keys()):
        now, before = routes.get((path, verb)), listed.get((path, verb))
        if before is None:
            problems.append(f"{verb} {path} is not listed. The code lets in: {now}.")
        elif now is None:
            problems.append(f"{verb} {path} is listed, but no action answers it.")
        elif now != before:
            problems.append(f"{verb} {path} lets in: {now}. The list says: {before}.")
    for problem in problems:
        error(problem)
    if problems:
        print(f"If this is intended, update {LIST} with check-routes.py --write.", file=sys.stderr)
        return 1
    print(f"{len(routes)} routes let in who {LIST} says." if routes else "This plugin adds no routes.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
