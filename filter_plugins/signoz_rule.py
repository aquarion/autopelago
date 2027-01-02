"""Ansible filter plugin to tell whether a stored SigNoz rule needs updating.

SigNoz fills in defaults when it saves an alert rule (nulls, empty strings,
timestamps, ids), so the stored rule never equals the definition it came from.
This filter reports whether everything in the definition is present, unchanged,
in the stored rule, and ignores whatever SigNoz has added.

The blind spot is a setting removed from the definition: the stored rule still
has it and still matches. Set it to its new value explicitly instead.
"""


def signoz_rule_matches(desired, stored):
    """Return True if stored holds every value in desired.

    Dicts may have extra keys in stored, at any depth. Lists must have the same
    length and order, because both matter for queries and thresholds.
    """
    if isinstance(desired, dict):
        return isinstance(stored, dict) and all(
            key in stored and signoz_rule_matches(value, stored[key])
            for key, value in desired.items()
        )
    if isinstance(desired, list):
        return (
            isinstance(stored, list)
            and len(desired) == len(stored)
            and all(map(signoz_rule_matches, desired, stored))
        )
    return desired == stored


class FilterModule:  # pylint: disable=too-few-public-methods
    """Expose the filter to Ansible."""

    def filters(self):
        """Return the filters this plugin provides."""
        return {"signoz_rule_matches": signoz_rule_matches}
