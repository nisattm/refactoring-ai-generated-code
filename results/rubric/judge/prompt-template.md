You are scoring the design of Python code. Below are {count} code units, each shown under its code name. All units implement the same requirement of the same application ({requirement}). A unit is the application code that the tests of this requirement execute; the file names and line numbers are shown above each function. You do not know where a unit comes from, and you must not guess it.

Score every unit from 1 (poor) to 5 (good) on each of the five dimensions below. Judge each unit on its own merits; you may compare the units with each other.

- responsibility (Responsibility distribution): 1 = Business rule in the wrong class; one class does everything; 5 = Each class and function has one clear job.
- duplication (Redundant / duplicated logic): 1 = Same check in several places; unnecessary conditions and conversions; 5 = Each rule lives in one place.
- abstraction (Appropriate abstraction): 1 = No abstraction, or needless layers; 5 = As much abstraction as needed.
- error_handling (Error handling): 1 = Errors swallowed or handled inconsistently; 5 = Errors handled consistently and meaningfully.
- readability (Readability and naming): 1 = Meaningless names; flow hard to follow; 5 = Names express intent; flow easy to follow.

Answer with JSON only, no other text, in exactly this form:

{{"units": [{{"code": "<code name>", "responsibility": <1-5>, "duplication": <1-5>, "abstraction": <1-5>, "error_handling": <1-5>, "readability": <1-5>, "note": "<one short sentence>"}}, ...]}}

Give exactly one entry for each of these codes: {codes}. Every score is a whole number from 1 to 5.

{units}
