"""Strict YAML decoding and field diagnostics for portable payload files."""

import yaml
from pydantic import ValidationError
from yaml.nodes import MappingNode, Node, ScalarNode, SequenceNode


def _yaml_children(node: Node) -> list[Node]:
    """Return a node's values after rejecting duplicate or nontext mapping keys."""
    if isinstance(node, MappingNode):
        keys: set[str] = set()
        for key, _value in node.value:
            if not isinstance(key, ScalarNode) or key.tag != "tag:yaml.org,2002:str":
                raise ValueError(f"YAML mapping keys must be strings (line {key.start_mark.line + 1}).")
            if key.value in keys:
                raise ValueError(f"Duplicate YAML key: {key.value!r} (line {key.start_mark.line + 1})")
            keys.add(key.value)
        return [value for _key, value in node.value]
    if isinstance(node, SequenceNode):
        return list(node.value)
    return []


def _check_yaml_nodes(root: Node) -> None:
    """Reject duplicate/nontext mapping keys and recursive YAML aliases.

    The walk is iterative so nesting depth cannot exhaust the call stack. A node
    reused through an alias is checked once; ``active`` holds the current path.
    """
    active: set[int] = set()
    checked: set[int] = set()
    pending: list[tuple[Node, bool]] = [(root, False)]
    while pending:
        node, leaving = pending.pop()
        if leaving:
            active.remove(id(node))
            checked.add(id(node))
            continue
        if id(node) in checked:
            continue
        if id(node) in active:
            raise ValueError("Recursive YAML aliases are not supported.")
        active.add(id(node))
        pending.append((node, True))
        pending.extend((child, False) for child in reversed(_yaml_children(node)))


def validation_details(error: OSError | ValidationError) -> str:
    """Describe a failure without echoing input, whose repr may be exponential under YAML aliases."""
    if isinstance(error, OSError):
        return str(error)
    return "; ".join(
        f"{'.'.join(str(part) for part in item['loc'])}: {item['msg']}" if item["loc"] else item["msg"]
        for item in error.errors(include_input=False, include_url=False)
    )


def _yaml_error(error: yaml.YAMLError) -> str:
    """Describe a YAML error by its problem and place, never by the source line, which may hold credentials."""
    mark = getattr(error, "problem_mark", None)
    problem = getattr(error, "problem", None)
    if isinstance(error, yaml.MarkedYAMLError) and problem and mark is not None:
        return f"{problem} (line {mark.line + 1}, column {mark.column + 1})"
    return type(error).__name__


def load_strict_yaml(content: str | bytes, name: str) -> object:
    """Decode UTF-8 YAML, checking mapping keys before constructing dictionaries."""
    try:
        text = content.decode("utf-8") if isinstance(content, bytes) else content
        node = yaml.compose(text, Loader=yaml.SafeLoader)
        if node is not None:
            _check_yaml_nodes(node)
        result: object = yaml.safe_load(text)
    except yaml.YAMLError as error:
        raise ValueError(f"Cannot parse {name}: {_yaml_error(error)}") from None
    except RecursionError as error:
        raise ValueError(f"Cannot parse {name}: YAML nesting is too deep") from error
    except (ValueError, OverflowError) as error:
        raise ValueError(f"Cannot parse {name}: {error}") from None
    else:
        return result
