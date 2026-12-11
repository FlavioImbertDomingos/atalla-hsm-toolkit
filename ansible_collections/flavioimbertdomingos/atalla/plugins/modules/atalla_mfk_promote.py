#!/usr/bin/python
# -*- coding: utf-8 -*-
# Copyright (c) 2026 Flavio Domingos
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)
# SPDX-License-Identifier: GPL-3.0-or-later
from __future__ import absolute_import, division, print_function

__metaclass__ = type

DOCUMENTATION = r"""
---
module: atalla_mfk_promote
short_description: Promote the pending MFK to current MFK on an Atalla HSM (command 9F)
version_added: "0.1.0"
description:
  - Step three of an Atalla MFK change. After C(9F) only AKBs under the new MFK work on this unit, so translate the
    key database first (M(flavioimbertdomingos.atalla.atalla_mfk_translate)) and drain the unit from the
    application pool.
  - Idempotent. When the current MFK already has O(expected_pmfk_check) and no pending MFK is loaded, the unit was
    promoted before and nothing is sent.
  - Refuses to run unless O(confirm=true), the pending MFK is loaded, and its check digits match the ceremony
    record of the new MFK.
  - Check mode reports what would happen.
extends_documentation_fragment:
  - flavioimbertdomingos.atalla.atalla.connection
options:
  expected_pmfk_check:
    description: Check digits of the new MFK from its ceremony record.
    type: str
    required: true
  confirm:
    description: Must be C(true). A second key for a step that cannot be undone from Ansible.
    type: bool
    default: false
author:
  - Flavio Domingos (@FlavioImbertDomingos)
"""

EXAMPLES = r"""
- name: Promote the pending MFK, one unit at a time
  flavioimbertdomingos.atalla.atalla_mfk_promote:
    host: "{{ atalla_host }}"
    expected_pmfk_check: 5C0E11
    confirm: true
  delegate_to: localhost
"""

RETURN = r"""
mfk_check_digits:
  description: Check digits of the current MFK after the run.
  type: str
  returned: always
diff:
  description: MFK and pending MFK check digits before and after.
  type: dict
  returned: when changed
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
    spec.update(expected_pmfk_check=dict(type="str", required=True), confirm=dict(type="bool", default=False))
    module = AnsibleModule(argument_spec=spec, supports_check_mode=True)
    want = module.params["expected_pmfk_check"].strip().upper()
    try:
        with AtallaConnection(module) as hsm:
            mfk, pmfk = hsm.key_status()
            before = {"mfk": mfk, "pmfk": pmfk}
            if check_matches(want, mfk) and not pmfk:
                module.exit_json(changed=False, mfk_check_digits=mfk, msg="already on the new MFK")
            if not pmfk:
                module.fail_json(msg="no pending MFK loaded and the current MFK (%s) is not %s" % (mfk, want),
                                 mfk_check_digits=mfk)
            if not check_matches(want, pmfk):
                module.fail_json(msg="pending MFK check digits %s do not match the ceremony record %s" % (pmfk, want),
                                 mfk_check_digits=mfk, pmfk_check_digits=pmfk)
            if not module.params["confirm"]:
                module.fail_json(msg="refusing to run 9F without confirm=true", mfk_check_digits=mfk)
            if module.check_mode:
                module.exit_json(changed=True, mfk_check_digits=mfk,
                                 diff={"before": before, "after": {"mfk": pmfk, "pmfk": ""}})
            new = hsm.command("9F", pmfk)[0]
            mfk_after, pmfk_after = hsm.key_status()
    except AtallaCommandError as exc:
        module.fail_json(msg=str(exc), error_code=exc.code)
    except AtallaTransportError as exc:
        module.fail_json(msg=str(exc))
    if not check_matches(want, mfk_after):
        module.fail_json(msg="9F answered %s but the HSM now reports MFK %s" % (new, mfk_after))
    module.exit_json(changed=True, mfk_check_digits=mfk_after,
                     diff={"before": before, "after": {"mfk": mfk_after, "pmfk": pmfk_after}})


if __name__ == "__main__":
    main()
