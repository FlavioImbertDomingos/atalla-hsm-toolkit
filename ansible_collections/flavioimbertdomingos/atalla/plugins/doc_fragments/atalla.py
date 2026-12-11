# -*- coding: utf-8 -*-
# Copyright (c) 2026 Flavio Domingos
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)
# SPDX-License-Identifier: GPL-3.0-or-later
from __future__ import absolute_import, division, print_function

__metaclass__ = type


class ModuleDocFragment(object):
    CONNECTION = r"""
options:
  host:
    description: HSM hostname or IP address.
    type: str
    required: true
  port:
    description: Host command port, as set in C(config.prm) on the HSM.
    type: int
    default: 7000
  tls:
    description: Wrap the host port connection in TLS (TLS 1.2 is configured on the AT1000 from the SCA).
    type: bool
    default: false
  validate_certs:
    description: Verify the HSM's TLS certificate. Turn off only in a lab.
    type: bool
    default: true
  ca_path:
    description: CA bundle that signed the HSM's TLS certificate.
    type: path
  client_cert:
    description: Client certificate (PEM) when the HSM requires mutual TLS.
    type: path
  client_key:
    description: Private key for O(client_cert).
    type: path
  timeout:
    description: Seconds to wait for the connection and for each reply.
    type: int
    default: 10
notes:
  - Runs on the Ansible controller or a jump host (C(delegate_to=localhost)); nothing is installed on the HSM.
  - The host port has no login. Which commands a client may send is set by the HSM's security policy, loaded
    from the SCA by the security administrators. A command the policy disables returns an error reply.
  - Field layouts follow the bundled mock and must be checked against the Atalla command reference for your
    AT1000 software version before use on a real unit. See the repository README.
"""
