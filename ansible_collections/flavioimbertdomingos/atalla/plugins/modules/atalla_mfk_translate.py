#!/usr/bin/python
# -*- coding: utf-8 -*-
# Copyright (c) 2026 Flavio Domingos
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)
# SPDX-License-Identifier: GPL-3.0-or-later
from __future__ import absolute_import, division, print_function

__metaclass__ = type

DOCUMENTATION = r"""
---
module: atalla_mfk_translate
short_description: Translate a key inventory from the current MFK to the pending MFK (command 9E)
version_added: "0.1.0"
description:
  - Step two of an Atalla MFK change. The security administrators have loaded the new MFK as the pending MFK
    from the SCA; this module sends C(9E) for every key in O(keys) and returns the same inventory with each AKB
    replaced by its translation under the pending MFK.
  - Before anything is sent, the pending MFK's check digits must match O(expected_pmfk_check) (from the ceremony
    record of the new MFK). This stops a run against the wrong pending MFK.
  - Each translated key must come back with the check digits recorded in the inventory; a key that does not is
    reported and the task fails, so a damaged key never reaches the new key database.
  - Nothing changes on the HSM. The output is new key material for your key database. With O(dest) it is written
    to a file with mode 0600.
  - In check mode the pending MFK is verified and every key is checked with C(7E) under the current MFK, without
    translating.
extends_documentation_fragment:
  - flavioimbertdomingos.atalla.atalla.connection
options:
  keys:
    description: The inventory. Each item needs C(name), C(akb) and C(check_digits); other keys are passed through.
    type: list
    elements: dict
    required: true
  expected_pmfk_check:
    description: Check digits of the new MFK from its ceremony record (4 hex digits or more).
    type: str
    required: true
  dest:
    description: Write the translated inventory here as YAML (mode 0600).
    type: path
author:
  - Flavio Domingos (@FlavioImbertDomingos)
"""

EXAMPLES = r"""
- name: Translate the key database to the pending MFK
  flavioimbertdomingos.atalla.atalla_mfk_translate:
    host: phx-hsm-01.bank.internal
    keys: "{{ lookup('file', 'keys.yml') | from_yaml }}"
    expected_pmfk_check: 5C0E11
    dest: /secure/keys-new-mfk.yml
  delegate_to: localhost
"""

RETURN = r"""
translated_keys:
  description: The inventory with every AKB under the pending MFK.
  type: list
  elements: dict
  returned: success, not in check mode
translated:
  description: Number of keys translated.
  type: int
  returned: always
"""

import os

from ansible.module_utils.basic import AnsibleModule
from ansible_collections.flavioimbertdomingos.atalla.plugins.module_utils.atalla import (
    CONNECTION_ARG_SPEC,
    AtallaCommandError,
    AtallaConnection,
    AtallaTransportError,
    check_matches,
)

try:
    import yaml

    HAS_YAML = True
except ImportError:  # pragma: no cover
    HAS_YAML = False


def main():
    spec = dict(CONNECTION_ARG_SPEC)
    spec.update(keys=dict(type="list", elements="dict", required=True, no_log=False),
                expected_pmfk_check=dict(type="str", required=True),
                dest=dict(type="path"))
    module = AnsibleModule(argument_spec=spec, supports_check_mode=True)
    p = module.params
    if p["dest"] and not HAS_YAML:
        module.fail_json(msg="dest needs PyYAML on the host running the module")
    out, problems = [], []
    try:
        with AtallaConnection(module) as hsm:
            mfk, pmfk = hsm.key_status()
            if not pmfk:
                module.fail_json(msg="no pending MFK is loaded on %s; load it from the SCA first" % p["host"])
            if not check_matches(p["expected_pmfk_check"], pmfk):
                module.fail_json(msg="pending MFK check digits %s do not match the ceremony record %s"
                                 % (pmfk, p["expected_pmfk_check"]), pmfk_check_digits=pmfk)
            for k in p["keys"]:
                try:
                    if module.check_mode:
                        cd = hsm.key_check_digits(k["akb"])
                        new = dict(k)
                    else:
                        akb, cd = hsm.command("9E", k["akb"])[:2]
                        new = dict(k, akb=akb)
                except AtallaCommandError as exc:
                    problems.append("%s: rejected (%s)" % (k.get("name"), exc.code))
                    continue
                if not check_matches(str(k.get("check_digits", "")), cd):
                    problems.append("%s: check digits %s, inventory says %s" % (k.get("name"), cd, k.get("check_digits")))
                    continue
                out.append(new)
    except AtallaTransportError as exc:
        module.fail_json(msg=str(exc))
    except (KeyError, ValueError) as exc:
        module.fail_json(msg="bad inventory entry or reply: %s" % exc)
    if problems:
        module.fail_json(msg="%d key(s) could not be translated: %s" % (len(problems), "; ".join(problems)),
                         translated=0)
    result = dict(changed=not module.check_mode, translated=0 if module.check_mode else len(out),
                  mfk_check_digits=mfk, pmfk_check_digits=pmfk)
    if not module.check_mode:
        result["translated_keys"] = out
        if p["dest"]:
            fd = os.open(p["dest"], os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w") as fh:
                fh.write("# translated to pending MFK %s on %s\n" % (pmfk, p["host"]))
                yaml.safe_dump(out, fh, default_flow_style=False, sort_keys=False)
    module.exit_json(**result)


if __name__ == "__main__":
    main()
