"""Class records returned by the class API."""

from pydantic import BaseModel, ConfigDict, Field


class ApiClass(BaseModel):
    """The class API identity uses number, independently of its internal id.

    The class API may omit ``techClass``, ``isPeriodical`` and ``isCritical``;
    a missing flag reads as false.
    """

    model_config = ConfigDict(strict=True, extra="allow", frozen=True, serialize_by_alias=True)
    id: int
    number: int
    name: str = Field(min_length=1)
    tech_class: bool = Field(default=False, alias="techClass")
    is_periodical: bool = Field(default=False, alias="isPeriodical")
    is_critical: bool = Field(default=False, alias="isCritical")
    threshold: float = Field(allow_inf_nan=False)


def registry_differences(before: list[ApiClass] | None, after: list[ApiClass]) -> tuple[str, ...]:
    """Describe changes to the API response by stable registry number."""
    if before is None:
        return ()
    old = {entry.number: entry for entry in before}
    new = {entry.number: entry for entry in after}
    changes = []
    for number in sorted(old.keys() | new.keys()):
        if number not in old:
            changes.append(f"#{number} + {new[number].name}")
        elif number not in new:
            changes.append(f"#{number} − {old[number].name}")
        else:
            left = old[number].model_dump(mode="json", exclude_unset=True)
            right = new[number].model_dump(mode="json", exclude_unset=True)
            for key in sorted(left.keys() | right.keys()):
                if key not in left:
                    changes.append(f"#{number} + {key}={right[key]!r}")
                elif key not in right:
                    changes.append(f"#{number} − {key}={left[key]!r}")
                elif left[key] != right[key]:
                    changes.append(f"#{number} {key}: {left[key]!r} → {right[key]!r}")
    return tuple(changes)
