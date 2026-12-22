"""Write every task that reported `changed` to a YAML file (default last-run-changes.yml).

Records task name, action and source path only, never task results,
so no secrets can leak into the file.
"""
from __future__ import annotations

from collections import defaultdict

import yaml
from ansible import context
from ansible.plugins.callback import CallbackBase

DOCUMENTATION = """
    name: change_summary
    type: aggregate
    short_description: write changed tasks per host to last-run-changes.yml
    description: Enable with callbacks_enabled = change_summary.
    options:
      output_file:
        description: File the summary is written to.
        default: last-run-changes.yml
        env:
          - name: ANSIBLE_CHANGE_SUMMARY_FILE
        ini:
          - section: callback_change_summary
            key: output_file
"""


class CallbackModule(CallbackBase):
    """Collect changed tasks per host and dump them at the end of the run."""

    CALLBACK_VERSION = 2.0
    CALLBACK_TYPE = "aggregate"
    CALLBACK_NAME = "change_summary"
    CALLBACK_NEEDS_ENABLED = True

    def __init__(self):
        super().__init__()
        self.changes = defaultdict(list)

    def _record(self, result):
        if not result.is_changed():
            return
        task = result.task
        self.changes[result.host.get_name()].append(
            {
                "task": str(task.get_name()),
                "action": str(task.action),
                "path": str(task.get_path()),
            }
        )

    def v2_runner_on_ok(self, result):
        """Record the task if it changed something."""
        self._record(result)

    def v2_playbook_on_stats(self, _stats):
        """Write the summary file."""
        args = context.CLIARGS
        summary = {
            "run": {
                "check_mode": bool(args.get("check")),
                "limit": str(args["subset"]) if args.get("subset") else None,
                "tags": [str(t) for t in args.get("tags") or []],
                "skip_tags": [str(t) for t in args.get("skip_tags") or []],
            },
            "changes": {str(h): v for h, v in self.changes.items()},
        }
        with open(self.get_option("output_file"), "w", encoding="utf-8") as handle:
            yaml.safe_dump(summary, handle, sort_keys=False)
