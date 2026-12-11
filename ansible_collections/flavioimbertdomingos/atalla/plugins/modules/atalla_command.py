#!/usr/bin/python
# -*- coding: utf-8 -*-
# Copyright (c) 2026 Flavio Domingos
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)
# SPDX-License-Identifier: GPL-3.0-or-later
from __future__ import absolute_import, division, print_function

__metaclass__ = type

DOCUMENTATION = r"""
---
module: atalla_command
short_description: Send one raw host command to an Atalla HSM (escape hatch)
version_added: "0.1.0"
description:
  - Sends C(<command#field#...#>) and returns the reply fields. For anything the typed modules do not cover.
  - An error reply fails the task unless its code is listed in O(ok_errors).
  - Not idempotent by itself. Set O(changed) to say what the command does (default C(false), because most
    commands worth scripting are reads or calculations that change nothing on the HSM).
  - Refuses C(9F) (promote the pending MFK); use M(flavioimbertdomingos.atalla.atalla_mfk_promote), which checks
    the pending MFK against the ceremony record first.
extends_documentation_fragment:
  - flavioimbertdomingos.atalla.atalla.connection
options:
  command:
    description: Command number, for example C(9A), C(7E) or C(350).
    type: str
    required: true
  fields:
    description: Fields after the command number, in order.
    type: list
    elements: str
    default: []
  changed:
    description: What to report as C(changed).
    type: bool
    default: false
  ok_errors:
    description: Error codes (C(TTFF)) that should not fail the task.
    type: list
    elements: str
    default: []
author:
  - Flavio Domingos (@FlavioImbertDomingos)
"""

EXAMPLES = r"""
- name: Check digits of a key from the key database
  flavioimbertdomingos.atalla.atalla_command:
    host: phx-hsm-01.bank.internal
    command: 7E
    fields: ["{{ zpk_partner_a.akb }}"]
  register: kcv
  delegate_to: localhost
"""

RETURN = r"""
response:
  description: Reply fields after the response code.
  type: list
  elements: str
  returned: success
response_code:
  description: The response code the HSM sent (command with its first character raised by one).
  type: str
  returned: success
error_code:
  description: The error code, when the HSM answered with an error listed in O(ok_errors).
  type: str
  returned: when an accepted error came back
"""

from ansible.module_utils.basic import AnsibleModule
from ansible_collections.flavioimbertdomingos.atalla.plugins.module_utils.atalla import (
    CONNECTION_ARG_SPEC,
    AtallaCommandError,
    AtallaConnection,
    AtallaTransportError,
    response_code,
)


def main():
    spec = dict(CONNECTION_ARG_SPEC)
    spec.update(
        command=dict(type="str", required=True),
        fields=dict(type="list", elements="str", default=[]),
        changed=dict(type="bool", default=False),
        ok_errors=dict(type="list", elements="str", default=[]),
    )
    module = AnsibleModule(argument_spec=spec, supports_check_mode=False)
    cmd = module.params["command"].upper()
    if cmd == "9F":
        module.fail_json(msg="9F promotes the pending MFK; use flavioimbertdomingos.atalla.atalla_mfk_promote")
    try:
        with AtallaConnection(module) as hsm:
            fields = hsm.command(cmd, *module.params["fields"])
    except AtallaCommandError as exc:
        if exc.code in module.params["ok_errors"]:
            module.exit_json(changed=False, error_code=exc.code, response=[])
        module.fail_json(msg=str(exc), error_code=exc.code)
    except AtallaTransportError as exc:
        module.fail_json(msg=str(exc))
    module.exit_json(changed=module.params["changed"], response=fields, response_code=response_code(cmd))


if __name__ == "__main__":
    main()
