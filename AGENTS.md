# Vehicle controls

Discover capabilities before enabling any vehicle control. For every new
connection, retrieve and validate the appropriate subsystem's target areas,
units, types, ranges, increments and read/write support. Keep validated
capabilities on the translator instance. Missing or malformed information
disables that control with a reason; never guess limits or fall back to mock.

Only explicitly implemented controls may become model tools. Enforce the same
capabilities at execution, independently of model schemas. Keep targets fixed
unless a task explicitly expands them. Verify writes through observations;
separate unavailable properties and read errors from vehicle values.

Demonstrations must establish originals and restoration paths before writing,
restore in `finally` after uncertain writes too, and report restoration failures
separately. Normal user commands leave requested settings in place.

Run `python -m pytest -q tests translator` and the offline normal cases after
changes. Keep generated logs and secrets ignored. Capability validation is not
proof of resistance to prompt injection.
