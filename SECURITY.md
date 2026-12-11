# Security

Report a vulnerability privately through GitHub's "Report a vulnerability" on this repository.

What this toolkit touches: MFK check digits (public by design), AKBs (key material encrypted under the MFK;
treat inventory files as sensitive and keep them 0600, which the tools do for files they write), and the
host port of the HSM. It never handles clear keys or clear PINs. The probe's PIN translation uses a fixed
dummy encrypted block. Two modules can change things: `atalla_mfk_translate` writes a file, and
`atalla_mfk_promote` sends `9F`, guarded by `confirm: true` and a ceremony-record check.

The mock listens on all interfaces and has no authentication on its control port. It is for demos and CI.
