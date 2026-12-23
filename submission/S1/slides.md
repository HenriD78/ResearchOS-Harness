# One question becomes an approved plan

> Which retrieval method works better?

- Ask the user which experiments to compare.
- Show the two paper IDs and the selected comparison skill.
- Allow only paper lookup, passage retrieval, citation checking and comparison.
- Wait for `/run`. Planning makes zero research calls.

**Demo, 0:00–0:50** — Enter the question without IDs. Supply P01 and P02.
Show the plan and the trace before approval.

---

# What happens after approval?

**Two lookups → two retrievals → one citation check → one comparison**

- The controller checks every call and saves the result.
- Eight tool attempts, three model calls and one transient retry bound the run.
- A restart preserves progress. Repeating a completed run returns the same answer.

**Demo, 0:50–1:45** — Walk through the allowed calls. Show the saved trace
and explain why a repeated approval performs no new work. Hand off to discovery.
Use the synthetic demo only as a clearly labeled offline rehearsal.
