# Host command protocol, as this toolkit uses it

## Framing

A command is ASCII text: `<`, the command number, each field preceded by `#`, a closing `#`, then `>`.

```
<CMD#field1#field2#...#>
```

The reply has the same shape. Its first field is the response number: the command number with its first
character raised by one (`00` to `10`, `7E` to `8E`, `9A` to `AA`, `31` to `41`, `350` to `450`).
An error reply is `<00#TTFF#>`: `TT` is the error type and `FF` the number of the field that caused it.
An echo (`00`) answers with `10`, so a reply starting `00` is always an error.

There is no login on the host port. A client can send whatever the security policy, loaded from the SCA by
the security administrators, has enabled. A disabled command returns an error reply.

Default ports on an AT1000 (from `config.prm`): 7000 host commands, 7001 status, 7005 remote management from
the SCA. The toolkit uses 7000 for everything and only checks that 7001 accepts a TCP connection.

## Commands sent, and the layouts assumed

Each layout below is what the bundled mock implements. Check each one against the Atalla command reference
for your AT1000 software version before trusting a result from a real unit. The layouts live in one place per
component: `COMMANDS` in `probe/probe_atalla.py`, `scrape_one()` in `exporter/atalla_exporter/collector.py`,
and the helpers at the bottom of `plugins/module_utils/atalla.py` in the collection.

| Command | Purpose | Request | Reply | Used by |
| --- | --- | --- | --- | --- |
| `00` | echo | `<00#data#>` | `<10#data#>` | probe, exporter, `atalla_facts` |
| `9A ID` | identity | `<9A#ID#>` | `<AA#ID#product#software#serial#>` | exporter, `atalla_facts` |
| `9A KEY` | MFK and pending MFK check digits | `<9A#KEY#>` | `<AA#KEY#mfk#pmfk or empty#>` | all three |
| `9A CRYPTO` | self test | `<9A#CRYPTO#>` | `<AA#CRYPTO#PASS or FAIL#>` | probe and exporter (optional), `atalla_facts` |
| `7E` | check digits of a stored key | `<7E#AKB#>` | `<8E#check digits#>` | probe, exporter (optional), `atalla_key_check` |
| `10` | generate a working key | `<10#AKB header#>` | `<20#AKB#check digits#>` | probe (`--generate`, `--provision`) |
| `31` | translate a PIN block | `<31#KPE in#KPE out#PIN block#PAN 12#>` | `<41#PIN block#>` | probe (`--pin`) |
| `9E` | translate a key from MFK to pending MFK | `<9E#AKB#>` | `<AE#AKB#check digits#>` | `atalla_mfk_translate` |
| `9F` | promote the pending MFK | `<9F#pending MFK check digits#>` | `<AF#new MFK check digits#>` | `atalla_mfk_promote` |

On a real unit `9A` has more subcommands than these and `31` has a method field and more parameters; several
command numbers cover more than one method, picked by a field. `9F` may be restricted to the SCA by policy.

## Check digits

Check digits are 3DES of a block of zeros under the key, truncated. Ceremony records often keep 4 or 6 hex
digits, so every comparison in the toolkit uses the shorter of the two values and needs at least 4 digits.

## The mock's AKB

`1PUNE000,<48 hex: key under an MFK variant>,<16 hex: MAC>`. The 8-character header is checked by the MAC,
so changing any header byte, or presenting the block to a unit with another MFK, fails with `<00#0301#>`.
The mock uses HMAC-SHA-256 and a hashed variant mask where the real AKB uses 3DES MACs and documented MFK
variants. The behaviour that matters for the tooling (binding, MAC failure, translation under a new MFK) is
the same.

## Mock error types

`01` unknown command, `02` bad field, `03` AKB MAC failed or wrong MFK, `06` no pending MFK, `07` check
digits do not match, `08` command disabled by policy, `09` self test failed. These are placeholders. The real
error types are in the command reference; nothing in the toolkit depends on the specific codes except the
mock-based tests.
