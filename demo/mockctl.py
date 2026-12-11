#!/usr/bin/env python3
"""Drive the mock's control port: what the security administrators do at the SCA, or a fault.

mockctl.py http://mock-hsm-1:7080 scenario wrong-mfk
mockctl.py http://mock-hsm-1:7080 load-pmfk            # the demo's new MFK, check digits 422A26
mockctl.py http://mock-hsm-1:7080 reset
mockctl.py http://mock-hsm-1:7080 state
"""

import json
import sys
import urllib.request

url, action, *rest = sys.argv[1:]
path = {
    "scenario": f"/mock/scenario/{rest[0] if rest else 'healthy'}",
    "load-pmfk": "/mock/load-pmfk",
    "reset": "/mock/reset",
    "state": "/mock/state",
}[action]
req = urllib.request.Request(url + path, method="GET" if action == "state" else "POST")
state = json.loads(urllib.request.urlopen(req, timeout=5).read())
print(
    f"  {url}: scenario={state['scenario']} MFK={state['mfk_check_digits']} pending={state['pmfk_check_digits'] or '-'}"
)
