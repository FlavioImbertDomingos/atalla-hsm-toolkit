#!/usr/bin/python
# -*- coding: utf-8 -*-
# Copyright (c) 2026 Flavio Domingos
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)
# SPDX-License-Identifier: GPL-3.0-or-later
from __future__ import absolute_import, division, print_function

__metaclass__ = type

DOCUMENTATION = r"""
---
module: atalla_key_check
short_description: Reconcile a key inventory against an Atalla HSM (check digits of every AKB)
version_added: "0.1.0"
description:
  - For each key in O(keys), sends C(7E) with its AKB and compares the check digits the HSM computes with the
    check digits recorded in the inventory (from the ceremony or the partner's key exchange letter).
  - A key fails when the check digits differ or when the HSM rejects the AKB (wrong MFK, damaged block, header
    changed). This is the quarterly key inventory evidence, and the check to run after an MFK change, a
    restore from Backup Operator cards or a key database migration.
  - Read-only. Never changes anything on the HSM.
extends_documentation_fragment:
  - flavioimbertdomingos.atalla.atalla.connection
options:
  keys:
    description: The inventory. Each item needs C(name), C(akb) and C(check_digits); other keys are passed through.
    type: list
    elements: dict
    required: true
  fail_on_mismatch:
    description: Fail the task when any key does not reconcile.
    type: bool
    default: true
author:
  - Flavio Domingos (@FlavioImbertDomingos)
"""

EXAMPLES = r"""
- name: Every key in the inventory opens on this HSM with its recorded check digits
  flavioimbertdomingos.atalla.atalla_key_check:
    host: "{{ atalla_host }}"
    keys: "{{ lookup('file', 'keys.yml') | from_yaml }}"
  delegate_to: localhost
"""

RETURN = r"""
results:
  description: One entry per key.
  type: list
  elements: dict
  returned: always
  contains:
    name:
      description: Key name from the inventory.
      type: str
    status:
      description: C(ok), C(mismatch) or C(rejected).
      type: str
    expected:
      description: Recorded check digits.
      type: str
    actual:
      description: Check digits the HSM computed, or the error code when it rejected the AKB.
      type: str
summary:
  description: Counts by status.
  type: dict
  returned: always
"""

from ansible.module_utils.basic import AnsibleModule
from ansible_collections.flavioimbertdomingos.atalla.plugins.module_utils.atalla import (
    CONNECTION_ARG_SPEC,
    AtallaCommandError,
    AtallaConnection,
    AtallaTransportError,
    check_matches,
)


def main():
    spec = dict(CONNECTION_ARG_SPEC)
    spec.update(keys=dict(type="list", elements="dict", required=True, no_log=False),
                fail_on_mismatch=dict(type="bool", default=True))
    module = AnsibleModule(argument_spec=spec, supports_check_mode=True)
    results = []
    for k in module.params["keys"]:
        missing = [f for f in ("name", "akb", "check_digits") if not k.get(f)]
        if missing:
            module.fail_json(msg="inventory entry %s is missing %s" % (k.get("name", "?"), ", ".join(missing)))
    try:
        with AtallaConnection(module) as hsm:
            for k in module.params["keys"]:
                item = {"name": k["name"], "expected": str(k["check_digits"]).upper()}
                try:
                    item["actual"] = hsm.key_check_digits(k["akb"])
                    item["status"] = "ok" if check_matches(item["expected"], item["actual"]) else "mismatch"
                except AtallaCommandError as exc:
                    item.update(actual="error %s" % exc.code, status="rejected")
                results.append(item)
    except AtallaTransportError as exc:
        module.fail_json(msg=str(exc), results=results)
    summary = {"ok": 0, "mismatch": 0, "rejected": 0}
    for r in results:
        summary[r["status"]] += 1
    bad = [r["name"] for r in results if r["status"] != "ok"]
    if bad and module.params["fail_on_mismatch"]:
        module.fail_json(msg="%d of %d keys do not reconcile: %s" % (len(bad), len(results), ", ".join(bad)),
                         results=results, summary=summary)
    module.exit_json(changed=False, results=results, summary=summary)


if __name__ == "__main__":
    main()
