# Synthetic Quantum Leap analysis fixture

This small authored JavaScript artifact tests whether the optional REA bridge
preserves static observations, source locations, hashes, and limitations.
It is **not production Quantum Leap or QCS code** and is never executed by the
integration test.

The predicate deliberately checks only the next payload against 262,144 bytes.
For an illustrative aggregate outstanding-credit contract, the existing
outstanding bytes also matter. REA should recover the literal, function,
parameters, comparison, and their source locations. Those observations support
investigation; the test does not claim REA automatically diagnosed a real bug,
proved runtime behavior, or established a production transport contract.
