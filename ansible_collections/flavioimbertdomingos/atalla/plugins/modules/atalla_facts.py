#!/usr/bin/python
# -*- coding: utf-8 -*-
# Copyright (c) 2026 Flavio Domingos
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)
# SPDX-License-Identifier: GPL-3.0-or-later
from __future__ import absolute_import, division, print_function

__metaclass__ = type

DOCUMENTATION = r"""
---
module: atalla_facts
short_description: Gather facts from a Utimaco Atalla payment HSM over the host port
version_added: "0.1.0"
description:
  - Sends C(00) (echo), C(9A ID) and C(9A KEY), and optionally C(9A CRYPTO), and returns the HSM identity,
    the MFK and pending MFK check digits and the echo round trip as C(ansible_facts.atalla).
  - Read-only.
extends_documentation_fragment:
  - flavioimbertdomingos.atalla.atalla.connection
options:
  gather:
    description: Which sections to collect.
    type: list
    elements: str
    choices: [identity, keys, selftest]
    default: [identity, keys]
author:
  - Flavio Domingos (@FlavioImbertDomingos)
"""

EXAMPLES = r"""
- name: What is this HSM, and which MFK does it hold?
  flavioimbertdomingos.atalla.atalla_facts:
    host: phx-hsm-01.bank.internal
    tls: true
    ca_path: /etc/ssl/certs/hsm-ca.pem
  delegate_to: localhost

- name: Fail if the MFK is not the one from the ceremony record
  ansible.builtin.assert:
    that: ansible_facts.atalla.mfk_check_digits[:6] == "08D7B4"
"""

RETURN = r"""
ansible_facts:
  description: Facts under C(atalla).
  returned: always
  type: dict
  contains:
    atalla:
      description: HSM facts.
      type: dict
      returned: always
      contains:
        identity:
          description: product, software, serial (from 9A ID).
          type: dict
          returned: when gathered
        mfk_check_digits:
          description: Check digits of the current MFK.
          type: str
          returned: when gathered
        pmfk_check_digits:
          description: Check digits of the pending MFK, empty when none is loaded.
          type: str
          returned: when gathered
        pmfk_loaded:
          description: Whether a pending MFK is loaded (an MFK change is in progress).
          type: bool
          returned: when gathered
        selftest:
          description: Result of 9A CRYPTO, PASS or FAIL.
          type: str
          returned: when gathered
        echo_seconds:
          description: Round trip of the 00 echo command.
          type: float
          returned: always
"""

from ansible.module_utils.basic import AnsibleModule
from ansible_collections.flavioimbertdomingos.atalla.plugins.module_utils.atalla import (
    CONNECTION_ARG_SPEC,
    AtallaCommandError,
    AtallaConnection,
    AtallaTransportError,
)


def main():
    spec = dict(CONNECTION_ARG_SPEC)
    spec["gather"] = dict(type="list", elements="str", default=["identity", "keys"],
                          choices=["identity", "keys", "selftest"])
    module = AnsibleModule(argument_spec=spec, supports_check_mode=True)
    want = set(module.params["gather"])
    facts = {"host": module.params["host"], "port": module.params["port"]}
    try:
        with AtallaConnection(module) as hsm:
            hsm.command("00", "ANSIBLE")
            facts["echo_seconds"] = hsm.latency["00"]
            if "identity" in want:
                facts["identity"] = hsm.identity()
            if "keys" in want:
                mfk, pmfk = hsm.key_status()
                facts.update(mfk_check_digits=mfk, pmfk_check_digits=pmfk, pmfk_loaded=bool(pmfk))
            if "selftest" in want:
                f = hsm.command("9A", "CRYPTO")
                facts["selftest"] = f[1] if len(f) > 1 else ""
    except (AtallaTransportError, AtallaCommandError) as exc:
        module.fail_json(msg=str(exc))
    module.exit_json(changed=False, ansible_facts={"atalla": facts})


if __name__ == "__main__":
    main()
